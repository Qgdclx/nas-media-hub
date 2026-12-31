#!/usr/bin/env python3
"""Client for local MDC-NG (mdcng/mdc) via official Next.js session + read-only DB."""
import http.cookiejar
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request

# Official Next.js Server Action IDs from MDC-NG frontend build
ACTION_LOGIN = "6077f59ec38e584cdbe59be3dfa30f0b2a673f0419"
ACTION_GET_TASKS = "40175370ea0cb1f0d1d85305a4fcf4d169dc1cfc16"
ACTION_RESTART_TASK = "7022b1577f2d04faebe4f4507eebf2329203638bf7"
ACTION_RESTART_BATCH = "7843f44101e01aa39439c0866d7aa41473907b6901"
ACTION_STOP_TASK = "40ddbc6f440d7dd155fac0e9bed581d408471c6937"
ACTION_REORGANIZE = "7cb671de03c444a24e1ae5c89062cd51309fe9c49c"
ACTION_DELETE_TASKS = "787f244c36abcc116fce57e782c5d9b66afb61c8d2"
ACTION_CREATE_MANUAL_JOB = "7cae04395aa159ff837a4b1ead83c053a8dac5204f"
ACTION_RESTART_JOBS = "4034316a00746295d0d78d36f40f076217636fd9ca"
ACTION_STOP_JOBS = "40d2297aaeb64f011fa577f51339e1becf04e07e56"

STATUS_LABELS = {
    -2: "已中止",
    -1: "失败",
    0: "等待中",
    1: "刮削中",
    2: "成功",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _parse_rsc(text):
    """Extract JSON result or error message from Next.js text/x-component output."""
    result = None
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        idx, rest = line.split(":", 1)
        if idx == "1":
            if rest.startswith("E"):
                return {"_rsc_error": rest[1:]}
            try:
                result = json.loads(rest)
            except Exception:
                result = rest
    return result


class MDCClient:
    def __init__(self, base_url, mdc_dir="/mdc-config", username="", password="", timeout=20):
        self.base_url = base_url.rstrip("/")
        self.mdc_dir = mdc_dir
        self._explicit_user = (username or "").strip()
        self._explicit_pass = (password or "").strip()
        self.timeout = timeout
        self._lock = threading.Lock()
        self._cj = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._cj), _NoRedirect())
        self._logged_in_ts = 0.0

    def _get_creds(self):
        if self._explicit_user and self._explicit_pass:
            return self._explicit_user, self._explicit_pass
        # Read from mounted docker-compose.yml if present
        user, pw = self._explicit_user, self._explicit_pass
        dc_path = os.path.join(self.mdc_dir, "docker-compose.yml")
        if os.path.exists(dc_path):
            try:
                text = open(dc_path, "r", encoding="utf-8", errors="ignore").read()
                m_u = re.search(r"MDC_USERNAME\s*=\s*([^\s#\"']+)", text)
                m_p = re.search(r"MDC_PASSWORD\s*=\s*([^\s#\"']+)", text)
                if m_u and not user:
                    user = m_u.group(1).strip()
                if m_p and not pw:
                    pw = m_p.group(1).strip()
            except Exception:
                pass
        return user, pw

    def _has_session(self):
        return any(c.name == "session" and c.value for c in self._cj)

    def login(self, force=False):
        with self._lock:
            now = time.time()
            if not force and self._has_session() and (now - self._logged_in_ts) < 3600 * 6:
                return True
            user, pw = self._get_creds()
            if not user or not pw:
                return False
            self._cj.clear()
            boundary = "----NasHubMdcLoginBoundary7741"
            body = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="1_username"\r\n\r\n{user}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="1_password"\r\n\r\n{pw}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="0"\r\n\r\n["$undefined","$K1"]\r\n'
                f"--{boundary}--\r\n"
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}/login",
                data=body,
                headers={
                    "Accept": "text/x-component",
                    "Next-Action": ACTION_LOGIN,
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "User-Agent": "nas-hub/1.2",
                },
                method="POST",
            )
            try:
                resp = self._opener.open(req, timeout=8)
                resp.read(512)
            except urllib.error.HTTPError as e:
                # Next.js redirect("/") returns 303 with Set-Cookie: session=...
                if e.code not in (302, 303, 307):
                    raise RuntimeError(f"MDC 登录失败 (HTTP {e.code})")
            if self._has_session():
                self._logged_in_ts = now
                return True
            raise RuntimeError("MDC 登录未返回有效会话 Cookie")

    def _call_action(self, action_id, payload, route="/", is_multipart=False, boundary=None):
        self.login(force=False)
        for attempt in range(2):
            if is_multipart:
                data = payload
                ctype = f"multipart/form-data; boundary={boundary}"
            else:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                ctype = "text/plain;charset=UTF-8"
            req = urllib.request.Request(
                f"{self.base_url}{route}",
                data=data,
                headers={
                    "Accept": "text/x-component",
                    "Next-Action": action_id,
                    "Content-Type": ctype,
                    "User-Agent": "nas-hub/1.2",
                },
                method="POST",
            )
            try:
                with self._opener.open(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                    parsed = _parse_rsc(raw)
                    if isinstance(parsed, dict) and "_rsc_error" in parsed:
                        raise RuntimeError(f"MDC 执行异常: {parsed['_rsc_error']}")
                    return parsed
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location", "") if e.headers else ""
                if e.code in (302, 303, 307) and "/login" in loc and attempt == 0:
                    self.login(force=True)
                    continue
                err_raw = e.read(300).decode("utf-8", "replace")
                raise RuntimeError(f"MDC 请求失败 (HTTP {e.code}): {err_raw[:150]}")
        raise RuntimeError("MDC 会话失效")

    def _read_config(self):
        cfg_path = os.path.join(self.mdc_dir, "config.json")
        if not os.path.exists(cfg_path):
            return {}
        try:
            cfg = json.load(open(cfg_path, "r", encoding="utf-8"))
            common = cfg.get("common") or {}
            return {
                "target_folder": common.get("target_folder") or "/media/已整理/日本",
                "link_mode": common.get("link_mode", 2),
                "delete_empty_parent_after_move": bool(common.get("delete_empty_parent_after_move", True)),
                "watcher_enabled": bool(common.get("watcher_enabled", False)),
                "watch_dirs": [w.get("path") for w in (common.get("watch_dirs") or []) if isinstance(w, dict) and w.get("path")],
            }
        except Exception:
            return {}

    def _open_db(self):
        db_path = os.path.join(self.mdc_dir, "data", "mdc_ng.db")
        if not os.path.exists(db_path):
            return None
        return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=4)

    def check_health(self):
        t0 = time.monotonic()
        online = False
        try:
            req = urllib.request.Request(f"{self.base_url}/login", method="GET")
            with urllib.request.urlopen(req, timeout=4) as r:
                online = r.status in (200, 302, 307)
        except urllib.error.HTTPError as e:
            online = e.code in (200, 302, 307)
        except Exception:
            online = False
        ms = round((time.monotonic() - t0) * 1000, 1)

        counts = {"total": 0, "success": 0, "failed": 0, "running": 0, "waiting": 0, "aborted": 0}
        conn = self._open_db()
        if conn:
            try:
                for st, cnt in conn.execute("SELECT status, COUNT(*) FROM task GROUP BY status"):
                    counts["total"] += cnt
                    if st == 2:
                        counts["success"] = cnt
                    elif st == -1:
                        counts["failed"] = cnt
                    elif st == 1:
                        counts["running"] = cnt
                    elif st == 0:
                        counts["waiting"] = cnt
                    elif st == -2:
                        counts["aborted"] = cnt
            except Exception:
                pass
            finally:
                conn.close()

        return {"ok": online, "ms": ms, "counts": counts, "config": self._read_config()}

    def list_tasks(self, page=1, page_size=20, status=None, q=""):
        conn = self._open_db()
        if not conn:
            return {"ok": False, "msg": "未找到 MDC 数据库", "data": [], "total": 0}
        try:
            where = []
            args = []
            if status not in (None, ""):
                where.append("status = ?")
                args.append(int(status))
            if q:
                like = f"%{q}%"
                where.append("(number LIKE ? OR source_path LIKE ? OR target_path LIKE ? OR actors LIKE ? OR error_message LIKE ?)")
                args.extend([like, like, like, like, like])
            w_sql = (" WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute(f"SELECT COUNT(*) FROM task{w_sql}", args).fetchone()[0]
            offset = (max(1, page) - 1) * page_size
            rows = conn.execute(
                f"SELECT id, manual_job_id, trigger, source_path, target_dir, target_path, link_mode, status, stage, "
                f"number, actors, error_message, created_at, started_at, end_at "
                f"FROM task{w_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, offset],
            ).fetchall()
            items = []
            for r in rows:
                items.append(
                    {
                        "id": r[0],
                        "manual_job_id": r[1],
                        "trigger": r[2],
                        "source_path": r[3] or "",
                        "target_dir": r[4] or "",
                        "target_path": r[5] or "",
                        "link_mode": r[6],
                        "status": r[7],
                        "status_label": STATUS_LABELS.get(r[7], str(r[7])),
                        "stage": r[8],
                        "number": r[9] or "",
                        "actors": r[10] or "",
                        "error_message": r[11] or "",
                        "created_at": str(r[12] or "")[:19],
                        "started_at": str(r[13] or "")[:19],
                        "end_at": str(r[14] or "")[:19],
                    }
                )
            return {"ok": True, "data": items, "total": total, "page": page, "page_size": page_size}
        finally:
            conn.close()

    def get_task_logs(self, task_id, limit=200):
        conn = self._open_db()
        if not conn:
            return {"ok": False, "msg": "未找到 MDC 数据库", "logs": []}
        try:
            trow = conn.execute(
                "SELECT id, status, stage, number, source_path, target_path, actors, error_message, created_at, end_at "
                "FROM task WHERE id=?",
                (int(task_id),),
            ).fetchone()
            if not trow:
                return {"ok": False, "msg": "任务不存在", "logs": []}
            logs = [
                {"id": r[0], "stage": r[1], "level": r[2], "message": r[3], "session_id": r[4]}
                for r in conn.execute(
                    "SELECT id, stage, level, message, session_id FROM log WHERE task_id=? ORDER BY id DESC LIMIT ?",
                    (int(task_id), limit),
                ).fetchall()
            ]
            logs.reverse()
            return {
                "ok": True,
                "task": {
                    "id": trow[0],
                    "status": trow[1],
                    "status_label": STATUS_LABELS.get(trow[1], str(trow[1])),
                    "stage": trow[2],
                    "number": trow[3] or "",
                    "source_path": trow[4] or "",
                    "target_path": trow[5] or "",
                    "actors": trow[6] or "",
                    "error_message": trow[7] or "",
                    "created_at": str(trow[8] or "")[:19],
                    "end_at": str(trow[9] or "")[:19],
                },
                "logs": logs,
            }
        finally:
            conn.close()

    def list_manual_jobs(self, limit=20):
        conn = self._open_db()
        if not conn:
            return {"ok": False, "data": []}
        try:
            rows = conn.execute(
                "SELECT id, source_pathes, target_dir, link_mode, total_count, finish_count, skip_count, error_count, "
                "status, stage, error_message, created_at, end_at FROM manual_job ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            jobs = []
            for r in rows:
                try:
                    paths = json.loads(r[1]) if r[1] else []
                except Exception:
                    paths = [r[1]] if r[1] else []
                jobs.append(
                    {
                        "id": r[0],
                        "source_pathes": paths,
                        "target_dir": r[2] or "",
                        "link_mode": r[3],
                        "total_count": r[4] or 0,
                        "finish_count": r[5] or 0,
                        "skip_count": r[6] or 0,
                        "error_count": r[7] or 0,
                        "status": r[8],
                        "status_label": STATUS_LABELS.get(r[8], str(r[8])),
                        "stage": r[9],
                        "error_message": r[10] or "",
                        "created_at": str(r[11] or "")[:19],
                        "end_at": str(r[12] or "")[:19],
                    }
                )
            return {"ok": True, "data": jobs}
        finally:
            conn.close()

    def restart_task(self, task_id, overwrite_id=None, url_override=None):
        res = self._call_action(ACTION_RESTART_TASK, [int(task_id), overwrite_id or None, url_override or None])
        return {"ok": True, "msg": "已提交重试", "data": res}

    def restart_tasks_batch(self, task_ids):
        ids = [int(x) for x in task_ids]
        res = self._call_action(ACTION_RESTART_BATCH, [ids, False])
        return {"ok": True, "msg": f"已提交重试 {len(ids)} 条任务", "data": res}

    def stop_task(self, task_id):
        res = self._call_action(ACTION_STOP_TASK, [int(task_id)])
        return {"ok": True, "msg": "已发送停止指令", "data": res}

    def reorganize_tasks(self, task_ids, use_global_config=True):
        ids = [int(x) for x in task_ids]
        res = self._call_action(ACTION_REORGANIZE, [ids, False, None, bool(use_global_config)])
        return {"ok": True, "msg": f"已提交重新整理 {len(ids)} 条任务", "data": res}

    def create_manual_job(self, paths=None, target_folder=None, link_mode=None, delete_empty_parent=None):
        cfg = self._read_config()
        use_paths = paths if paths else (cfg.get("watch_dirs") or ["/media/未整理/日本"])
        if isinstance(use_paths, str):
            use_paths = [p.strip() for p in use_paths.splitlines() if p.strip()]
        use_target = (target_folder or "").strip() or cfg.get("target_folder") or "/media/已整理/日本"
        use_link = cfg.get("link_mode", 2) if link_mode is None else int(link_mode)
        use_del = cfg.get("delete_empty_parent_after_move", True) if delete_empty_parent is None else bool(delete_empty_parent)

        ts_id = str(int(time.time() * 1000))
        boundary = "----NasHubMdcJobBoundary8821"
        args_json = json.dumps([ts_id, None, use_paths, "$undefined", "$K1"], ensure_ascii=False)
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="1_target_folder"\r\n\r\n{use_target}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="1_link_mode"\r\n\r\n{use_link}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="1_delete_empty_parent_after_move"\r\n\r\n{"true" if use_del else "false"}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="0"\r\n\r\n{args_json}\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        res = self._call_action(ACTION_CREATE_MANUAL_JOB, body, route="/manual-jobs", is_multipart=True, boundary=boundary)
        if isinstance(res, dict) and res.get("status") == "ERROR":
            return {"ok": False, "msg": res.get("message") or "创建手动任务失败", "data": res}
        return {"ok": True, "msg": f"已创建手动刮削任务（{len(use_paths)} 个目录）", "data": res}

    def restart_manual_jobs(self, job_ids):
        ids = [int(x) for x in job_ids]
        res = self._call_action(ACTION_RESTART_JOBS, [ids], route="/manual-jobs")
        return {"ok": True, "msg": "已重启手动任务", "data": res}

    def stop_manual_jobs(self, job_ids):
        ids = [int(x) for x in job_ids]
        res = self._call_action(ACTION_STOP_JOBS, [ids], route="/manual-jobs")
        return {"ok": True, "msg": "已终止手动任务", "data": res}
