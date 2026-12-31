#!/usr/bin/env python3
"""Atomic Media Pipeline Orchestrator & fnOS Library Self-Healer.

Solves two core race conditions in Tissue -> CMS -> MDC -> CMS STRM -> fnOS Media:
1. MDC -> CD2 -> 115 -> CMS race:
   Debounces MDC completion webhooks, waits until active MDC tasks go idle and
   CD2 metadata files (.nfo + poster/fanart/thumb) settle, then buffers for
   debounce_sec (default 45s) so CD2 completes async upload to 115 before CMS syncs.
2. CMS (.strm first, metadata later) -> fnOS inotify race:
   Pre-stages .nfo + images from CD2 onto local SSD BEFORE triggering CMS lift_sync,
   so when CMS writes .strm, fnOS immediately sees complete NFO + images on first scan.
3. Closed-loop verification & self-healing (replaces legacy media-guard):
   Verifies local metadata integrity and trimmedia.db Movie/NFO state; restores
   missing metadata from CD2 and atomically rebuilds any Video-downgraded .strm dirs.
   NEVER deletes or modifies real video files (only handles .strm + metadata/images).
"""
import collections
import json
import os
import shutil
import sqlite3
import threading
import time

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
META_EXTS = {".nfo", ".ass", ".srt", ".ssa", ".lrc"} | IMG_EXTS
REAL_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".ts", ".m2ts", ".m4v", ".iso", ".rmvb"}


def _now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _copy_sqlite_snapshot(src, dst):
    if not src or not os.path.exists(src):
        return None
    tmp = dst + ".tmp"
    shutil.copyfile(src, tmp)
    # Also copy WAL/SHM if present so snapshot sees latest uncommitted WAL frames
    for suf in ("-wal", "-shm"):
        if os.path.exists(src + suf):
            try:
                shutil.copyfile(src + suf, dst + suf)
            except Exception:
                pass
        elif os.path.exists(dst + suf):
            try:
                os.remove(dst + suf)
            except Exception:
                pass
    os.replace(tmp, dst)
    return dst


def _nearest_stat(path):
    cur = path
    while cur and cur != "/":
        if os.path.exists(cur):
            return os.stat(cur)
        cur = os.path.dirname(cur)
    return None


def _ensure_dir_with_owner(dir_path):
    if os.path.isdir(dir_path):
        return
    ref = _nearest_stat(os.path.dirname(dir_path))
    os.makedirs(dir_path, exist_ok=True)
    if ref:
        try:
            os.chmod(dir_path, 0o700)
            os.chown(dir_path, ref.st_uid, ref.st_gid)
        except Exception:
            pass


def _copy_file_with_owner(src, dst):
    parent = os.path.dirname(dst)
    _ensure_dir_with_owner(parent)
    ref = _nearest_stat(parent)
    tmp = dst + ".hubtmp"
    shutil.copy2(src, tmp)
    if ref:
        try:
            os.chmod(tmp, 0o700)
            os.chown(tmp, ref.st_uid, ref.st_gid)
        except Exception:
            pass
    os.replace(tmp, dst)


class PipelineOrchestrator:
    def __init__(
        self,
        cms_client,
        mdc_client,
        library_index,
        media_dir="/media",
        media_host_dir="/data/media",
        cd2_dir="/cd2",
        cd2_sub="115open",
        cms_db="/cms-config/cms-online.db",
        trim_db="/trimdb/trimmedia.db",
        mdc_dir="/mdc-config",
        data_dir="/data",
    ):
        self.cms = cms_client
        self.mdc = mdc_client
        self.library_index = library_index
        self.media_dir = media_dir.rstrip("/")
        self.media_host_dir = media_host_dir.rstrip("/")
        self.cd2_root = os.path.join(cd2_dir.rstrip("/"), cd2_sub.strip("/"))
        self.cms_db = cms_db
        self.trim_db = trim_db
        self.mdc_db = os.path.join(mdc_dir.rstrip("/"), "data", "mdc_ng.db")
        self.data_dir = data_dir
        self.backup_dir = os.path.join(data_dir, "pipeline_backup")
        self.state_file = os.path.join(data_dir, "pipeline_state.json")

        os.makedirs(self.backup_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._op_lock = threading.Lock()  # Serializes sync/repair operations
        self._wake_ev = threading.Event()

        # Configurable settings (persisted in pipeline_state.json)
        self.config = {
            "enabled": True,
            "debounce_sec": 45,       # Wait after last MDC finish for CD2 -> 115 upload
            "prestage_meta": True,    # Pre-copy NFO + images before CMS writes .strm
            "auto_heal": True,        # Auto-heal missing metadata & fnOS Video downgrades
            "patrol_sec": 300,        # Periodic patrol interval (seconds)
            "skip_substr": ["Yuiwoo", "Season "],  # Skip non-movie or multi-episode dirs from Movie rebuild
        }
        self.last_mdc_task_id = 0
        self.failed_counts = {}       # strm_path -> fail count (skip after 3 consecutive fails)
        self.events = collections.deque(maxlen=120)

        # Live runtime state
        self.phase = "idle"
        self.phase_detail = "等待 MDC 刮削完成事件或定时巡检"
        self.pending_since = 0.0
        self.last_trigger_ts = 0.0
        self.pending_targets = []     # list of relative paths e.g. /R18/已整理/日本/...
        self.last_patrol_ts = 0.0
        self.last_patrol_summary = {"missing_meta": [], "video_downgrades": [], "checked_at": ""}

        self._load_state()
        if self.last_mdc_task_id == 0:
            self.last_mdc_task_id = self._current_max_mdc_id()
            self._save_state()

        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()
        self._patrol_thread = threading.Thread(target=self._patrol_loop, daemon=True)
        self._patrol_thread.start()

    def _load_state(self):
        try:
            if os.path.exists(self.state_file):
                d = json.load(open(self.state_file, "r", encoding="utf-8"))
                if isinstance(d.get("config"), dict):
                    self.config.update(d["config"])
                self.last_mdc_task_id = int(d.get("last_mdc_task_id") or 0)
                if isinstance(d.get("failed_counts"), dict):
                    self.failed_counts = d["failed_counts"]
                for ev in (d.get("events") or [])[-120:]:
                    self.events.append(ev)
        except Exception:
            pass

    def _save_state(self):
        try:
            tmp = self.state_file + ".tmp"
            payload = {
                "config": self.config,
                "last_mdc_task_id": self.last_mdc_task_id,
                "failed_counts": self.failed_counts,
                "events": list(self.events),
            }
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.state_file)
        except Exception:
            pass

    def _add_event(self, kind, title, detail="", level="info"):
        rec = {
            "ts": int(time.time()),
            "time": _now_str(),
            "kind": kind,
            "level": level,
            "title": title,
            "detail": detail,
        }
        with self._lock:
            self.events.appendleft(rec)
            self._save_state()
        print(f"{rec['time']} [pipeline:{kind}] {title} {detail}", flush=True)

    def _set_phase(self, phase, detail):
        with self._lock:
            self.phase = phase
            self.phase_detail = detail

    def to_container_path(self, host_or_ct_path):
        p = host_or_ct_path or ""
        if p.startswith(self.media_host_dir):
            return self.media_dir + p[len(self.media_host_dir) :]
        return p

    def to_host_path(self, ct_path):
        p = ct_path or ""
        if p.startswith(self.media_dir):
            return self.media_host_dir + p[len(self.media_dir) :]
        return p

    def mdc_target_to_rel_dir(self, mdc_target_path):
        """Convert MDC container path '/media/已整理/日本/A/B/B.mp4' -> '/R18/已整理/日本/A/B'."""
        if not mdc_target_path:
            return ""
        p = mdc_target_path.strip()
        if p.startswith("/media/"):
            rel_file = "/R18/" + p[len("/media/") :].lstrip("/")
        elif p.startswith("/R18/"):
            rel_file = p
        else:
            rel_file = "/" + p.lstrip("/")
        return os.path.dirname(rel_file)

    def _current_max_mdc_id(self):
        if not os.path.exists(self.mdc_db):
            return 0
        snap = _copy_sqlite_snapshot(self.mdc_db, "/tmp/pipe_mdc_init.db")
        if not snap:
            return 0
        conn = None
        try:
            conn = sqlite3.connect(snap, timeout=3)
            row = conn.execute("SELECT MAX(id) FROM task WHERE status=2").fetchone()
            return int(row[0] or 0) if row else 0
        except Exception:
            return 0
        finally:
            if conn:
                conn.close()

    def _query_mdc_state(self):
        """Return (active_count, newly_finished_tasks_list)."""
        if not os.path.exists(self.mdc_db):
            return 0, []
        snap = _copy_sqlite_snapshot(self.mdc_db, "/tmp/pipe_mdc.db")
        if not snap:
            return 0, []
        conn = None
        try:
            conn = sqlite3.connect(snap, timeout=4)
            active = conn.execute("SELECT COUNT(*) FROM task WHERE status IN (0, 1)").fetchone()[0]
            rows = conn.execute(
                "SELECT id, number, target_path, end_at FROM task WHERE status=2 AND id > ? ORDER BY id ASC",
                (self.last_mdc_task_id,),
            ).fetchall()
            tasks = [{"id": r[0], "number": r[1] or "", "target_path": r[2] or "", "end_at": str(r[3] or "")} for r in rows]
            return int(active), tasks
        except Exception:
            return 0, []
        finally:
            if conn:
                conn.close()

    # ================= WEBHOOK ENTRY =================
    def notify_mdc_finished(self, payload=None):
        """Called by MDC webhook when a scrape task finishes."""
        with self._lock:
            now = time.time()
            if self.pending_since == 0.0:
                self.pending_since = now
            self.last_trigger_ts = now
            # If payload carries target_path/number, record hint
            info = ""
            if isinstance(payload, dict):
                num = payload.get("number") or (payload.get("task") or {}).get("number") or ""
                tp = payload.get("target_path") or (payload.get("task") or {}).get("target_path") or ""
                if tp:
                    rel = self.mdc_target_to_rel_dir(tp)
                    if rel and rel not in self.pending_targets:
                        self.pending_targets.append(rel)
                info = num or os.path.basename(tp)
            self._set_phase("waiting_mdc", f"收到 MDC 完成通知 {info}，进入防抖缓冲等待...")
        self._add_event("webhook", f"收到 MDC 刮削完成事件 {info}".strip(), f"等待队列空闲 + {self.config['debounce_sec']}s CD2 上传缓冲")
        self._wake_ev.set()
        return {"ok": True, "phase": self.phase, "debounce_sec": self.config["debounce_sec"]}

    def _worker_loop(self):
        while True:
            self._wake_ev.wait(timeout=5.0)
            self._wake_ev.clear()
            while True:
                with self._lock:
                    if self.pending_since == 0.0 or not self.config.get("enabled", True):
                        break
                    last_t = self.last_trigger_ts
                    first_t = self.pending_since
                    debounce = max(10, int(self.config.get("debounce_sec", 45)))

                active_mdc, new_tasks = self._query_mdc_state()
                now = time.time()
                waited_quiet = now - last_t
                total_waited = now - first_t

                if active_mdc > 0 and total_waited < 600:
                    self._set_phase("waiting_mdc", f"MDC 仍有 {active_mdc} 个任务处理中，暂缓触发 CMS（已等 {int(total_waited)}s）")
                    time.sleep(5)
                    continue

                if waited_quiet < debounce:
                    rem = int(debounce - waited_quiet)
                    self._set_phase("waiting_cd2", f"MDC 队列空闲，等待 CD2 元数据上传缓冲（剩余 {rem}s）")
                    time.sleep(min(3, max(1, rem)))
                    continue

                # Ready to execute atomic batch!
                self._run_atomic_pipeline_batch(new_tasks)
                break

    def _prestage_dir_from_cd2(self, rel_dir):
        """Copy .nfo + images + subtitles from CD2 to local media dir BEFORE .strm exists."""
        rel_clean = rel_dir.strip("/")
        cd2_dir = os.path.join(self.cd2_root, rel_clean)
        local_dir = os.path.join(self.media_dir, rel_clean)
        if not os.path.isdir(cd2_dir):
            return 0, "CD2 目录暂不可见"

        copied = 0
        try:
            entries = os.listdir(cd2_dir)
        except OSError as e:
            return 0, f"读取 CD2 目录失败: {e}"

        for fn in entries:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in META_EXTS:
                continue
            src = os.path.join(cd2_dir, fn)
            dst = os.path.join(local_dir, fn)
            if not os.path.isfile(src):
                continue
            try:
                sz = os.path.getsize(src)
                if sz <= 0:
                    continue
                if os.path.isfile(dst) and os.path.getsize(dst) == sz:
                    continue
                _copy_file_with_owner(src, dst)
                copied += 1
            except Exception:
                pass
        return copied, ""

    def _run_atomic_pipeline_batch(self, new_tasks):
        with self._op_lock:
            with self._lock:
                rel_dirs = list(self.pending_targets)
                self.pending_targets = []
                self.pending_since = 0.0

            max_id = self.last_mdc_task_id
            numbers = []
            for t in new_tasks:
                if t["id"] > max_id:
                    max_id = t["id"]
                if t["number"]:
                    numbers.append(t["number"])
                rel = self.mdc_target_to_rel_dir(t["target_path"])
                if rel and rel not in rel_dirs:
                    rel_dirs.append(rel)

            label = ", ".join(numbers[:6]) + (f" 等 {len(numbers)} 部" if len(numbers) > 6 else "")
            if not label:
                label = f"{len(rel_dirs)} 个目录" if rel_dirs else "本批次"

            # Phase 2: Pre-stage metadata (.nfo + images) from CD2 BEFORE CMS creates .strm
            prestaged_total = 0
            if self.config.get("prestage_meta", True) and rel_dirs:
                self._set_phase("prestaging_meta", f"正在预置元数据（NFO/海报）到本地：{label}")
                for rel in rel_dirs:
                    # Wait briefly if CD2 folder still lacks .nfo
                    cd2_d = os.path.join(self.cd2_root, rel.strip("/"))
                    for _ in range(6):
                        if os.path.isdir(cd2_d) and any(f.lower().endswith(".nfo") for f in os.listdir(cd2_d)):
                            break
                        time.sleep(3)
                    c, _err = self._prestage_dir_from_cd2(rel)
                    prestaged_total += c
                if prestaged_total > 0:
                    time.sleep(3)
                self._add_event("prestage", f"元数据预置完成 ({label})", f"先落盘 {prestaged_total} 个 NFO/图片文件（早于 .strm 生成）")

            # Phase 3: Trigger CMS incremental sync (lift_sync)
            self._set_phase("syncing_cms", f"触发 CMS 增量同步生成 .strm：{label}")
            try:
                cms_res = self.cms.trigger_sync_lift()
                self._add_event("cms_sync", f"触发 CMS 增量同步 ({label})", cms_res.get("msg", ""), level="ok" if cms_res.get("ok") else "warn")
            except Exception as e:
                self._add_event("cms_sync", f"触发 CMS 增量同步失败 ({label})", str(e), level="err")

            # Update watermark
            if max_id > self.last_mdc_task_id:
                with self._lock:
                    self.last_mdc_task_id = max_id
                    self._save_state()

            # Wait for CMS to finish writing .strm and check post-sync integrity
            self._set_phase("verifying_fnos", f"等待 CMS 生成 .strm 并校验飞牛入库：{label}")
            time.sleep(20)

            # Re-check metadata presence (guards against CMS delete-event quirk)
            restored_post = 0
            target_strms = []
            for rel in rel_dirs:
                c, _ = self._prestage_dir_from_cd2(rel)
                restored_post += c
                ld = os.path.join(self.media_dir, rel.strip("/"))
                if os.path.isdir(ld):
                    for fn in os.listdir(ld):
                        if fn.lower().endswith(".strm"):
                            target_strms.append(os.path.join(ld, fn))

            if restored_post > 0:
                self._add_event("restore", f"CMS 同步后补回 {restored_post} 个元数据文件", label, level="warn")

            # Phase 4: Verify fnOS indexed each new .strm as Movie with NFO
            if target_strms:
                time.sleep(20)
                healed = 0
                ok_movies = 0
                snap = _copy_sqlite_snapshot(self.trim_db, "/tmp/pipe_trim_verify.db")
                for sp in target_strms:
                    st = self._trim_item_state(snap, sp) if snap else None
                    if st and st[0] == "Movie" and st[1]:
                        ok_movies += 1
                    elif self.config.get("auto_heal", True):
                        r = self.repair_item(sp, reason="流水线校验发现未完整入库")
                        if r.get("ok"):
                            healed += 1
                self._add_event(
                    "verify",
                    f"飞牛入库闭环校验完成 ({label})",
                    f"首次直达 Movie: {ok_movies}/{len(target_strms)}" + (f" · 自动修复: {healed}" if healed else ""),
                    level="ok",
                )

            # Refresh library index asynchronously
            threading.Thread(target=self.library_index.refresh, daemon=True).start()
            self._set_phase("idle", "等待 MDC 刮削完成事件或定时巡检")

    # ================= HEALTH PATROL & SELF-HEALING =================
    def _trim_item_state(self, trim_snap_path, ct_strm_path):
        if not trim_snap_path or not os.path.exists(trim_snap_path):
            return None
        conn = None
        try:
            conn = sqlite3.connect(trim_snap_path, timeout=4)
            host_p = self.to_host_path(ct_strm_path)
            return conn.execute(
                "SELECT type, nfo_path FROM item WHERE path=? ORDER BY (type='Movie') DESC LIMIT 1",
                (host_p,),
            ).fetchone()
        except Exception:
            return None
        finally:
            if conn:
                conn.close()

    def scan_issues(self):
        """Fast (<0.2s) local + SQLite scan for missing metadata or fnOS Video downgrades (ZERO CD2 FUSE walks)."""
        missing_meta = []
        missing_seen = set()
        video_downgrades = []

        # 1A. Fast SQLite check: files CMS cloud_data says were downloaded (action='DOWN', status=1) but missing on local disk
        cms_snap = _copy_sqlite_snapshot(self.cms_db, "/tmp/pipe_cms_scan.db")
        if cms_snap:
            conn = None
            try:
                conn = sqlite3.connect(cms_snap, timeout=4)
                dir_missing = {}
                for full_y_path, name in conn.execute("SELECT full_y_path, name FROM cloud_data WHERE action='DOWN' AND status=1 AND is_dir=0"):
                    if not full_y_path:
                        continue
                    ext = os.path.splitext(name or full_y_path)[1].lower()
                    if ext not in META_EXTS:
                        continue
                    local_file = os.path.join(self.media_dir, full_y_path.lstrip("/"))
                    local_dir = os.path.dirname(local_file)
                    if os.path.isfile(local_file) or not os.path.isdir(local_dir):
                        continue
                    # Only flag dirs that have a .strm file locally
                    try:
                        dfiles = os.listdir(local_dir)
                    except OSError:
                        continue
                    strms = [f for f in dfiles if f.lower().endswith(".strm")]
                    if not strms or len(strms) > 2:
                        continue
                    has_any_nfo = any(f.lower().endswith(".nfo") for f in dfiles)
                    has_any_img = any(os.path.splitext(f)[1].lower() in IMG_EXTS for f in dfiles)
                    if ext == ".nfo" and has_any_nfo:
                        continue
                    if ext in IMG_EXTS and has_any_img:
                        continue
                    if ext not in (".nfo",) and ext not in IMG_EXTS:
                        continue
                    info = dir_missing.setdefault(
                        local_dir,
                        {
                            "dir": local_dir,
                            "rel_dir": "/" + os.path.relpath(local_dir, self.media_dir).replace("\\", "/"),
                            "strm": os.path.join(local_dir, strms[0]),
                            "name": os.path.basename(local_dir),
                            "missing_nfo": not has_any_nfo,
                            "missing_img": not has_any_img,
                            "cd2_recoverable": True,
                        },
                    )
                for d, info in dir_missing.items():
                    missing_seen.add(d)
                    missing_meta.append(info)
            except Exception as e:
                print(f"[pipeline] cms scan warn: {e}", flush=True)
            finally:
                if conn:
                    conn.close()

        # 1B. Local-only fast walk of /media/R18/已整理/日本 (MDC target dir) to catch any dir missing NFO/images even if CMS missed DOWN
        jp_root = os.path.join(self.media_dir, "R18", "已整理", "日本")
        if os.path.isdir(jp_root):
            for root, _dirs, files in os.walk(jp_root):
                if root in missing_seen:
                    continue
                strms = [f for f in files if f.lower().endswith(".strm")]
                if not strms:
                    continue
                has_nfo = any(f.lower().endswith(".nfo") for f in files)
                has_img = any(os.path.splitext(f)[1].lower() in IMG_EXTS for f in files)
                if not has_nfo or not has_img:
                    rel_dir = "/" + os.path.relpath(root, self.media_dir).replace("\\", "/")
                    missing_seen.add(root)
                    missing_meta.append(
                        {
                            "dir": root,
                            "rel_dir": rel_dir,
                            "strm": os.path.join(root, strms[0]),
                            "name": os.path.basename(root),
                            "missing_nfo": not has_nfo,
                            "missing_img": not has_img,
                            "cd2_recoverable": True,
                        }
                    )

        # 2. Scan trimmedia.db snapshot for Video-downgraded .strm items that have local .nfo (or in missing_meta)
        snap = _copy_sqlite_snapshot(self.trim_db, "/tmp/pipe_trim_scan.db")
        if snap:
            conn = None
            try:
                conn = sqlite3.connect(snap, timeout=4)
                rows = conn.execute(
                    "SELECT path, type, nfo_path FROM item WHERE path LIKE '%.strm' AND type='Video'"
                ).fetchall()
                seen = set()
                for host_path, itype, nfo_p in rows:
                    ct_path = self.to_container_path(host_path)
                    if ct_path in seen or not os.path.isfile(ct_path):
                        continue
                    seen.add(ct_path)
                    d = os.path.dirname(ct_path)
                    rel_dir = "/" + os.path.relpath(d, self.media_dir).replace("\\", "/")
                    skip_list = self.config.get("skip_substr") or []
                    if any(sk and sk in rel_dir for sk in skip_list):
                        continue
                    stem = os.path.splitext(os.path.basename(ct_path))[0]
                    nfo_cand = os.path.join(d, stem + ".nfo")
                    if not os.path.isfile(nfo_cand):
                        nfo_cand = os.path.join(d, "movie.nfo")
                    has_movie_nfo = False
                    if os.path.isfile(nfo_cand):
                        try:
                            head = open(nfo_cand, "r", encoding="utf-8", errors="ignore").read(400).lower()
                            has_movie_nfo = "<movie" in head
                        except Exception:
                            has_movie_nfo = True
                    if has_movie_nfo or d in missing_seen or "/R18/已整理/日本/" in rel_dir:
                        video_downgrades.append(
                            {
                                "strm": ct_path,
                                "rel_dir": rel_dir,
                                "name": os.path.basename(d),
                                "trim_type": itype,
                                "has_local_nfo": has_movie_nfo,
                                "fail_count": self.failed_counts.get(ct_path, 0),
                            }
                        )
            except Exception as e:
                print(f"[pipeline] trim scan warn: {e}", flush=True)
            finally:
                if conn:
                    conn.close()

        summary = {
            "missing_meta": missing_meta[:60],
            "video_downgrades": video_downgrades[:60],
            "missing_meta_count": len(missing_meta),
            "video_downgrades_count": len(video_downgrades),
            "checked_at": _now_str(),
        }
        with self._lock:
            self.last_patrol_ts = time.time()
            self.last_patrol_summary = summary
        return summary

    def repair_item(self, ct_strm_path, reason="手动修复"):
        """Restore missing metadata from CD2, then atomically rebuild dir so fnOS indexes as Movie + NFO."""
        ct_strm_path = self.to_container_path(ct_strm_path)
        if not ct_strm_path.lower().endswith(".strm") or not os.path.isfile(ct_strm_path):
            return {"ok": False, "msg": "目标 .strm 文件不存在"}
        d = os.path.dirname(ct_strm_path)
        rel_dir = "/" + os.path.relpath(d, self.media_dir).replace("\\", "/")
        name = os.path.basename(d)

        # Step 1: Safety check — NEVER touch directories containing real video files
        try:
            files = os.listdir(d)
        except OSError as e:
            return {"ok": False, "msg": f"无法读取目录: {e}"}
        real_vids = [f for f in files if os.path.splitext(f)[1].lower() in REAL_VIDEO_EXTS]
        if real_vids:
            return {"ok": False, "msg": f"安全拦截：目录含真实视频文件 ({real_vids[0]})，不执行目录重建"}

        # Step 2: Restore missing .nfo / images from CD2 first
        copied, _ = self._prestage_dir_from_cd2(rel_dir)
        files = os.listdir(d)
        stem = os.path.splitext(os.path.basename(ct_strm_path))[0]
        nfo_file = next((x for x in (stem + ".nfo", "movie.nfo") if x in files), None)
        if not nfo_file:
            # Also look for any .nfo in folder
            nfo_file = next((x for x in files if x.lower().endswith(".nfo")), None)
        if not nfo_file:
            return {"ok": False, "msg": f"本地与 CD2 均未找到 .nfo 文件（已补回 {copied} 个文件）"}

        strms = [f for f in files if f.lower().endswith(".strm")]
        if len(strms) > 2:
            # Never rmtree multi-episode TV season folders; only restore missing metadata in-place
            msg = f"多集目录仅原地补回元数据（共补回 {copied} 个文件），不执行删目录重建"
            self._add_event("restore", f"{name} 元数据补回", msg, level="ok")
            return {"ok": True, "msg": msg, "name": name, "restored_files": copied, "elapsed_sec": 0}
        meta_files = [f for f in files if f not in strms]

        # Step 3: Backup directory cleanly
        safe_tag = "".join(c if c.isalnum() or c in "-._" else "_" for c in name)[:50]
        bdir = os.path.join(self.backup_dir, f"{safe_tag}-{time.strftime('%Y%m%d%H%M%S')}")
        os.makedirs(bdir, exist_ok=True)
        try:
            for f in files:
                src_f = os.path.join(d, f)
                if os.path.isfile(src_f):
                    shutil.copy2(src_f, os.path.join(bdir, f))
        except Exception as e:
            return {"ok": False, "msg": f"备份失败，已中止操作: {e}"}

        # Step 4: Atomic rebuild: remove dir -> wait 5s -> put NFO & images -> wait 7s -> put .strm
        t0 = time.monotonic()
        st_dir = os.stat(d)
        shutil.rmtree(d)
        time.sleep(5)
        os.makedirs(d, exist_ok=True)
        try:
            os.chmod(d, 0o700)
            os.chown(d, st_dir.st_uid, st_dir.st_gid)
        except Exception:
            pass

        for f in meta_files:
            src_b = os.path.join(bdir, f)
            if os.path.isfile(src_b):
                _copy_file_with_owner(src_b, os.path.join(d, f))
        time.sleep(7)
        for f in strms:
            src_b = os.path.join(bdir, f)
            if os.path.isfile(src_b):
                _copy_file_with_owner(src_b, os.path.join(d, f))

        # Step 5: Poll trimmedia.db up to 75s to confirm fnOS indexed as Movie + NFO
        verified = False
        nfo_bound = ""
        deadline = time.time() + 75
        while time.time() < deadline:
            snap = _copy_sqlite_snapshot(self.trim_db, "/tmp/pipe_trim_heal.db")
            st = self._trim_item_state(snap, ct_strm_path) if snap else None
            if st and st[0] == "Movie" and st[1]:
                verified = True
                nfo_bound = os.path.basename(st[1])
                break
            time.sleep(5)

        elapsed = round(time.monotonic() - t0, 1)
        if verified:
            with self._lock:
                self.failed_counts.pop(ct_strm_path, None)
                self._save_state()
            msg = f"修复成功（飞牛已识别 Movie, nfo={nfo_bound}, 补回 {copied} 个文件, {elapsed}s）"
            self._add_event("heal", f"{name} 修复成功", f"{reason} · {msg}", level="ok")
            self._prune_old_backups()
            return {"ok": True, "msg": msg, "name": name, "restored_files": copied, "elapsed_sec": elapsed}

        with self._lock:
            self.failed_counts[ct_strm_path] = self.failed_counts.get(ct_strm_path, 0) + 1
            self._save_state()
        msg = f"目录已按序重建（补回 {copied} 个文件, {elapsed}s），等待飞牛影视完成扫描"
        self._add_event("heal", f"{name} 重建完成（待确认）", msg, level="warn")
        return {"ok": False, "msg": msg, "name": name, "restored_files": copied, "elapsed_sec": elapsed}

    def _prune_old_backups(self, keep=80):
        try:
            entries = sorted(
                [os.path.join(self.backup_dir, x) for x in os.listdir(self.backup_dir)],
                key=lambda p: os.path.getmtime(p),
                reverse=True,
            )
            for old in entries[keep:]:
                shutil.rmtree(old, ignore_errors=True)
        except Exception:
            pass

    def run_patrol(self, auto_heal=None, max_heal=3):
        summary = self.scan_issues()
        do_heal = self.config.get("auto_heal", True) if auto_heal is None else bool(auto_heal)
        healed = []
        if do_heal:
            with self._op_lock:
                targets = []
                for it in summary["missing_meta"]:
                    if it["cd2_recoverable"] and self.failed_counts.get(it["strm"], 0) < 3:
                        targets.append(it["strm"])
                for it in summary["video_downgrades"]:
                    if it["strm"] not in targets and self.failed_counts.get(it["strm"], 0) < 3:
                        targets.append(it["strm"])

                for sp in targets[:max_heal]:
                    r = self.repair_item(sp, reason="巡检自愈")
                    healed.append({"strm": sp, **r})

            if healed:
                summary = self.scan_issues()
        return {"ok": True, "summary": summary, "healed": healed}

    def _patrol_loop(self):
        time.sleep(25)
        while True:
            try:
                if self.config.get("enabled", True):
                    self.run_patrol(auto_heal=self.config.get("auto_heal", True), max_heal=3)
            except Exception as e:
                print(f"[pipeline] patrol warn: {e}", flush=True)
            interval = max(60, int(self.config.get("patrol_sec", 300)))
            time.sleep(interval)

    def update_config(self, cfg):
        with self._lock:
            if "enabled" in cfg:
                self.config["enabled"] = bool(cfg["enabled"])
            if "debounce_sec" in cfg:
                self.config["debounce_sec"] = max(10, min(300, int(cfg["debounce_sec"])))
            if "prestage_meta" in cfg:
                self.config["prestage_meta"] = bool(cfg["prestage_meta"])
            if "auto_heal" in cfg:
                self.config["auto_heal"] = bool(cfg["auto_heal"])
            if "patrol_sec" in cfg:
                self.config["patrol_sec"] = max(60, min(3600, int(cfg["patrol_sec"])))
            self._save_state()
        return {"ok": True, "config": dict(self.config)}

    def get_status(self):
        with self._lock:
            return {
                "ok": True,
                "phase": self.phase,
                "phase_detail": self.phase_detail,
                "config": dict(self.config),
                "last_mdc_task_id": self.last_mdc_task_id,
                "pending_count": len(self.pending_targets),
                "patrol": self.last_patrol_summary,
                "events": list(self.events)[:60],
            }
