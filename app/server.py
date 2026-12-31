#!/usr/bin/env python3
"""NAS Media Hub — 聚合管理服务（模块1: CMS 智能查重转存 / 模块2: strm-proxy 可视化监控）."""
import hashlib
import hmac
import http.client
import http.cookies
import http.server
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from cms_client import CMSClient
from dedup import MediaLibraryIndex
from mdc_client import MDCClient
from mp_client import MPClient
from pipeline import PipelineOrchestrator
from qb_client import QBClient
from sysmon import SystemMonitor
from tissue_client import TissueClient
from vpn_client import VPS_AGENT_SCRIPT, VPNMonitor

APP_VERSION = "1.8.3"
PORT = int(os.environ.get("PORT", "29529"))
CMS_BASE = os.environ.get("CMS_BASE", "http://127.0.0.1:29527").rstrip("/")
CMS_USER = os.environ.get("CMS_USER", "admin")
CMS_PASS = os.environ.get("CMS_PASS", "admin")
PROXY_BASE = os.environ.get("PROXY_BASE", "http://127.0.0.1:29528").rstrip("/")
CLASH_BASE = os.environ.get("CLASH_BASE", "http://127.0.0.1:9999").rstrip("/")
CLASH_SECRET = os.environ.get("CLASH_SECRET", "")
QB_BASE = os.environ.get("QB_BASE", "http://127.0.0.1:18080").rstrip("/")
QB_USER = os.environ.get("QB_USER", "")
QB_PASS = os.environ.get("QB_PASS", "")
MP_BASE = os.environ.get("MP_BASE", "http://127.0.0.1:23001").rstrip("/")
MP_DIR = os.environ.get("MP_DIR", "/mp-dir")
TISSUE_BASE = os.environ.get("TISSUE_BASE", "http://127.0.0.1:9193").rstrip("/")
TISSUE_DIR = os.environ.get("TISSUE_DIR", "/tissue-config")
TISSUE_API_KEY = os.environ.get("TISSUE_API_KEY", "")
MDC_BASE = os.environ.get("MDC_BASE", "http://127.0.0.1:29208").rstrip("/")
MDC_DIR = os.environ.get("MDC_DIR", "/mdc-config")
MDC_USER = os.environ.get("MDC_USER", "")
MDC_PASS = os.environ.get("MDC_PASS", "")
CMS_DB = os.environ.get("CMS_DB", "/cms-config/cms-online.db")
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/media")
MEDIA_HOST_DIR = os.environ.get("MEDIA_HOST_DIR", "/data/media")
CD2_DIR = os.environ.get("CD2_DIR", "/cd2")
CD2_SUB = os.environ.get("CD2_SUB", "115open")
TRIM_DB = os.environ.get("TRIM_DB", "/trimdb/trimmedia.db")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
HUB_PASSWORD = os.environ.get("HUB_PASSWORD", "changeme")
NAS_DOMAIN = os.environ.get("NAS_DOMAIN", "nas.example.com").strip()
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

SESSION_TTL = 86400 * 30
SESSION_COOKIE = "nas_hub_session"

os.makedirs(DATA_DIR, exist_ok=True)


def _load_or_create_secret():
    path = os.path.join(DATA_DIR, ".session_secret")
    try:
        if os.path.exists(path):
            s = open(path, "r", encoding="utf-8").read().strip()
            if len(s) >= 32:
                return s.encode("utf-8")
    except Exception:
        pass
    s = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
    except Exception:
        pass
    return s.encode("utf-8")


SESSION_SECRET = _load_or_create_secret()
cms = CMSClient(CMS_BASE, CMS_USER, CMS_PASS)
library_index = MediaLibraryIndex(CMS_DB, MEDIA_DIR)
sys_monitor = SystemMonitor(disk_path=MEDIA_DIR, interval=2.0, history_len=30)
tissue = TissueClient(TISSUE_BASE, tissue_dir=TISSUE_DIR, api_key=TISSUE_API_KEY)
mdc = MDCClient(MDC_BASE, mdc_dir=MDC_DIR, username=MDC_USER, password=MDC_PASS)
pipeline = PipelineOrchestrator(
    cms_client=cms,
    mdc_client=mdc,
    library_index=library_index,
    media_dir=MEDIA_DIR,
    media_host_dir=MEDIA_HOST_DIR,
    cd2_dir=CD2_DIR,
    cd2_sub=CD2_SUB,
    cms_db=CMS_DB,
    trim_db=TRIM_DB,
    mdc_dir=MDC_DIR,
    data_dir=DATA_DIR,
)
vpn_monitor = VPNMonitor(clash_base=CLASH_BASE, clash_secret=CLASH_SECRET, data_dir=DATA_DIR)
qb = QBClient(base_url=QB_BASE, username=QB_USER, password=QB_PASS)
mp = MPClient(base_url=MP_BASE, mp_dir=MP_DIR, trim_db=TRIM_DB)


def is_private_client(client_ip, headers):
    if headers.get("X-Forwarded-For") or headers.get("X-Real-IP"):
        return False
    try:
        addr = ipaddress.ip_address(client_ip.split("%")[0])
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return addr.is_loopback or addr.is_private
    except Exception:
        return False


def log(*args):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "[nas-hub]", *args, flush=True)


def make_session_token():
    exp = int(time.time()) + SESSION_TTL
    payload = f"hub:{exp}"
    sig = hmac.new(SESSION_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_session_token(token):
    if not HUB_PASSWORD:
        return True
    if not token:
        return False
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != "hub":
        return False
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    if exp < time.time():
        return False
    expected = hmac.new(SESSION_SECRET, f"{parts[0]}:{parts[1]}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts[2])


def fetch_proxy_json(path, method="GET", timeout=6):
    url = PROXY_BASE + path
    req = urllib.request.Request(url, method=method, headers={"Accept": "application/json", "User-Agent": "nas-hub/1.0"})
    if method == "POST":
        req.data = b"{}"
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
        return resp.status, json.loads(raw)


def run_proxy_diagnose(pickcode=""):
    """Safe end-to-end diagnostic of strm-proxy (health + local HEAD + simulated external 302)."""
    report = {"steps": [], "ok": True, "pickcode": pickcode}
    pu = urllib.parse.urlsplit(PROXY_BASE)
    host = pu.hostname or "127.0.0.1"
    port = pu.port or 29528

    # 1. Proxy /health
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(f"{PROXY_BASE}/health", timeout=4) as r:
            body = r.read(64).decode("utf-8", "replace").strip()
            ms = round((time.monotonic() - t0) * 1000, 1)
            ok = r.status == 200 and body == "ok"
            report["steps"].append({"name": "strm-proxy 健康检查 (/health)", "ok": ok, "ms": ms, "detail": f"HTTP {r.status} ({body})"})
            if not ok:
                report["ok"] = False
    except Exception as e:
        report["ok"] = False
        report["steps"].append({"name": "strm-proxy 健康检查 (/health)", "ok": False, "ms": 0, "detail": str(e)})
        return report

    # 2. CMS reachability
    cms_h = cms.check_health()
    report["steps"].append(
        {
            "name": "CMS 上游服务连通性",
            "ok": cms_h["ok"],
            "ms": cms_h["ms"],
            "detail": "API 鉴权正常" if cms_h["ok"] else (cms_h.get("error") or cms_h.get("msg") or "不可达"),
        }
    )
    if not cms_h["ok"]:
        report["ok"] = False

    # Pick a sample pickcode if none provided
    if not pickcode:
        library_index.ensure_fresh()
        for v in library_index.all_videos:
            if v.get("pick_code"):
                pickcode = v["pick_code"]
                break
        report["pickcode"] = pickcode

    if pickcode:
        info = library_index.lookup_pickcode(pickcode)
        report["file_name"] = info["name"] if info else pickcode
        test_path = f"/d/{pickcode}"

        # 3. Simulated external 302 test (via X-Forwarded-For, zero NAS upload)
        t0 = time.monotonic()
        try:
            conn = http.client.HTTPConnection(host, port, timeout=10)
            try:
                conn.request(
                    "HEAD",
                    test_path,
                    headers={
                        "User-Agent": "Mozilla/5.0 nas-hub-diagnose",
                        "X-Forwarded-For": "203.0.113.10",
                        "Connection": "close",
                    },
                )
                r = conn.getresponse()
                loc = r.getheader("Location") or ""
                r.read(256)
                ms = round((time.monotonic() - t0) * 1000, 1)
                is_302 = r.status in (301, 302, 307, 308) and loc.startswith("http")
                loc_host = urllib.parse.urlsplit(loc).hostname if loc else ""
                report["steps"].append(
                    {
                        "name": "外网分流验证 (纯 302 直连 115)",
                        "ok": is_302,
                        "ms": ms,
                        "detail": f"HTTP {r.status} → {loc_host} (零 NAS 上传)" if is_302 else f"HTTP {r.status} (未返回 302)",
                    }
                )
                if not is_302:
                    report["ok"] = False
            finally:
                conn.close()
        except Exception as e:
            report["ok"] = False
            report["steps"].append({"name": "外网分流验证 (纯 302 直连 115)", "ok": False, "ms": 0, "detail": str(e)})

        # 4. NAS local proxy HEAD test (verifies local metadata + 0 403)
        t0 = time.monotonic()
        try:
            conn = http.client.HTTPConnection(host, port, timeout=15)
            try:
                conn.request("HEAD", test_path, headers={"User-Agent": "nas-hub-local-check/1.0", "Connection": "close"})
                r = conn.getresponse()
                cl = r.getheader("Content-Length") or "0"
                r.read(256)
                ms = round((time.monotonic() - t0) * 1000, 1)
                ok = r.status == 200 and cl.isdigit() and int(cl) > 0
                mb = round(int(cl) / (1024 * 1024), 1) if cl.isdigit() else 0
                report["steps"].append(
                    {
                        "name": "NAS 本机代理验证 (HEAD 防 403)",
                        "ok": ok,
                        "ms": ms,
                        "detail": f"HTTP {r.status} · 文件大小 {mb} MB" if ok else f"HTTP {r.status}",
                    }
                )
                if not ok:
                    report["ok"] = False
            finally:
                conn.close()
        except Exception as e:
            report["ok"] = False
            report["steps"].append({"name": "NAS 本机代理验证 (HEAD 防 403)", "ok": False, "ms": 0, "detail": str(e)})

    return report


class HubHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"nas-hub/{APP_VERSION}"

    def log_message(self, fmt, *args):
        pass

    def _is_authed(self):
        if not HUB_PASSWORD:
            return True
        cookie_hdr = self.headers.get("Cookie")
        if cookie_hdr:
            c = http.cookies.SimpleCookie()
            try:
                c.load(cookie_hdr)
                if SESSION_COOKIE in c and verify_session_token(c[SESSION_COOKIE].value):
                    return True
            except Exception:
                pass
        auth_hdr = self.headers.get("X-Hub-Password")
        if auth_hdr and hmac.compare_digest(auth_hdr, HUB_PASSWORD):
            return True
        return False

    def _read_json_body(self):
        cl = int(self.headers.get("Content-Length") or "0")
        if cl <= 0:
            return {}
        if cl > 8 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(cl).decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_static(self, rel_path):
        if rel_path in ("", "/"):
            rel_path = "index.html"
        rel_path = rel_path.lstrip("/")
        if ".." in rel_path or rel_path.startswith("/"):
            return self._send_json(403, {"ok": False, "msg": "forbidden"})
        full = os.path.join(STATIC_DIR, rel_path)
        if not os.path.isfile(full):
            return self._send_json(404, {"ok": False, "msg": "not found"})
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        data = open(full, "rb").read()
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate" if rel_path.endswith(".html") else "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            pass

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            return self._send_json(200, {"ok": True, "version": APP_VERSION})

        if path == "/api/auth/status":
            return self._send_json(
                200,
                {
                    "ok": True,
                    "auth_enabled": bool(HUB_PASSWORD),
                    "authenticated": self._is_authed(),
                    "version": APP_VERSION,
                },
            )

        if path == "/api/pipeline/mdc-finished":
            if not self._is_authed() and not is_private_client(self.client_address[0], self.headers):
                return self._send_json(403, {"ok": False, "msg": "forbidden"})
            return self._send_json(200, pipeline.notify_mdc_finished({}))

        # Token-protected VPS probe download & installer endpoints
        if path == "/api/vpn/probe/agent.py":
            tok = (qs.get("token") or [""])[0]
            if not self._is_authed() and not vpn_monitor.verify_probe_token(tok):
                return self._send_json(401, {"ok": False, "msg": "invalid token"})
            raw = VPS_AGENT_SCRIPT.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/x-python; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/vpn/probe/install.sh":
            tok = (qs.get("token") or [""])[0]
            if not self._is_authed() and not vpn_monitor.verify_probe_token(tok):
                return self._send_json(401, {"ok": False, "msg": "invalid token"})
            host_hdr = self.headers.get("Host") or f"{NAS_DOMAIN}:{PORT}"
            hub_base = (qs.get("hub") or [f"http://{host_hdr}"])[0]
            agent_id = (qs.get("id") or ["la-vps"])[0]
            label = (qs.get("label") or [agent_id])[0]
            raw = vpn_monitor.build_install_script(hub_base, agent_id=agent_id, label=label).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/x-shellscript; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            return

        if path.startswith("/api/"):
            if not self._is_authed():
                return self._send_json(401, {"ok": False, "msg": "请先登录"})
            return self._handle_api_get(path, qs)

        return self._serve_static(path)

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path == "/api/auth/login":
            try:
                body = self._read_json_body()
            except Exception as e:
                return self._send_json(400, {"ok": False, "msg": str(e)})
            pw = str(body.get("password") or "")
            if not HUB_PASSWORD or hmac.compare_digest(pw, HUB_PASSWORD):
                tok = make_session_token()
                cookie = f"{SESSION_COOKIE}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
                return self._send_json(200, {"ok": True, "msg": "登录成功"}, extra_headers=[("Set-Cookie", cookie)])
            return self._send_json(401, {"ok": False, "msg": "访问密码错误"})

        if path == "/api/auth/logout":
            cookie = f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            return self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", cookie)])

        if path == "/api/pipeline/mdc-finished":
            if not self._is_authed() and not is_private_client(self.client_address[0], self.headers):
                return self._send_json(403, {"ok": False, "msg": "forbidden"})
            try:
                body = self._read_json_body()
            except Exception:
                body = {}
            return self._send_json(200, pipeline.notify_mdc_finished(body))

        # Token-protected VPS probe heartbeat push
        if path == "/api/vpn/probe/push":
            auth = self.headers.get("Authorization") or ""
            tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (self.headers.get("X-Probe-Token") or "")
            if not vpn_monitor.verify_probe_token(tok):
                return self._send_json(401, {"ok": False, "msg": "invalid probe token"})
            try:
                body = self._read_json_body()
            except Exception as e:
                return self._send_json(400, {"ok": False, "msg": str(e)})
            return self._send_json(200, vpn_monitor.ingest_probe(body))

        if not path.startswith("/api/"):
            return self._send_json(404, {"ok": False, "msg": "not found"})

        if not self._is_authed():
            return self._send_json(401, {"ok": False, "msg": "请先登录"})

        try:
            body = self._read_json_body()
        except Exception as e:
            return self._send_json(400, {"ok": False, "msg": f"JSON 解析错误: {e}"})

        return self._handle_api_post(path, body)

    def _handle_api_get(self, path, qs):
        try:
            if path == "/api/system/metrics":
                return self._send_json(200, {"ok": True, "system": sys_monitor.snapshot()})

            if path == "/api/overview":
                library_index.ensure_fresh()
                cms_h = cms.check_health()
                proxy_summary = {"ok": False, "version": ""}
                try:
                    _, pst = fetch_proxy_json("/stats", timeout=3)
                    proxy_summary = {
                        "ok": True,
                        "version": pst.get("version", "2.1"),
                        "uptime_sec": pst.get("uptime_sec", 0),
                        "local_total": (pst.get("local_get") or 0) + (pst.get("local_head") or 0),
                        "remote_302": pst.get("remote_302") or 0,
                        "err_403": (pst.get("upstream_403_pmt") or 0) + (pst.get("upstream_403_other") or 0),
                        "cached_blocks": pst.get("cached_blocks") or 0,
                        "max_cache_blocks": (pst.get("config") or {}).get("max_cache_blocks", 48),
                        "cached_bytes": pst.get("cached_bytes") or 0,
                    }
                except Exception:
                    pass
                tissue_h = tissue.check_health()
                mdc_h = mdc.check_health()
                pipe_st = pipeline.get_status()
                patrol = pipe_st.get("patrol") or {}
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": APP_VERSION,
                        "index": library_index.stats,
                        "system": sys_monitor.snapshot(),
                        "pipeline": {
                            "enabled": pipe_st["config"].get("enabled", True),
                            "phase": pipe_st["phase"],
                            "phase_detail": pipe_st["phase_detail"],
                            "missing_meta_count": patrol.get("missing_meta_count", 0),
                            "video_downgrades_count": patrol.get("video_downgrades_count", 0),
                            "checked_at": patrol.get("checked_at", ""),
                        },
                        "services": {
                            "cms": cms_h,
                            "proxy": proxy_summary,
                            "tissue": tissue_h,
                            "mdc": mdc_h,
                            "vpn": vpn_monitor.get_brief(),
                            "qb": qb.get_brief(),
                            "mp": mp.get_brief(),
                        },
                    },
                )

            if path == "/api/transfer/config":
                return self._send_json(200, cms.get_share_down_config())

            if path == "/api/transfer/history":
                page = int((qs.get("page") or ["1"])[0])
                page_size = min(100, max(5, int((qs.get("page_size") or ["20"])[0])))
                task_type = (qs.get("type") or [""])[0]
                status_f = (qs.get("status") or [""])[0]
                keyword = (qs.get("q") or [""])[0].strip().lower()
                if keyword:
                    # Fetch a larger window for keyword filtering
                    res = cms.list_share_down(page=1, page_size=200, task_type=task_type or None, status_filter=status_f or None)
                    if res["ok"]:
                        filtered = []
                        for row in res["data"]:
                            hay = f"{row.get('share_name') or ''} {row.get('share_id') or ''} {row.get('remark') or ''}".lower()
                            if keyword in hay or keyword in urllib.parse.unquote(hay):
                                filtered.append(row)
                        total = len(filtered)
                        start = (page - 1) * page_size
                        res["data"] = filtered[start : start + page_size]
                        res["total"] = total
                        res["page"] = page
                        res["page_size"] = page_size
                else:
                    res = cms.list_share_down(page=page, page_size=page_size, task_type=task_type or None, status_filter=status_f or None)
                return self._send_json(200, res)

            if path == "/api/library/search":
                q = (qs.get("q") or [""])[0]
                limit = min(100, max(5, int((qs.get("limit") or ["50"])[0])))
                return self._send_json(200, {"ok": True, **library_index.search(q, limit=limit)})

            if path == "/api/proxy/stats":
                library_index.ensure_fresh()
                try:
                    _, st = fetch_proxy_json("/stats", timeout=5)
                except Exception as e:
                    return self._send_json(200, {"ok": False, "online": False, "msg": f"无法连接 strm-proxy: {e}"})

                # Enrich cached_files & recent_events with real media names from CMS DB
                for cf in st.get("cached_files") or []:
                    info = library_index.lookup_pickcode(cf.get("pickcode"))
                    if info:
                        cf["file_name"] = info["name"]
                        cf["file_path"] = info["path"]
                for ev in st.get("recent_events") or []:
                    info = library_index.lookup_pickcode(ev.get("pickcode"))
                    if info:
                        ev["file_name"] = info["name"]
                        ev["file_path"] = info["path"]

                return self._send_json(200, {"ok": True, "online": True, "stats": st})

            # ================= TISSUE GET ROUTES =================
            if path == "/api/tissue/sites":
                return self._send_json(200, tissue.get_sites())

            if path == "/api/tissue/site/login-page":
                site_id = int((qs.get("site_id") or ["2"])[0])
                return self._send_json(200, tissue.get_site_login_page(site_id))

            if path == "/api/tissue/javdb-comments":
                num = (qs.get("num") or [""])[0].strip()
                return self._send_json(200, tissue.fetch_javdb_comments(num))

            if path == "/api/tissue/ranking":
                site_id = int((qs.get("site_id") or ["2"])[0])
                video_type = (qs.get("video_type") or ["censored"])[0]
                cycle = (qs.get("cycle") or ["daily"])[0]
                refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true")
                res = tissue.get_ranking(site_id=site_id, video_type=video_type, cycle=cycle, refresh=refresh)
                if res.get("ok"):
                    for it in res["data"]:
                        if isinstance(it, dict):
                            it["hub_status"] = library_index.check_code_status(it.get("num") or it.get("title") or "")
                return self._send_json(200, res)

            if path == "/api/tissue/search":
                num = (qs.get("num") or [""])[0].strip()
                if not num:
                    return self._send_json(400, {"ok": False, "msg": "请输入搜索番号或关键词"})
                res = tissue.search_video(num)
                if res.get("ok"):
                    for it in res["data"]:
                        if isinstance(it, dict):
                            it["hub_status"] = library_index.check_code_status(it.get("num") or it.get("title") or "")
                return self._send_json(200, res)

            if path == "/api/tissue/detail":
                site_id = int((qs.get("site_id") or ["2"])[0])
                num = (qs.get("num") or [""])[0].strip()
                url = (qs.get("url") or [""])[0].strip()
                res = tissue.get_detail(site_id=site_id, num=num, url=url)
                if res.get("ok") and isinstance(res.get("data"), dict):
                    det = res["data"]
                    det["hub_status"] = library_index.check_code_status(det.get("num") or num)
                    # Check whether JavDB has cookie configured
                    sinfo = tissue.get_sites()
                    javdb_site = next((x for x in (sinfo.get("data") or []) if x.get("spider_key") == "javdb"), None)
                    det["javdb_logged_in"] = bool(javdb_site and javdb_site.get("has_cookie"))
                    det["javdb_site_id"] = javdb_site["id"] if javdb_site else 2
                    for dl in det.get("downloads") or []:
                        if not isinstance(dl, dict):
                            continue
                        mag = (dl.get("magnet") or "").strip()
                        dl["valid_link"] = mag.lower().startswith(("magnet:", "ed2k://"))
                        if dl["valid_link"]:
                            parsed = library_index.parse_input(mag, global_hint=det.get("num") or num)
                            if parsed:
                                h = (parsed[0].get("hash") or "").upper()
                                dl["in_history_hash"] = bool(
                                    h and (h in library_index.share_by_btih or h in library_index.share_by_ed2k_hash)
                                )
                return self._send_json(200, res)

            if path == "/api/tissue/magnets":
                num = (qs.get("num") or [""])[0].strip()
                if not num:
                    return self._send_json(400, {"ok": False, "msg": "缺少番号"})
                res = tissue.search_magnets(num)
                if res.get("ok") and isinstance(res.get("data"), dict):
                    for dl in res["data"].get("downloads") or []:
                        if isinstance(dl, dict):
                            mag = (dl.get("magnet") or "").strip()
                            dl["valid_link"] = mag.lower().startswith(("magnet:", "ed2k://"))
                return self._send_json(200, res)

            if path == "/api/tissue/subscribes":
                res = tissue.list_subscribes()
                if res.get("ok"):
                    for bucket in ("active", "history"):
                        for it in res.get(bucket) or []:
                            if isinstance(it, dict):
                                it["hub_status"] = library_index.check_code_status(it.get("num") or "")
                return self._send_json(200, res)

            if path == "/api/tissue/schedules":
                return self._send_json(200, tissue.list_schedules())

            if path == "/api/tissue/history":
                page = int((qs.get("page") or ["1"])[0])
                limit = min(100, max(5, int((qs.get("limit") or ["20"])[0])))
                q = (qs.get("q") or [""])[0].strip()
                return self._send_json(200, tissue.list_history(page=page, limit=limit, keyword=q))

            if path == "/api/tissue/image":
                img_url = (qs.get("url") or [""])[0].strip()
                img_type = (qs.get("type") or ["cover"])[0].strip()
                if not img_url or not img_url.startswith(("http://", "https://")):
                    return self._send_json(400, {"ok": False, "msg": "invalid image url"})
                try:
                    st, ctype, raw_bytes = tissue.fetch_image(img_url, image_type=img_type)
                    self.send_response(st)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                except Exception:
                    return self._send_json(502, {"ok": False, "msg": "image proxy failed"})

            # ================= MDC GET ROUTES =================
            if path == "/api/mdc/status":
                return self._send_json(200, {"ok": True, **mdc.check_health()})

            if path == "/api/mdc/tasks":
                page = int((qs.get("page") or ["1"])[0])
                page_size = min(100, max(5, int((qs.get("page_size") or ["20"])[0])))
                status_f = (qs.get("status") or [""])[0]
                q = (qs.get("q") or [""])[0].strip()
                return self._send_json(200, mdc.list_tasks(page=page, page_size=page_size, status=status_f if status_f != "" else None, q=q))

            if path == "/api/mdc/tasks/logs":
                tid = (qs.get("id") or [""])[0]
                if not tid.isdigit():
                    return self._send_json(400, {"ok": False, "msg": "缺少任务 ID"})
                return self._send_json(200, mdc.get_task_logs(int(tid)))

            if path == "/api/mdc/manual-jobs":
                return self._send_json(200, mdc.list_manual_jobs(limit=25))

            # ================= PIPELINE GET ROUTES =================
            if path == "/api/pipeline/status":
                return self._send_json(200, pipeline.get_status())

            # ================= VPN & VPS PROBE GET ROUTES =================
            if path == "/api/vpn/status":
                return self._send_json(200, vpn_monitor.get_status())

            if path == "/api/vpn/speedtest/status":
                return self._send_json(200, vpn_monitor.get_speedtest_status())

            # ================= QBITTORRENT GET ROUTES =================
            if path == "/api/qb/status":
                return self._send_json(200, qb.get_status())

            if path == "/api/qb/files":
                h = (qs.get("hash") or [""])[0].strip()
                return self._send_json(200, qb.get_torrent_files(h))

            # ================= MOVIEPILOT GET ROUTES =================
            if path == "/api/mp/recommend":
                feed = (qs.get("feed") or ["douban_movie_hot"])[0].strip()
                page = int((qs.get("page") or ["1"])[0])
                refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true")
                return self._send_json(200, mp.get_recommend(feed=feed, page=page, refresh=refresh))

            if path == "/api/mp/sites":
                refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true")
                return self._send_json(200, mp.list_sites(refresh=refresh))

            if path == "/api/mp/search":
                q = (qs.get("q") or [""])[0].strip()
                source = (qs.get("source") or ["all"])[0].strip()
                page = int((qs.get("page") or ["1"])[0])
                return self._send_json(200, mp.search_media(title=q, source=source, page=page))

            if path == "/api/mp/torrents/last":
                return self._send_json(200, mp.get_last_search())

            if path == "/api/mp/torrents/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                stream = mp.stream_torrents(
                    keyword=(qs.get("q") or [""])[0].strip(),
                    mediaid=(qs.get("mediaid") or [""])[0].strip(),
                    mtype=(qs.get("mtype") or [""])[0].strip(),
                    title=(qs.get("title") or [""])[0].strip(),
                    year=(qs.get("year") or [""])[0].strip(),
                    season=(qs.get("season") or [""])[0].strip(),
                    area=(qs.get("area") or ["title"])[0].strip(),
                    sites=(qs.get("sites") or [""])[0].strip(),
                    auto_fallback=(qs.get("fallback") or ["1"])[0] not in ("0", "false"),
                )
                try:
                    for ev in stream:
                        chunk = f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    try:
                        stream.close()
                    except Exception:
                        pass
                return

            if path == "/api/mp/torrents":
                return self._send_json(
                    200,
                    mp.search_torrents(
                        keyword=(qs.get("q") or [""])[0].strip(),
                        mediaid=(qs.get("mediaid") or [""])[0].strip(),
                        mtype=(qs.get("mtype") or [""])[0].strip(),
                        title=(qs.get("title") or [""])[0].strip(),
                        year=(qs.get("year") or [""])[0].strip(),
                        season=(qs.get("season") or [""])[0].strip(),
                        area=(qs.get("area") or ["title"])[0].strip(),
                        sites=(qs.get("sites") or [""])[0].strip(),
                        auto_fallback=(qs.get("fallback") or ["1"])[0] not in ("0", "false"),
                    ),
                )

            if path == "/api/mp/subscribes":
                return self._send_json(200, mp.list_subscribes())

            if path == "/api/mp/image":
                img_url = (qs.get("url") or [""])[0].strip()
                if not img_url.startswith(("http://", "https://")):
                    return self._send_json(400, {"ok": False, "msg": "invalid image url"})
                try:
                    st, ctype, raw_bytes = mp.fetch_image(img_url)
                    self.send_response(st)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Cache-Control", "public, max-age=7200")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                except Exception:
                    return self._send_json(502, {"ok": False, "msg": "mp image proxy failed"})

            return self._send_json(404, {"ok": False, "msg": f"未知接口: {path}"})
        except Exception as e:
            log(f"GET {path} error:", e)
            return self._send_json(500, {"ok": False, "msg": str(e)})

    def _handle_api_post(self, path, body):
        try:
            if path == "/api/library/refresh":
                st = library_index.refresh()
                return self._send_json(200, {"ok": True, "stats": st})

            if path == "/api/transfer/check":
                raw_text = body.get("text") or ""
                global_hint = body.get("hint") or ""
                preview_115 = body.get("preview_115", True)
                items = library_index.parse_input(raw_text, global_hint=global_hint)
                checked = library_index.check_items(items, preview_115=bool(preview_115))
                summary = {
                    "total": len(checked),
                    "clean": sum(1 for x in checked if x["verdict"] == "clean"),
                    "clean_hash_only": sum(1 for x in checked if x["verdict"] == "clean_hash_only"),
                    "duplicate": sum(1 for x in checked if x["is_duplicate"]),
                }
                return self._send_json(200, {"ok": True, "items": checked, "summary": summary, "index": library_index.stats})

            if path == "/api/transfer/submit":
                req_items = body.get("items") or []
                if not isinstance(req_items, list) or not req_items:
                    return self._send_json(400, {"ok": False, "msg": "没有可提交的链接"})

                # Re-verify duplicates server-side before hitting CMS!
                results = []
                submitted_ok = 0
                skipped_dup = 0
                failed = 0

                for entry in req_items:
                    url = (entry.get("url") or "").strip()
                    hint = (entry.get("hint") or "").strip()
                    force = bool(entry.get("force", False))
                    if not url:
                        continue
                    parsed = library_index.parse_input(url, global_hint=hint)
                    if not parsed:
                        failed += 1
                        results.append({"url": url, "status": "error", "msg": "无法识别的链接格式"})
                        continue
                    checked = library_index.check_items(parsed[:1], preview_115=False)[0]
                    if checked["is_duplicate"] and not force:
                        skipped_dup += 1
                        results.append(
                            {
                                "url": url,
                                "status": "skipped_duplicate",
                                "msg": "检测到库中/历史重复，已自动跳过",
                                "codes": checked["codes"],
                            }
                        )
                        continue

                    try:
                        cms_res = cms.add_share_down(checked["url"])
                        if cms_res["ok"]:
                            submitted_ok += 1
                            results.append(
                                {
                                    "url": checked["url"],
                                    "status": "ok",
                                    "msg": cms_res["msg"],
                                    "forced": force and checked["is_duplicate"],
                                    "codes": checked["codes"],
                                }
                            )
                        else:
                            failed += 1
                            results.append(
                                {
                                    "url": checked["url"],
                                    "status": "error",
                                    "msg": cms_res["msg"],
                                    "codes": checked["codes"],
                                }
                            )
                    except Exception as e:
                        failed += 1
                        results.append({"url": checked["url"], "status": "error", "msg": str(e)})

                if submitted_ok > 0:
                    # Refresh index asynchronously so new share_down rows are immediately indexed
                    threading.Thread(target=library_index.refresh, daemon=True).start()

                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "summary": {"submitted": submitted_ok, "skipped": skipped_dup, "failed": failed},
                        "results": results,
                    },
                )

            if path == "/api/transfer/delete":
                ids = body.get("ids") or []
                if not ids:
                    return self._send_json(400, {"ok": False, "msg": "请选择要删除的记录"})
                res = cms.delete_share_down(ids)
                if res.get("ok"):
                    threading.Thread(target=library_index.refresh, daemon=True).start()
                return self._send_json(200, res)

            if path == "/api/transfer/config":
                res = cms.update_share_down_config(body)
                return self._send_json(200, res)

            if path == "/api/transfer/sync":
                res = cms.trigger_sync_lift()
                return self._send_json(200, res)

            if path == "/api/proxy/cache/clear":
                try:
                    _, res = fetch_proxy_json("/cache/clear", method="POST", timeout=5)
                    return self._send_json(200, {"ok": True, **res})
                except Exception as e:
                    return self._send_json(502, {"ok": False, "msg": f"清理缓存失败: {e}"})

            if path == "/api/proxy/diagnose":
                pickcode = (body.get("pickcode") or "").strip()
                report = run_proxy_diagnose(pickcode=pickcode)
                return self._send_json(200, {"ok": True, "report": report})

            # ================= TISSUE POST ROUTES =================
            if path == "/api/tissue/subscribes":
                num = (body.get("num") or "").strip()
                if not num:
                    return self._send_json(400, {"ok": False, "msg": "请填写番号"})
                payload = {
                    "num": num,
                    "title": body.get("title") or num,
                    "cover": body.get("cover") or "",
                    "actors": body.get("actors") or "",
                    "premiered": body.get("premiered") or None,
                    "is_hd": bool(body.get("is_hd", True)),
                    "is_zh": bool(body.get("is_zh", False)),
                    "is_uncensored": bool(body.get("is_uncensored", False)),
                    "include_keyword": body.get("include_keyword") or "",
                    "exclude_keyword": body.get("exclude_keyword") or "",
                }
                return self._send_json(200, tissue.add_subscribe(payload))

            if path == "/api/tissue/subscribes/delete":
                sid = body.get("id")
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, tissue.delete_subscribe(int(sid)))

            if path == "/api/tissue/subscribes/resubscribe":
                sid = body.get("id")
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, tissue.resubscribe(int(sid)))

            if path == "/api/tissue/schedules/fire":
                key = (body.get("key") or "").strip()
                if not key:
                    return self._send_json(400, {"ok": False, "msg": "缺少任务 key"})
                return self._send_json(200, tissue.fire_schedule(key))

            if path == "/api/tissue/site/login-submit":
                site_id = int(body.get("site_id") or 2)
                payload = {
                    "cookies": body.get("cookies") or "",
                    "authenticity_token": body.get("authenticity_token") or "",
                    "username": (body.get("username") or "").strip(),
                    "password": body.get("password") or "",
                    "captcha": (body.get("captcha") or "").strip(),
                }
                if not payload["username"] or not payload["password"] or not payload["captcha"]:
                    return self._send_json(400, {"ok": False, "msg": "请填写完整的账号、密码和验证码"})
                return self._send_json(200, tissue.submit_site_login(site_id, payload))

            if path == "/api/tissue/site/update":
                if not body.get("id"):
                    return self._send_json(400, {"ok": False, "msg": "缺少站点 ID"})
                payload = {
                    "id": int(body["id"]),
                    "priority": int(body.get("priority", 1)),
                    "alternate_host": (body.get("alternate_host") or "").strip() or None,
                    "status": bool(body.get("status", True)),
                    "cookies": (body.get("cookies") or "").strip() or None,
                    "language": (body.get("language") or "").strip() or None,
                }
                return self._send_json(200, tissue.update_site(payload))

            if path == "/api/tissue/site/testing":
                return self._send_json(200, tissue.test_sites())

            # ================= MDC POST ROUTES =================
            if path == "/api/mdc/tasks/restart":
                if body.get("ids"):
                    return self._send_json(200, mdc.restart_tasks_batch(body["ids"]))
                if body.get("id"):
                    return self._send_json(
                        200,
                        mdc.restart_task(
                            body["id"],
                            overwrite_id=(body.get("overwrite_id") or "").strip() or None,
                            url_override=(body.get("url_override") or "").strip() or None,
                        ),
                    )
                return self._send_json(400, {"ok": False, "msg": "缺少任务 ID"})

            if path == "/api/mdc/tasks/stop":
                if not body.get("id"):
                    return self._send_json(400, {"ok": False, "msg": "缺少任务 ID"})
                return self._send_json(200, mdc.stop_task(body["id"]))

            if path == "/api/mdc/tasks/reorganize":
                ids = body.get("ids") or []
                if not ids:
                    return self._send_json(400, {"ok": False, "msg": "请选择要重新整理的任务"})
                return self._send_json(200, mdc.reorganize_tasks(ids, use_global_config=body.get("use_global_config", True)))

            if path == "/api/mdc/manual-jobs/create":
                return self._send_json(
                    200,
                    mdc.create_manual_job(
                        paths=body.get("paths"),
                        target_folder=body.get("target_folder"),
                        link_mode=body.get("link_mode"),
                        delete_empty_parent=body.get("delete_empty_parent"),
                    ),
                )

            if path == "/api/mdc/manual-jobs/restart":
                ids = body.get("ids") or []
                if not ids:
                    return self._send_json(400, {"ok": False, "msg": "缺少任务 ID"})
                return self._send_json(200, mdc.restart_manual_jobs(ids))

            if path == "/api/mdc/manual-jobs/stop":
                ids = body.get("ids") or []
                if not ids:
                    return self._send_json(400, {"ok": False, "msg": "缺少任务 ID"})
                return self._send_json(200, mdc.stop_manual_jobs(ids))

            # ================= PIPELINE POST ROUTES =================
            if path == "/api/pipeline/config":
                return self._send_json(200, pipeline.update_config(body))

            if path == "/api/pipeline/patrol":
                auto_heal = body.get("auto_heal", False)
                max_heal = min(10, max(1, int(body.get("max_heal", 5))))
                return self._send_json(200, pipeline.run_patrol(auto_heal=bool(auto_heal), max_heal=max_heal))

            if path == "/api/pipeline/repair":
                strm = (body.get("strm") or "").strip()
                if not strm:
                    return self._send_json(400, {"ok": False, "msg": "缺少 .strm 路径"})
                return self._send_json(200, pipeline.repair_item(strm, reason="面板一键修复"))

            if path == "/api/pipeline/trigger":
                return self._send_json(200, pipeline.notify_mdc_finished(body))

            # ================= VPN & VPS PROBE POST ROUTES =================
            if path == "/api/vpn/test":
                nodes = body.get("nodes")
                if body.get("node"):
                    nodes = [body["node"]]
                return self._send_json(200, vpn_monitor.test_nodes(node_names=nodes, test_url=body.get("url")))

            if path == "/api/vpn/speedtest/start":
                nodes = body.get("nodes")
                if body.get("node"):
                    nodes = [body["node"]]
                return self._send_json(
                    200,
                    vpn_monitor.start_speedtest(
                        node_names=nodes,
                        group_name=(body.get("group") or "").strip() or None,
                        source=(body.get("source") or "cloudflare").strip(),
                        duration_sec=body.get("duration_sec", 6),
                    ),
                )

            if path == "/api/vpn/speedtest/stop":
                return self._send_json(200, vpn_monitor.stop_speedtest())

            if path == "/api/vpn/select":
                grp = (body.get("group") or "").strip()
                node = (body.get("node") or "").strip()
                if not grp or not node:
                    return self._send_json(400, {"ok": False, "msg": "缺少策略组或节点名"})
                return self._send_json(200, vpn_monitor.select_node(grp, node))

            if path == "/api/vpn/config":
                return self._send_json(200, vpn_monitor.update_config(body))

            if path == "/api/vpn/probe/bind":
                node = (body.get("node") or "").strip()
                if not node:
                    return self._send_json(400, {"ok": False, "msg": "缺少节点名"})
                return self._send_json(200, vpn_monitor.bind_probe(node, (body.get("agent_id") or "").strip()))

            if path == "/api/vpn/probe/update":
                aid = (body.get("agent_id") or "").strip()
                if not aid:
                    return self._send_json(400, {"ok": False, "msg": "缺少探针 ID"})
                return self._send_json(
                    200,
                    vpn_monitor.update_probe_meta(
                        aid,
                        label=body.get("label"),
                        quota_gb=body.get("quota_gb"),
                        reset_day=body.get("reset_day"),
                    ),
                )

            if path == "/api/vpn/probe/delete":
                aid = (body.get("agent_id") or "").strip()
                if not aid:
                    return self._send_json(400, {"ok": False, "msg": "缺少探针 ID"})
                return self._send_json(200, vpn_monitor.delete_probe(aid))

            if path == "/api/vpn/probe/pull/script":
                cmd, uninstall = vpn_monitor.build_pull_install_cmd(
                    agent_id=(body.get("agent_id") or "de-vps").strip(),
                    label=(body.get("label") or "").strip(),
                    port=body.get("port", 19529),
                )
                return self._send_json(200, {"ok": True, "cmd": cmd, "uninstall_cmd": uninstall})

            if path == "/api/vpn/probe/pull/add":
                return self._send_json(
                    200,
                    vpn_monitor.add_pull_probe(
                        agent_id=body.get("agent_id"),
                        label=body.get("label"),
                        host_or_url=body.get("host"),
                        port=body.get("port", 19529),
                        use_proxy=bool(body.get("use_proxy", False)),
                        quota_gb=body.get("quota_gb", 1000),
                        reset_day=body.get("reset_day", 1),
                    ),
                )

            if path == "/api/vpn/subs/add":
                return self._send_json(
                    200,
                    vpn_monitor.add_subscription(
                        name=body.get("name"),
                        url=body.get("url"),
                        mode=(body.get("mode") or "overlay").strip(),
                        fetch_mode=(body.get("fetch_mode") or "auto").strip(),
                    ),
                )

            if path == "/api/vpn/subs/update":
                return self._send_json(
                    200,
                    vpn_monitor.update_subscription(sub_id=(body.get("id") or "").strip() or None),
                )

            if path == "/api/vpn/subs/toggle":
                sid = (body.get("id") or "").strip()
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, vpn_monitor.toggle_subscription(sid))

            if path == "/api/vpn/subs/delete":
                sid = (body.get("id") or "").strip()
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, vpn_monitor.delete_subscription(sid))

            if path == "/api/vpn/subs/rollback":
                return self._send_json(200, vpn_monitor.rollback_config())

            # ================= QBITTORRENT POST ROUTES =================
            if path == "/api/qb/add":
                return self._send_json(
                    200,
                    qb.add_torrents(
                        urls=body.get("urls") or "",
                        files=body.get("files") or [],
                        category=body.get("category") or "",
                        save_path=body.get("save_path") or "",
                        tags=body.get("tags") or "",
                        paused=bool(body.get("paused", False)),
                        dl_limit_kb=body.get("dl_limit_kb") or 0,
                        up_limit_kb=body.get("up_limit_kb") or 0,
                    ),
                )

            if path == "/api/qb/action":
                return self._send_json(
                    200,
                    qb.action_torrents(
                        action=body.get("action"),
                        hashes=body.get("hashes"),
                        delete_files=bool(body.get("delete_files", False)),
                    ),
                )

            if path == "/api/qb/category":
                return self._send_json(200, qb.set_category(body.get("hashes"), body.get("category") or ""))

            if path == "/api/qb/speed-limit":
                if body.get("toggle_alt"):
                    return self._send_json(200, qb.toggle_alt_speed())
                return self._send_json(
                    200,
                    qb.set_global_limits(
                        dl_limit_kb=body.get("dl_limit_kb"),
                        up_limit_kb=body.get("up_limit_kb"),
                    ),
                )

            # ================= MOVIEPILOT POST ROUTES =================
            if path == "/api/mp/subscribe/add":
                return self._send_json(200, mp.add_subscribe(body))

            if path == "/api/mp/subscribe/delete":
                sid = body.get("id")
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, mp.delete_subscribe(sid))

            if path == "/api/mp/subscribe/search":
                sid = body.get("id")
                if not sid:
                    return self._send_json(400, {"ok": False, "msg": "缺少订阅 ID"})
                return self._send_json(200, mp.search_subscribe_now(sid))

            if path == "/api/mp/download":
                return self._send_json(200, mp.download_torrent(body.get("media_info"), body.get("torrent_info")))

            return self._send_json(404, {"ok": False, "msg": f"未知接口: {path}"})
        except Exception as e:
            log(f"POST {path} error:", e)
            return self._send_json(500, {"ok": False, "msg": str(e)})


class DualStackServer(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main():
    log(f"初始化媒体库索引 (DB={CMS_DB}, MEDIA={MEDIA_DIR})...")
    st = library_index.refresh()
    log(
        f"索引就绪: 云端视频={st['cloud_videos']}, 本地STRM={st['local_strms']}, "
        f"历史转存={st['share_history']}, 番号索引={st['indexed_codes']}, 耗时={st['refresh_ms']}ms"
    )
    log(f"NAS Media Hub v{APP_VERSION} 监听 [::]:{PORT} (IPv4+IPv6), CMS={CMS_BASE}, PROXY={PROXY_BASE}")
    DualStackServer(("::", PORT), HubHandler).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
