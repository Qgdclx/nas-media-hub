#!/usr/bin/env python3
"""qBittorrent WebUI API v2 client for NAS Hub (pure stdlib, v4.x & v5.x compatible)."""
import base64
import collections
import http.cookiejar
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

STATE_LABELS = {
    "downloading": ("下载中", "downloading"),
    "forcedDL": ("强制下载", "downloading"),
    "metaDL": ("获取元数据", "downloading"),
    "allocating": ("分配空间", "downloading"),
    "checkingDL": ("校验中", "downloading"),
    "queuedDL": ("排队下载", "downloading"),
    "stalledDL": ("等待做种", "downloading"),
    "uploading": ("做种上传", "seeding"),
    "forcedUP": ("强制做种", "seeding"),
    "stalledUP": ("做种中", "seeding"),
    "queuedUP": ("排队做种", "seeding"),
    "checkingUP": ("校验中", "seeding"),
    "pausedDL": ("已暂停", "paused"),
    "stoppedDL": ("已停止", "paused"),
    "pausedUP": ("已完成", "completed"),
    "stoppedUP": ("已完成", "completed"),
    "checkingResumeData": ("恢复校验", "paused"),
    "moving": ("移动中", "downloading"),
    "error": ("错误", "errored"),
    "missingFiles": ("文件缺失", "errored"),
    "unknown": ("未知", "errored"),
}


class QBClient:
    def __init__(self, base_url="http://127.0.0.1:18080", username="", password=""):
        self.base_url = (base_url or "http://127.0.0.1:18080").rstrip("/")
        self.username = (username or "").strip()
        self.password = password or ""
        self._cj = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._cj))
        self._lock = threading.RLock()
        self._version = ""
        self._webapi_version = ""
        self._is_v5 = False
        self._speed_history = collections.deque(maxlen=40)
        self._last_transfer = {}
        self._online = False
        threading.Thread(target=self._speed_loop, daemon=True).start()

    def _login(self):
        if not self.username:
            return False
        data = urllib.parse.urlencode({"username": self.username, "password": self.password}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/v2/auth/login",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": self.base_url},
            method="POST",
        )
        with self._opener.open(req, timeout=6) as r:
            body = r.read().decode("utf-8", "replace").strip()
            return body.lower().startswith("ok")

    def _req(self, method, path, params=None, form=None, multipart=None, timeout=8, _retry=True):
        url = f"{self.base_url}/api/v2{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None
        headers = {"Referer": self.base_url, "Origin": self.base_url}
        if multipart is not None:
            boundary = f"----NasHubQB{uuid.uuid4().hex}"
            chunks = []
            for k, v in (multipart.get("fields") or {}).items():
                if v is None or v == "":
                    continue
                chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
            for fname, fbytes in (multipart.get("files") or []):
                safe_fn = (fname or "upload.torrent").replace('"', "_")
                chunks.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"torrents\"; filename=\"{safe_fn}\"\r\nContent-Type: application/x-bittorrent\r\n\r\n".encode("utf-8")
                    + fbytes
                    + b"\r\n"
                )
            chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
            data = b"".join(chunks)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif method == "POST":
            data = b""

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 403 and _retry and self._login():
                return self._req(method, path, params=params, form=form, multipart=multipart, timeout=timeout, _retry=False)
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", "replace").strip()
            except Exception:
                pass
            raise RuntimeError(f"qB HTTP {e.code}: {err_body or e.reason}")

    def _ensure_version(self):
        if self._version:
            return
        try:
            _, ver = self._req("GET", "/app/version", timeout=4)
            _, api = self._req("GET", "/app/webapiVersion", timeout=4)
            self._version = ver.strip()
            self._webapi_version = api.strip()
            parts = [int(x) for x in self._webapi_version.split(".") if x.isdigit()]
            self._is_v5 = (len(parts) >= 2 and (parts[0] > 2 or (parts[0] == 2 and parts[1] >= 11)))
        except Exception:
            pass

    def _speed_loop(self):
        time.sleep(1.5)
        while True:
            try:
                self._ensure_version()
                _, raw = self._req("GET", "/transfer/info", timeout=4)
                ti = json.loads(raw)
                with self._lock:
                    self._online = True
                    self._last_transfer = ti
                    self._speed_history.append(
                        {
                            "t": time.strftime("%H:%M:%S"),
                            "dl": int(ti.get("dl_info_speed") or 0),
                            "up": int(ti.get("up_info_speed") or 0),
                        }
                    )
            except Exception:
                with self._lock:
                    self._online = False
            time.sleep(3.0)

    @staticmethod
    def _tracker_host(tracker_url):
        if not tracker_url:
            return ""
        try:
            return urllib.parse.urlsplit(tracker_url).hostname or ""
        except Exception:
            return ""

    def _normalize_torrent(self, t):
        st = t.get("state") or "unknown"
        st_label, st_group = STATE_LABELS.get(st, (st, "other"))
        prog = float(t.get("progress") or 0.0)
        dl = int(t.get("dlspeed") or 0)
        up = int(t.get("upspeed") or 0)
        eta = int(t.get("eta") or 0)
        if eta >= 8640000 or eta < 0:
            eta = -1
        tags_raw = str(t.get("tags") or "")
        tags = [x.strip() for x in tags_raw.split(",") if x.strip()]
        return {
            "hash": t.get("hash") or "",
            "name": t.get("name") or "",
            "size": int(t.get("size") or t.get("total_size") or 0),
            "completed": int(t.get("completed") or 0),
            "progress": round(prog * 100.0, 1),
            "dlspeed": dl,
            "upspeed": up,
            "state": st,
            "state_label": st_label,
            "state_group": st_group,
            "active": (dl > 0 or up > 0),
            "category": t.get("category") or "",
            "tags": tags,
            "save_path": t.get("save_path") or "",
            "ratio": round(float(t.get("ratio") or 0.0), 2),
            "eta": eta,
            "num_seeds": int(t.get("num_seeds") or 0),
            "num_complete": int(t.get("num_complete") or 0),
            "num_leechs": int(t.get("num_leechs") or 0),
            "num_incomplete": int(t.get("num_incomplete") or 0),
            "uploaded": int(t.get("uploaded") or 0),
            "downloaded": int(t.get("downloaded") or 0),
            "added_on": int(t.get("added_on") or 0),
            "completion_on": int(t.get("completion_on") or 0),
            "tracker_host": self._tracker_host(t.get("tracker")),
        }

    def get_status(self):
        t0 = time.monotonic()
        try:
            self._ensure_version()
            _, raw_main = self._req("GET", "/sync/maindata", params={"rid": 0}, timeout=8)
            md = json.loads(raw_main)
            ss = md.get("server_state") or {}
            cats_map = md.get("categories") or {}
            torrents_map = md.get("torrents") or {}

            torrents = []
            counts = {"all": 0, "active": 0, "downloading": 0, "seeding": 0, "completed": 0, "paused": 0, "errored": 0}
            for h, t in torrents_map.items():
                if not t.get("hash"):
                    t["hash"] = h
                nt = self._normalize_torrent(t)
                torrents.append(nt)
                counts["all"] += 1
                if nt["active"]:
                    counts["active"] += 1
                g = nt["state_group"]
                if g in counts:
                    counts[g] += 1
                if nt["progress"] >= 100.0 and g != "completed":
                    counts["completed"] += 1

            # Default sort: active speed desc, then added_on desc
            torrents.sort(key=lambda x: (-(x["dlspeed"] + x["upspeed"]), -x["added_on"]))

            categories = [
                {"name": name, "savePath": (info.get("savePath") or "")}
                for name, info in sorted(cats_map.items())
            ]

            default_save_path = ""
            try:
                _, raw_prefs = self._req("GET", "/app/preferences", timeout=4)
                prefs = json.loads(raw_prefs)
                default_save_path = prefs.get("save_path") or ""
                alt_dl = int(prefs.get("alt_dl_limit") or 0)
                alt_up = int(prefs.get("alt_up_limit") or 0)
            except Exception:
                alt_dl = alt_up = 0

            with self._lock:
                self._online = True
                hist = list(self._speed_history)

            return {
                "ok": True,
                "online": True,
                "ms": round((time.monotonic() - t0) * 1000, 1),
                "version": self._version,
                "webapi_version": self._webapi_version,
                "connection_status": ss.get("connection_status") or "unknown",
                "dht_nodes": int(ss.get("dht_nodes") or 0),
                "dl_speed": int(ss.get("dl_info_speed") or 0),
                "up_speed": int(ss.get("up_info_speed") or 0),
                "dl_data": int(ss.get("dl_info_data") or 0),
                "up_data": int(ss.get("up_info_data") or 0),
                "alltime_dl": int(ss.get("alltime_dl") or 0),
                "alltime_ul": int(ss.get("alltime_ul") or 0),
                "dl_limit": int(ss.get("dl_rate_limit") or 0),
                "up_limit": int(ss.get("up_rate_limit") or 0),
                "alt_speed": bool(ss.get("use_alt_speed_limits")),
                "alt_dl_limit": alt_dl,
                "alt_up_limit": alt_up,
                "free_space_on_disk": int(ss.get("free_space_on_disk") or 0),
                "default_save_path": default_save_path,
                "counts": counts,
                "categories": categories,
                "torrents": torrents,
                "speed_history": hist,
            }
        except Exception as e:
            with self._lock:
                self._online = False
            return {"ok": False, "online": False, "msg": f"连接 qBittorrent 失败: {e}", "torrents": [], "categories": [], "counts": {}}

    def get_brief(self):
        t0 = time.monotonic()
        try:
            self._ensure_version()
            _, raw = self._req("GET", "/transfer/info", timeout=3)
            ti = json.loads(raw)
            _, raw_t = self._req("GET", "/torrents/info", timeout=4)
            tlist = json.loads(raw_t)
            dl_cnt = sum(1 for t in tlist if STATE_LABELS.get(t.get("state"), ("", ""))[1] == "downloading")
            seed_cnt = sum(1 for t in tlist if STATE_LABELS.get(t.get("state"), ("", ""))[1] == "seeding")
            err_cnt = sum(1 for t in tlist if STATE_LABELS.get(t.get("state"), ("", ""))[1] == "errored")
            return {
                "ok": True,
                "ms": round((time.monotonic() - t0) * 1000, 1),
                "version": self._version,
                "connection_status": ti.get("connection_status") or "",
                "dl_speed": int(ti.get("dl_info_speed") or 0),
                "up_speed": int(ti.get("up_info_speed") or 0),
                "total": len(tlist),
                "downloading": dl_cnt,
                "seeding": seed_cnt,
                "errored": err_cnt,
            }
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def get_torrent_files(self, torrent_hash):
        h = (torrent_hash or "").strip()
        if not h:
            return {"ok": False, "msg": "缺少种子 hash"}
        try:
            _, raw = self._req("GET", "/torrents/files", params={"hash": h}, timeout=8)
            files = json.loads(raw)
            out = [
                {
                    "name": f.get("name") or "",
                    "size": int(f.get("size") or 0),
                    "progress": round(float(f.get("progress") or 0.0) * 100.0, 1),
                    "priority": int(f.get("priority") or 0),
                }
                for f in files
            ]
            return {"ok": True, "files": out}
        except Exception as e:
            return {"ok": False, "msg": f"读取文件列表失败: {e}"}

    def add_torrents(self, urls="", files=None, category="", save_path="", tags="", paused=False, dl_limit_kb=0, up_limit_kb=0):
        urls = (urls or "").strip()
        files = files or []
        if not urls and not files:
            return {"ok": False, "msg": "请粘贴磁力/种子链接或选择 .torrent 文件"}
        fields = {}
        if urls:
            fields["urls"] = urls
        if category:
            fields["category"] = category.strip()
        if save_path:
            fields["savepath"] = save_path.strip()
        if tags:
            fields["tags"] = tags.strip()
        if paused:
            fields["paused"] = "true"
            fields["stopped"] = "true"
        if dl_limit_kb and int(dl_limit_kb) > 0:
            fields["dlLimit"] = str(int(dl_limit_kb) * 1024)
        if up_limit_kb and int(up_limit_kb) > 0:
            fields["upLimit"] = str(int(up_limit_kb) * 1024)

        decoded_files = []
        for item in files:
            b64 = item.get("content_b64") or ""
            fname = item.get("name") or "upload.torrent"
            if b64:
                decoded_files.append((fname, base64.b64decode(b64)))

        try:
            _, body = self._req("POST", "/torrents/add", multipart={"fields": fields, "files": decoded_files}, timeout=15)
            ok = body.strip().lower().startswith("ok") or body.strip() == ""
            return {"ok": ok, "msg": "已添加到 qBittorrent 下载队列" if ok else f"qB 返回: {body[:120]}"}
        except Exception as e:
            return {"ok": False, "msg": f"添加失败: {e}"}

    def action_torrents(self, action, hashes, delete_files=False):
        if isinstance(hashes, list):
            h_str = "|".join(str(x).strip() for x in hashes if str(x).strip())
        else:
            h_str = str(hashes or "").strip()
        if not h_str:
            return {"ok": False, "msg": "未选择目标种子"}
        self._ensure_version()
        act = (action or "").strip().lower()
        try:
            if act == "pause":
                ep = "/torrents/stop" if self._is_v5 else "/torrents/pause"
                self._req("POST", ep, form={"hashes": h_str})
                return {"ok": True, "msg": "已暂停所选任务"}
            if act == "resume":
                ep = "/torrents/start" if self._is_v5 else "/torrents/resume"
                self._req("POST", ep, form={"hashes": h_str})
                return {"ok": True, "msg": "已开始/恢复所选任务"}
            if act == "recheck":
                self._req("POST", "/torrents/recheck", form={"hashes": h_str})
                return {"ok": True, "msg": "已触发强制校验"}
            if act == "reannounce":
                self._req("POST", "/torrents/reannounce", form={"hashes": h_str})
                return {"ok": True, "msg": "已重新汇报 Tracker"}
            if act == "delete":
                self._req("POST", "/torrents/delete", form={"hashes": h_str, "deleteFiles": "true" if delete_files else "false"})
                return {"ok": True, "msg": "已删除任务" + ("并清理本地文件" if delete_files else "（保留本地文件）")}
            return {"ok": False, "msg": f"不支持的操作: {act}"}
        except Exception as e:
            return {"ok": False, "msg": f"操作失败: {e}"}

    def set_category(self, hashes, category):
        h_str = "|".join(hashes) if isinstance(hashes, list) else str(hashes or "").strip()
        if not h_str:
            return {"ok": False, "msg": "未选择目标种子"}
        try:
            self._req("POST", "/torrents/setCategory", form={"hashes": h_str, "category": (category or "").strip()})
            return {"ok": True, "msg": f"已修改分类为「{category or '无分类'}」"}
        except Exception as e:
            return {"ok": False, "msg": f"设置分类失败: {e}"}

    def toggle_alt_speed(self):
        try:
            self._req("POST", "/transfer/toggleSpeedLimitsMode")
            _, mode = self._req("GET", "/transfer/speedLimitsMode")
            active = mode.strip() == "1"
            return {"ok": True, "alt_speed": active, "msg": "已开启备用限速模式" if active else "已关闭备用限速模式"}
        except Exception as e:
            return {"ok": False, "msg": f"切换限速失败: {e}"}

    def set_global_limits(self, dl_limit_kb=None, up_limit_kb=None):
        try:
            if dl_limit_kb is not None:
                self._req("POST", "/transfer/setDownloadLimit", form={"limit": str(max(0, int(dl_limit_kb)) * 1024)})
            if up_limit_kb is not None:
                self._req("POST", "/transfer/setUploadLimit", form={"limit": str(max(0, int(up_limit_kb)) * 1024)})
            return {"ok": True, "msg": "全局限速设置已生效"}
        except Exception as e:
            return {"ok": False, "msg": f"设置限速失败: {e}"}
