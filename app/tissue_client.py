#!/usr/bin/env python3
"""HTTP client for local Tissue (chris2s/tissue) FastAPI service."""
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class TissueClient:
    def __init__(self, base_url, tissue_dir="/tissue-config", api_key="", timeout=20):
        self.base_url = base_url.rstrip("/")
        self.tissue_dir = tissue_dir
        self._explicit_key = (api_key or "").strip()
        self._cached_key = ""
        self._key_ts = 0.0
        self.timeout = timeout
        self._lock = threading.Lock()
        self._ranking_cache = {}  # (site_id, video_type, cycle) -> (ts, items)

    def _get_api_key(self):
        if self._explicit_key:
            return self._explicit_key
        now = time.time()
        if self._cached_key and (now - self._key_ts) < 300:
            return self._cached_key
        db_path = os.path.join(self.tissue_dir, "app.db")
        if os.path.exists(db_path):
            conn = None
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
                row = conn.execute("SELECT api_key FROM api_key WHERE enabled=1 ORDER BY id ASC LIMIT 1").fetchone()
                if row and row[0]:
                    self._cached_key = row[0]
                    self._key_ts = now
                    return self._cached_key
            except Exception:
                pass
            finally:
                if conn:
                    conn.close()
        return self._cached_key

    def _req(self, method, path, params=None, body=None, timeout=None):
        url = self.base_url + path
        if params:
            q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None and v != ""})
            if q:
                url += ("&" if "?" in url else "?") + q
        headers = {"Accept": "application/json", "User-Agent": "nas-hub/1.2"}
        key = self._get_api_key()
        if key:
            headers["X-API-Key"] = key
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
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

    def _db_counts(self):
        out = {"subscribes": 0, "subscribes_active": 0, "histories": 0, "sites_enabled": 0}
        db_path = os.path.join(self.tissue_dir, "app.db")
        if not os.path.exists(db_path):
            return out
        conn = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3)
            out["subscribes"] = conn.execute("SELECT COUNT(*) FROM subscribe").fetchone()[0]
            out["subscribes_active"] = conn.execute("SELECT COUNT(*) FROM subscribe WHERE status=1").fetchone()[0]
            out["histories"] = conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
            out["sites_enabled"] = conn.execute("SELECT COUNT(*) FROM site WHERE status=1").fetchone()[0]
        except Exception:
            pass
        finally:
            if conn:
                conn.close()
        return out

    def check_health(self):
        t0 = time.monotonic()
        try:
            st, data = self._req("GET", "/api/common/version", timeout=4)
            ms = round((time.monotonic() - t0) * 1000, 1)
            ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
            ver = (data.get("data") or {}).get("current", "") if isinstance(data, dict) else ""
            counts = self._db_counts()
            return {"ok": ok, "ms": ms, "version": ver, **counts}
        except Exception as e:
            return {"ok": False, "ms": round((time.monotonic() - t0) * 1000, 1), "error": str(e)}

    def get_sites(self):
        st, data = self._req("GET", "/api/site/", timeout=8)
        if st == 200 and isinstance(data, dict) and data.get("success"):
            cleaned = []
            for s in data.get("data") or []:
                caps = s.get("capabilities") or {}
                # Never expose raw site cookies to browser in list
                cleaned.append(
                    {
                        "id": s.get("id"),
                        "name": s.get("name") or s.get("spider_key"),
                        "spider_key": s.get("spider_key"),
                        "priority": s.get("priority"),
                        "status": bool(s.get("status")),
                        "has_cookie": bool((s.get("cookies") or "").strip()),
                        "language": s.get("language") or "",
                        "supports_ranking": bool(caps.get("supports_ranking", s.get("spider_key") in ("javdb", "missav"))),
                        "supports_login": bool(caps.get("supports_login", s.get("spider_key") == "javdb")),
                        "supports_comments": bool(caps.get("supports_comments", s.get("spider_key") == "javdb")),
                        "alternate_host": s.get("alternate_host") or "",
                    }
                )
            return {"ok": True, "data": cleaned}
        return {"ok": False, "msg": (data.get("details") or f"HTTP {st}") if isinstance(data, dict) else str(data), "data": []}

    def get_site_login_page(self, site_id):
        st, data = self._req("GET", f"/api/site/{int(site_id)}/login/page", timeout=20)
        if st == 200 and isinstance(data, dict) and data.get("success"):
            return {"ok": True, "data": data.get("data") or {}}
        msg = (data.get("details") or data.get("detail") or f"HTTP {st}") if isinstance(data, dict) else str(data)
        return {"ok": False, "msg": str(msg)}

    def submit_site_login(self, site_id, payload):
        st, data = self._req("POST", f"/api/site/{int(site_id)}/login/submit", body=payload, timeout=25)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        msg = (data.get("details") or data.get("detail") or ("站点登录成功" if ok else f"登录失败 (HTTP {st})")) if isinstance(data, dict) else str(data)
        if ok:
            with self._lock:
                self._ranking_cache.clear()
        return {"ok": ok, "msg": str(msg)}

    def update_site(self, payload):
        st, data = self._req("PUT", "/api/site/", body=payload, timeout=12)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        msg = (data.get("details") or data.get("detail") or ("站点配置已保存" if ok else f"保存失败 (HTTP {st})")) if isinstance(data, dict) else str(data)
        if ok:
            with self._lock:
                self._ranking_cache.clear()
        return {"ok": ok, "msg": str(msg)}

    def test_sites(self):
        st, data = self._req("POST", "/api/site/testing", timeout=15)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        return {"ok": ok, "msg": "已触发站点连通性检测" if ok else f"触发失败 (HTTP {st})"}

    def fetch_javdb_comments(self, num):
        """Fallback lookup of JavDB comments when video detail was opened from another site."""
        if not num:
            return {"ok": False, "items": []}
        sres = self.search_video(num)
        if not sres.get("ok"):
            return {"ok": False, "items": [], "msg": sres.get("msg", "")}
        cand = None
        num_norm = num.strip().upper()
        for it in sres.get("data") or []:
            src = it.get("source") or {}
            if src.get("spider_key") == "javdb" or src.get("site_id") == 2:
                if (it.get("num") or "").strip().upper() == num_norm:
                    cand = it
                    break
                if cand is None:
                    cand = it
        if not cand or not cand.get("url"):
            return {"ok": True, "items": []}
        site_id = (cand.get("source") or {}).get("site_id") or 2
        dres = self.get_detail(site_id, cand.get("num") or num, cand["url"])
        if not dres.get("ok"):
            return {"ok": False, "items": [], "msg": dres.get("msg", "")}
        items = []
        for grp in (dres.get("data") or {}).get("comments") or []:
            if isinstance(grp, dict) and isinstance(grp.get("items"), list):
                items.extend(grp["items"])
        return {"ok": True, "items": items}

    def get_ranking(self, site_id=2, video_type="censored", cycle="daily", refresh=False):
        key = (int(site_id), str(video_type), str(cycle))
        now = time.time()
        if not refresh:
            with self._lock:
                cached = self._ranking_cache.get(key)
                if cached and (now - cached[0]) < 180:
                    return {"ok": True, "data": cached[1], "cached": True}
        st, data = self._req(
            "GET",
            "/api/home/ranking",
            params={"site_id": site_id, "video_type": video_type, "cycle": cycle},
            timeout=25,
        )
        if st == 200:
            items = data if isinstance(data, list) else (data.get("data") if isinstance(data, dict) else [])
            if isinstance(items, list):
                with self._lock:
                    self._ranking_cache[key] = (now, items)
                return {"ok": True, "data": items, "cached": False}
        msg = data.get("details") or data.get("detail") or f"HTTP {st}" if isinstance(data, dict) else str(data)
        return {"ok": False, "msg": str(msg), "data": []}

    def search_video(self, num):
        st, data = self._req("GET", "/api/home/search", params={"num": num}, timeout=25)
        if st == 200 and isinstance(data, dict) and data.get("success"):
            return {"ok": True, "data": data.get("data") or []}
        if st == 200 and isinstance(data, list):
            return {"ok": True, "data": data}
        msg = data.get("details") or data.get("detail") or f"HTTP {st}" if isinstance(data, dict) else str(data)
        return {"ok": False, "msg": str(msg), "data": []}

    def get_detail(self, site_id, num, url):
        st, data = self._req(
            "GET",
            "/api/home/detail",
            params={"site_id": site_id, "num": num, "url": url},
            timeout=25,
        )
        if st == 200 and isinstance(data, dict):
            detail = data.get("data") if ("success" in data and isinstance(data.get("data"), dict)) else data
            if isinstance(detail, dict) and (detail.get("num") or detail.get("title")):
                return {"ok": True, "data": detail}
        msg = data.get("details") or data.get("detail") or f"HTTP {st}" if isinstance(data, dict) else str(data)
        return {"ok": False, "msg": str(msg)}

    def search_magnets(self, num):
        st, data = self._req("GET", "/api/subscribe/search", params={"num": num}, timeout=30)
        if st == 200 and isinstance(data, dict):
            d = data.get("data") if "data" in data else data
            return {"ok": True, "data": d}
        msg = data.get("details") or data.get("detail") or f"HTTP {st}" if isinstance(data, dict) else str(data)
        return {"ok": False, "msg": str(msg)}

    def list_subscribes(self):
        # Active subscribes from API + full list from DB so user can see both active & completed
        st, data = self._req("GET", "/api/subscribe/", timeout=10)
        active = data.get("data") or [] if (st == 200 and isinstance(data, dict) and data.get("success")) else []
        st2, hist = self._req("GET", "/api/subscribe/history", params={"page": 1, "limit": 50}, timeout=10)
        history = hist.get("data") or [] if (st2 == 200 and isinstance(hist, dict) and hist.get("success")) else []
        return {"ok": True, "active": active, "history": history}

    def add_subscribe(self, payload):
        st, data = self._req("POST", "/api/subscribe/", body=payload, timeout=15)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        return {"ok": ok, "msg": (data.get("details") or ("订阅添加成功" if ok else "添加失败")) if isinstance(data, dict) else str(data)}

    def delete_subscribe(self, subscribe_id):
        st, data = self._req("DELETE", "/api/subscribe/", params={"subscribe_id": subscribe_id}, timeout=10)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        return {"ok": ok, "msg": (data.get("details") or ("已删除订阅" if ok else "删除失败")) if isinstance(data, dict) else str(data)}

    def resubscribe(self, subscribe_id):
        st, data = self._req("POST", "/api/subscribe/resubscribe", params={"subscribe_id": subscribe_id}, timeout=10)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        return {"ok": ok, "msg": (data.get("details") or ("已重新订阅" if ok else "操作失败")) if isinstance(data, dict) else str(data)}

    def list_schedules(self):
        st, data = self._req("GET", "/api/schedule/", timeout=8)
        if st == 200 and isinstance(data, dict) and data.get("success"):
            return {"ok": True, "data": data.get("data") or []}
        return {"ok": False, "msg": f"HTTP {st}", "data": []}

    def fire_schedule(self, key):
        st, data = self._req("GET", "/api/schedule/fire", params={"key": key}, timeout=15)
        ok = st == 200 and isinstance(data, dict) and bool(data.get("success"))
        return {"ok": ok, "msg": (data.get("details") or ("定时任务已触发" if ok else "触发失败")) if isinstance(data, dict) else str(data)}

    def list_history(self, page=1, limit=20, keyword=""):
        st, data = self._req("GET", "/api/history/", params={"page": page, "limit": limit, "keyword": keyword or None}, timeout=10)
        if st == 200 and isinstance(data, dict) and data.get("success"):
            return {"ok": True, "data": data.get("data") or [], "total": data.get("total") or 0}
        return {"ok": False, "msg": f"HTTP {st}", "data": [], "total": 0}

    def fetch_image(self, image_url, image_type="cover"):
        q = urllib.parse.urlencode({"url": image_url, "image_type": image_type})
        url = f"{self.base_url}/api/common/image?{q}"
        req = urllib.request.Request(url, headers={"User-Agent": "nas-hub/1.2"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers.get("Content-Type") or "image/jpeg", resp.read()
