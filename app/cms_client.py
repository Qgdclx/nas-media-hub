#!/usr/bin/env python3
"""Lightweight HTTP client for local cloud-media-sync (CMS) API."""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class CMSClient:
    def __init__(self, base_url, username, password, timeout=20):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self._lock = threading.Lock()
        self._token = None
        self._token_ts = 0.0

    def _raw_request(self, method, path, body=None, token=None, timeout=None):
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json", "User-Agent": "nas-hub/1.0"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            status = e.code
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw[:300]}
        return status, parsed

    def login(self, force=False):
        with self._lock:
            now = time.time()
            if not force and self._token and (now - self._token_ts) < 3600 * 6:
                return self._token
            status, res = self._raw_request(
                "POST",
                "/api/auth/login",
                body={"username": self.username, "password": self.password},
                timeout=10,
            )
            token = (res.get("data") or {}).get("token") if isinstance(res, dict) else None
            if status == 200 and token:
                self._token = token
                self._token_ts = now
                return token
            raise RuntimeError(f"CMS 登录失败 (HTTP {status}): {res.get('msg') or res}")

    def request(self, method, path, body=None, params=None, timeout=None):
        if params:
            q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None and v != ""})
            if q:
                path = f"{path}?{q}"
        token = self.login(force=False)
        status, res = self._raw_request(method, path, body=body, token=token, timeout=timeout)
        if status == 401 or (isinstance(res, dict) and res.get("code") == 401):
            token = self.login(force=True)
            status, res = self._raw_request(method, path, body=body, token=token, timeout=timeout)
        return status, res

    def check_health(self):
        t0 = time.monotonic()
        try:
            status, res = self.request("GET", "/api/config/share_down", timeout=5)
            ms = round((time.monotonic() - t0) * 1000, 1)
            ok = status == 200 and isinstance(res, dict) and res.get("code") == 200
            return {"ok": ok, "ms": ms, "status": status, "msg": res.get("msg", "") if isinstance(res, dict) else ""}
        except Exception as e:
            return {"ok": False, "ms": round((time.monotonic() - t0) * 1000, 1), "error": str(e)}

    def add_share_down(self, url):
        status, res = self.request("POST", "/api/cloud/add_share_down", body={"url": url}, timeout=30)
        ok = status == 200 and isinstance(res, dict) and res.get("code") == 200
        return {
            "ok": ok,
            "http_status": status,
            "code": res.get("code") if isinstance(res, dict) else status,
            "msg": (res.get("msg") or res.get("message") or ("任务添加成功" if ok else "添加失败"))
            if isinstance(res, dict)
            else str(res),
            "data": res.get("data") if isinstance(res, dict) else None,
        }

    def list_share_down(self, page=1, page_size=30, task_type=None, status_filter=None):
        params = {"page": page, "page_size": page_size}
        if task_type:
            params["type"] = task_type
        if status_filter not in (None, ""):
            params["status"] = status_filter
        status, res = self.request("GET", "/api/share_down/list", params=params, timeout=15)
        if status == 200 and isinstance(res, dict) and res.get("code") == 200:
            return {
                "ok": True,
                "data": res.get("data") or [],
                "total": res.get("total") or 0,
                "page": res.get("page") or page,
                "page_size": res.get("page_size") or page_size,
            }
        return {"ok": False, "msg": res.get("msg", f"HTTP {status}") if isinstance(res, dict) else str(res), "data": [], "total": 0}

    def delete_share_down(self, ids):
        status, res = self.request("POST", "/api/share_down/delete", body={"ids": ids}, timeout=15)
        ok = status == 200 and isinstance(res, dict) and res.get("code") == 200
        return {"ok": ok, "msg": res.get("msg", "删除成功" if ok else "删除失败") if isinstance(res, dict) else str(res)}

    def get_share_down_config(self):
        status, res = self.request("GET", "/api/config/share_down", timeout=10)
        if status == 200 and isinstance(res, dict) and res.get("code") == 200:
            return {"ok": True, "data": res.get("data") or {}}
        return {"ok": False, "msg": res.get("msg", f"HTTP {status}") if isinstance(res, dict) else str(res)}

    def update_share_down_config(self, cfg):
        status, res = self.request("POST", "/api/config/share_down", body=cfg, timeout=10)
        ok = status == 200 and isinstance(res, dict) and res.get("code") == 200
        return {"ok": ok, "msg": res.get("msg", "保存成功" if ok else "保存失败") if isinstance(res, dict) else str(res)}

    def trigger_sync_lift(self):
        status, res = self.request("GET", "/api/sync/lift", timeout=15)
        ok = status == 200 and isinstance(res, dict) and res.get("code") == 200
        return {"ok": ok, "msg": res.get("msg", "增量同步已触发" if ok else "触发失败") if isinstance(res, dict) else str(res)}
