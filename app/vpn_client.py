#!/usr/bin/env python3
"""VPN Monitor (Clash/Mihomo API) + Lightweight VPS Probe Receiver.

Combines:
1. Local Mihomo/CrashCore controller API (127.0.0.1:9999):
   - Real-time active connections, per-node & global rx/tx speed (2s sampler)
   - CrashCore process CPU% and RSS memory from Linux /proc
   - Concurrent node latency probing (on-demand + periodic background history)
   - Proxy group node switching
2. Built-in VPS Probe receiver (zero external dependencies on VPS):
   - Token-authenticated HTTP heartbeat push every 5s
   - VPS CPU, memory, load, disk, NIC speed, uptime, and reboot-safe monthly traffic counter
   - Flexible binding: bind one VPS probe to one or multiple Clash proxy nodes
   - Auto-generated one-line systemd installer script served directly by nas-hub
"""
import base64
import collections
import concurrent.futures
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SKIP_PROXY_TYPES = {"Direct", "Reject", "RejectDrop", "Pass", "Compatible"}
GROUP_PROXY_TYPES = {"Selector", "URLTest", "Fallback", "LoadBalance", "Relay"}
CN_RULE_PROVIDER_LINE = "  cn: {type: http, behavior: domain, format: mrs, path: ./ruleset/cn.mrs, interval: 86400, url: https://testingcf.jsdelivr.net/gh/juewuy/ShellCrash@update/bin/geodata/mrs_geosite_cn.mrs}"
PAYLOAD_YAML_SECTIONS = ("proxies", "proxy-providers", "proxy-groups", "rules", "rule-providers", "sub-rules")

TEST_URL_PRESETS = {
    "gstatic": "http://www.gstatic.com/generate_204",
    "cloudflare": "http://cp.cloudflare.com/generate_204",
    "github": "https://github.com/favicon.ico",
}

SPEEDTEST_SOURCES = {
    "cloudflare": {
        "label": "Cloudflare 50MB",
        "url": "https://speed.cloudflare.com/__down?bytes=50000000",
        "max_bytes": 50000000,
    },
    "cachefly": {
        "label": "CacheFly 100MB",
        "url": "https://cachefly.cachefly.net/100mb.test",
        "max_bytes": 104857600,
    },
    "hetzner": {
        "label": "Hetzner 100MB",
        "url": "https://ash-speed.hetzner.com/100MB.bin",
        "max_bytes": 104857600,
    },
}

VPS_AGENT_SCRIPT = r'''#!/usr/bin/env python3
"""Minimal zero-dependency Linux VPS probe agent for NAS Hub (<10MB RAM)."""
import json
import os
import platform
import shutil
import socket
import sys
import time
import urllib.request

PUSH_URL = os.environ.get("HUB_PUSH_URL", "").strip()
TOKEN = os.environ.get("HUB_TOKEN", "").strip()
AGENT_ID = os.environ.get("AGENT_ID", socket.gethostname()).strip()
AGENT_LABEL = os.environ.get("AGENT_LABEL", AGENT_ID).strip()
INTERVAL = max(3, int(os.environ.get("PUSH_INTERVAL", "5")))
IGNORE_PREFIXES = ("lo", "docker", "br-", "veth", "wg", "tun", "tap", "virbr", "tailscale")


def read_cpu():
    with open("/proc/stat", "r", encoding="utf-8") as f:
        p = [int(x) for x in f.readline().split()[1:]]
    idle = p[3] + (p[4] if len(p) > 4 else 0)
    return sum(p), idle


def read_cpu_model():
    try:
        for ln in open("/proc/cpuinfo", "r", encoding="utf-8"):
            if ln.lower().startswith("model name"):
                raw = ln.split(":", 1)[1].strip()
                for s in ("(R)", "(TM)", "CPU "):
                    raw = raw.replace(s, " ")
                return " ".join(raw.split())[:60]
    except Exception:
        pass
    return platform.machine()


def read_mem():
    m = {}
    for ln in open("/proc/meminfo", "r", encoding="utf-8"):
        if ":" in ln:
            k, v = ln.split(":", 1)
            parts = v.strip().split()
            if parts and parts[0].isdigit():
                m[k] = int(parts[0]) * 1024
    tot = m.get("MemTotal", 0)
    avail = m.get("MemAvailable", m.get("MemFree", 0))
    used = max(0, tot - avail)
    return tot, used, round(used / tot * 100, 1) if tot > 0 else 0.0


def read_net():
    rx = tx = 0
    for ln in open("/proc/net/dev", "r", encoding="utf-8").readlines()[2:]:
        if ":" not in ln:
            continue
        name, rest = ln.split(":", 1)
        name = name.strip()
        if any(name.startswith(p) for p in IGNORE_PREFIXES):
            continue
        cols = rest.split()
        if len(cols) >= 9:
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def main():
    if not PUSH_URL or not TOKEN:
        print("Missing HUB_PUSH_URL or HUB_TOKEN", file=sys.stderr)
        sys.exit(1)
    model = read_cpu_model()
    cores = os.cpu_count() or 1
    os_name = f"{platform.system()} {platform.release().split('-')[0]}"
    prev_cpu = read_cpu()
    prev_net = read_net()
    prev_t = time.monotonic()

    while True:
        time.sleep(INTERVAL)
        try:
            now_t = time.monotonic()
            dt = max(0.5, now_t - prev_t)
            cur_cpu = read_cpu()
            cur_net = read_net()
            d_tot = cur_cpu[0] - prev_cpu[0]
            d_idle = cur_cpu[1] - prev_cpu[1]
            cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_tot) * 100.0)), 1) if d_tot > 0 else 0.0
            rx_bps = round(max(0.0, (cur_net[0] - prev_net[0]) / dt), 1)
            tx_bps = round(max(0.0, (cur_net[1] - prev_net[1]) / dt), 1)
            prev_cpu, prev_net, prev_t = cur_cpu, cur_net, now_t

            mem_tot, mem_used, mem_pct = read_mem()
            du = shutil.disk_usage("/")
            load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
            uptime = int(float(open("/proc/uptime").read().split()[0]))

            payload = {
                "agent_id": AGENT_ID,
                "label": AGENT_LABEL,
                "hostname": socket.gethostname(),
                "os": os_name,
                "uptime_sec": uptime,
                "cpu_model": model,
                "cpu_cores": cores,
                "cpu_pct": cpu_pct,
                "load": load,
                "mem_total": mem_tot,
                "mem_used": mem_used,
                "mem_pct": mem_pct,
                "disk_total": du.total,
                "disk_used": du.used,
                "disk_pct": round(du.used / du.total * 100, 1) if du.total > 0 else 0.0,
                "net_rx_bps": rx_bps,
                "net_tx_bps": tx_bps,
                "net_rx_total": cur_net[0],
                "net_tx_total": cur_net[1],
            }
            req = urllib.request.Request(
                PUSH_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {TOKEN}",
                    "User-Agent": "nas-hub-vps-probe/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                r.read(128)
        except Exception:
            pass


if __name__ == "__main__":
    main()
'''

VPS_PULL_AGENT_SCRIPT = r'''#!/usr/bin/env python3
"""Minimal zero-dependency Linux VPS Pull-mode probe agent for NAS Hub (<10MB RAM)."""
import hmac
import http.server
import json
import os
import platform
import shutil
import socket
import sys
import threading
import time
import urllib.parse

PORT = int(os.environ.get("PROBE_PORT", "19529"))
TOKEN = os.environ.get("PROBE_TOKEN", "").strip()
AGENT_ID = os.environ.get("AGENT_ID", socket.gethostname()).strip()
AGENT_LABEL = os.environ.get("AGENT_LABEL", AGENT_ID).strip()
IGNORE_PREFIXES = ("lo", "docker", "br-", "veth", "wg", "tun", "tap", "virbr", "tailscale")

_lock = threading.Lock()
_snap = {}


def read_cpu():
    with open("/proc/stat", "r", encoding="utf-8") as f:
        p = [int(x) for x in f.readline().split()[1:]]
    idle = p[3] + (p[4] if len(p) > 4 else 0)
    return sum(p), idle


def read_cpu_model():
    try:
        for ln in open("/proc/cpuinfo", "r", encoding="utf-8"):
            if ln.lower().startswith("model name"):
                raw = ln.split(":", 1)[1].strip()
                for s in ("(R)", "(TM)", "CPU "):
                    raw = raw.replace(s, " ")
                return " ".join(raw.split())[:60]
    except Exception:
        pass
    return platform.machine()


def read_mem():
    m = {}
    for ln in open("/proc/meminfo", "r", encoding="utf-8"):
        if ":" in ln:
            k, v = ln.split(":", 1)
            parts = v.strip().split()
            if parts and parts[0].isdigit():
                m[k] = int(parts[0]) * 1024
    tot = m.get("MemTotal", 0)
    avail = m.get("MemAvailable", m.get("MemFree", 0))
    used = max(0, tot - avail)
    return tot, used, round(used / tot * 100, 1) if tot > 0 else 0.0


def read_net():
    rx = tx = 0
    for ln in open("/proc/net/dev", "r", encoding="utf-8").readlines()[2:]:
        if ":" not in ln:
            continue
        name, rest = ln.split(":", 1)
        name = name.strip()
        if any(name.startswith(p) for p in IGNORE_PREFIXES):
            continue
        cols = rest.split()
        if len(cols) >= 9:
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def sample_loop():
    model = read_cpu_model()
    cores = os.cpu_count() or 1
    os_name = f"{platform.system()} {platform.release().split('-')[0]}"
    prev_cpu = read_cpu()
    prev_net = read_net()
    prev_t = time.monotonic()

    # Publish initial snapshot immediately
    mem_tot, mem_used, mem_pct = read_mem()
    du = shutil.disk_usage("/")
    with _lock:
        _snap.update({
            "agent_id": AGENT_ID,
            "label": AGENT_LABEL,
            "hostname": socket.gethostname(),
            "os": os_name,
            "uptime_sec": int(float(open("/proc/uptime").read().split()[0])),
            "cpu_model": model,
            "cpu_cores": cores,
            "cpu_pct": 0.0,
            "load": [float(x) for x in open("/proc/loadavg").read().split()[:3]],
            "mem_total": mem_tot,
            "mem_used": mem_used,
            "mem_pct": mem_pct,
            "disk_total": du.total,
            "disk_used": du.used,
            "disk_pct": round(du.used / du.total * 100, 1) if du.total > 0 else 0.0,
            "net_rx_bps": 0.0,
            "net_tx_bps": 0.0,
            "net_rx_total": prev_net[0],
            "net_tx_total": prev_net[1],
        })

    while True:
        time.sleep(2)
        try:
            now_t = time.monotonic()
            dt = max(0.5, now_t - prev_t)
            cur_cpu = read_cpu()
            cur_net = read_net()
            d_tot = cur_cpu[0] - prev_cpu[0]
            d_idle = cur_cpu[1] - prev_cpu[1]
            cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_tot) * 100.0)), 1) if d_tot > 0 else 0.0
            rx_bps = round(max(0.0, (cur_net[0] - prev_net[0]) / dt), 1)
            tx_bps = round(max(0.0, (cur_net[1] - prev_net[1]) / dt), 1)
            prev_cpu, prev_net, prev_t = cur_cpu, cur_net, now_t

            mem_tot, mem_used, mem_pct = read_mem()
            du = shutil.disk_usage("/")
            load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
            uptime = int(float(open("/proc/uptime").read().split()[0]))
            with _lock:
                _snap.update({
                    "agent_id": AGENT_ID,
                    "label": AGENT_LABEL,
                    "hostname": socket.gethostname(),
                    "os": os_name,
                    "uptime_sec": uptime,
                    "cpu_model": model,
                    "cpu_cores": cores,
                    "cpu_pct": cpu_pct,
                    "load": load,
                    "mem_total": mem_tot,
                    "mem_used": mem_used,
                    "mem_pct": mem_pct,
                    "disk_total": du.total,
                    "disk_used": du.used,
                    "disk_pct": round(du.used / du.total * 100, 1) if du.total > 0 else 0.0,
                    "net_rx_bps": rx_bps,
                    "net_tx_bps": tx_bps,
                    "net_rx_total": cur_net[0],
                    "net_tx_total": cur_net[1],
                })
        except Exception:
            pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path not in ("/metrics", "/"):
            return self._send(404, {"ok": False})
        auth = (self.headers.get("Authorization") or "").strip()
        tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not tok:
            tok = (urllib.parse.parse_qs(u.query).get("token") or [""])[0]
        if not TOKEN or not hmac.compare_digest(tok, TOKEN):
            return self._send(401, {"ok": False, "msg": "unauthorized"})
        with _lock:
            data = dict(_snap)
        return self._send(200, data)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    if not TOKEN:
        print("Missing PROBE_TOKEN", file=sys.stderr)
        sys.exit(1)
    threading.Thread(target=sample_loop, daemon=True).start()
    Server(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
'''


def _billing_period_key(reset_day=1):
    lt = time.localtime()
    y, m, d = lt.tm_year, lt.tm_mon, lt.tm_mday
    if d < max(1, min(28, int(reset_day or 1))):
        m -= 1
        if m <= 0:
            m = 12
            y -= 1
    return f"{y:04d}-{m:02d}"


def _find_clash_pid():
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                comm = open(f"/proc/{entry}/comm", "r", encoding="utf-8").read().strip().lower()
                if comm in ("crashcore", "mihomo", "clash", "clash-meta"):
                    return int(entry), comm
            except Exception:
                continue
    except Exception:
        pass
    return None, ""


def _read_proc_cpu_mem(pid):
    """Return (proc_jiffies, rss_bytes) for a PID, or (None, 0)."""
    try:
        stat = open(f"/proc/{pid}/stat", "r", encoding="utf-8").read()
        after = stat[stat.rfind(")") + 2 :].split()
        jiffies = int(after[11]) + int(after[12])
        rss = 0
        for ln in open(f"/proc/{pid}/status", "r", encoding="utf-8"):
            if ln.startswith("VmRSS:"):
                parts = ln.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    rss = int(parts[1]) * 1024
                break
        return jiffies, rss
    except Exception:
        return None, 0


def _read_total_cpu_jiffies():
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            return sum(int(x) for x in f.readline().split()[1:])
    except Exception:
        return 0


class VPNMonitor:
    def __init__(self, clash_base="http://127.0.0.1:9999", clash_secret="", data_dir="/data"):
        self.clash_base = clash_base.rstrip("/")
        self.clash_secret = (clash_secret or "").strip()
        self.data_dir = data_dir
        self.state_file = os.path.join(data_dir, "vpn_state.json")
        self.shellcrash_dir = os.environ.get("SHELLCRASH_DIR", "/etc/ShellCrash")
        self.shellcrash_tmp = os.environ.get("SHELLCRASH_TMP", "/tmp/ShellCrash")
        self.base_yaml_file = os.path.join(data_dir, "clash_base.yaml")
        self.header_yaml_file = os.path.join(data_dir, "shellcrash_header.yaml")
        self.backup_dir = os.path.join(data_dir, "clash_backups")

        self._lock = threading.RLock()
        self._sub_lock = threading.RLock()
        self.config = {
            "test_url": TEST_URL_PRESETS["gstatic"],
            "timeout_ms": 5000,
            "probe_interval_sec": 60,
            "green_ms": 200,
            "yellow_ms": 450,
            "default_group": "🚀 节点选择",
        }
        self.probe_token = ""
        self.node_history = {}       # node_name -> deque of {t, ts, ms, ok}
        self.node_speedtests = {}    # node_name -> latest download speedtest result
        self.node_bindings = {}      # node_name -> agent_id
        self.vps_probes = {}         # agent_id -> dict (latest metrics, quota, monthly traffic, history deque)
        self.pull_targets = {}       # agent_id -> {agent_id, label, url, token, use_proxy, enabled, last_error}
        self.subscriptions = []      # list of subscription dicts

        # Live Clash state
        self._clash_online = False
        self._clash_version = ""
        self._clash_mode = "Rule"
        self._mixed_port = 7890
        self._groups = []
        self._nodes = {}             # node_name -> {name, type, udp, ...}
        self._conn_stats = {
            "active_conns": 0,
            "download_total": 0,
            "upload_total": 0,
            "rx_bps": 0.0,
            "tx_bps": 0.0,
            "top_connections": [],
            "per_node": {},          # node_name -> {conns, rx_bps, tx_bps, dl_bytes, ul_bytes}
        }
        self._traffic_history = collections.deque(maxlen=30)
        self._proc_stats = {"pid": None, "name": "CrashCore", "cpu_pct": 0.0, "rss_bytes": 0}
        self._prev_totals = None
        self._prev_node_bytes = {}
        self._prev_proc = None
        self._last_save_ts = 0.0

        # Active download speedtest state
        self._speedtest_lock = threading.Lock()
        self._speedtest_stop = threading.Event()
        self._speedtest_job = {
            "running": False,
            "mode": "single",
            "group": "",
            "queue": [],
            "completed": 0,
            "total": 0,
            "current_node": "",
            "restore_node": "",
            "source": "cloudflare",
            "source_label": SPEEDTEST_SOURCES["cloudflare"]["label"],
            "duration_sec": 6,
            "elapsed_sec": 0.0,
            "progress_pct": 0,
            "bytes": 0,
            "current_bps": 0.0,
            "avg_bps": 0.0,
            "peak_bps": 0.0,
            "ttfb_ms": 0,
            "samples": [],
            "results": [],
            "error": "",
            "cancelled": False,
            "finished_at": "",
        }

        self._load_state()
        if not self.probe_token:
            self.probe_token = secrets.token_hex(16)
            self._save_state()
        self._init_subscriptions_and_base()

        threading.Thread(target=self._traffic_loop, daemon=True).start()
        threading.Thread(target=self._latency_loop, daemon=True).start()
        threading.Thread(target=self._pull_loop, daemon=True).start()

    def _load_state(self):
        try:
            if not os.path.exists(self.state_file):
                return
            d = json.load(open(self.state_file, "r", encoding="utf-8"))
            if isinstance(d.get("config"), dict):
                self.config.update(d["config"])
            self.probe_token = d.get("probe_token") or ""
            if isinstance(d.get("node_bindings"), dict):
                self.node_bindings = d["node_bindings"]
            if isinstance(d.get("node_speedtests"), dict):
                self.node_speedtests = d["node_speedtests"]
            if isinstance(d.get("pull_targets"), dict):
                self.pull_targets = d["pull_targets"]
            if isinstance(d.get("subscriptions"), list):
                self.subscriptions = d["subscriptions"]
            for n, pts in (d.get("node_history") or {}).items():
                if isinstance(pts, list):
                    self.node_history[n] = collections.deque(pts[-48:], maxlen=48)
            for aid, pdata in (d.get("vps_probes") or {}).items():
                if isinstance(pdata, dict):
                    hist = collections.deque((pdata.get("history") or [])[-48:], maxlen=48)
                    pdata["history"] = hist
                    self.vps_probes[aid] = pdata
        except Exception:
            pass

    def _save_state(self):
        try:
            with self._lock:
                probes_ser = {}
                for aid, p in self.vps_probes.items():
                    cp = dict(p)
                    cp["history"] = list(p.get("history") or [])[-48:]
                    probes_ser[aid] = cp
                payload = {
                    "config": self.config,
                    "probe_token": self.probe_token,
                    "node_bindings": self.node_bindings,
                    "node_history": {k: list(v)[-48:] for k, v in self.node_history.items()},
                    "node_speedtests": dict(self.node_speedtests),
                    "pull_targets": dict(self.pull_targets),
                    "subscriptions": list(self.subscriptions),
                    "vps_probes": probes_ser,
                }
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, self.state_file)
            self._last_save_ts = time.time()
        except Exception:
            pass

    def _clash_req(self, method, path, body=None, timeout=6):
        url = self.clash_base + path
        headers = {"Accept": "application/json"}
        if self.clash_secret:
            headers["Authorization"] = f"Bearer {self.clash_secret}"
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", "replace").strip()
            except Exception:
                pass
            raise RuntimeError(f"HTTP {e.code}: {err_body or e.reason}")

    def refresh_clash_proxies(self):
        try:
            _, ver = self._clash_req("GET", "/version", timeout=3)
            _, cfg = self._clash_req("GET", "/configs", timeout=3)
            _, prx = self._clash_req("GET", "/proxies", timeout=4)
            proxies = prx.get("proxies") or {}
            groups = []
            nodes = {}
            for name, obj in proxies.items():
                ptype = obj.get("type") or ""
                if obj.get("all") or ptype in GROUP_PROXY_TYPES:
                    groups.append(
                        {
                            "name": name,
                            "type": ptype,
                            "now": obj.get("now") or "",
                            "all": obj.get("all") or [],
                        }
                    )
                elif ptype not in SKIP_PROXY_TYPES:
                    hist = obj.get("history") or []
                    last_delay = int(hist[-1].get("delay") or 0) if hist else 0
                    nodes[name] = {
                        "name": name,
                        "type": ptype,
                        "udp": bool(obj.get("udp")),
                        "clash_last_delay": last_delay,
                    }
                    # Seed initial point from Clash history if we have none yet
                    with self._lock:
                        if name not in self.node_history and last_delay > 0:
                            dq = collections.deque(maxlen=48)
                            dq.append({"t": time.strftime("%H:%M:%S"), "ts": int(time.time()), "ms": last_delay, "ok": True})
                            self.node_history[name] = dq

            # Sort groups: put default_group / Selector first, GLOBAL last
            groups.sort(key=lambda g: (g["name"] == "GLOBAL", g["name"] != self.config.get("default_group"), g["type"] != "Selector", g["name"]))
            with self._lock:
                self._clash_online = True
                self._clash_version = ver.get("version") or ""
                self._clash_mode = cfg.get("mode") or "Rule"
                mp = int(cfg.get("mixed-port") or cfg.get("port") or 7890)
                if mp > 0:
                    self._mixed_port = mp
                self._groups = groups
                self._nodes = nodes
            return True
        except Exception:
            with self._lock:
                self._clash_online = False
            return False

    def _sample_traffic_and_proc(self):
        now_m = time.monotonic()
        # 1. Sample CrashCore CPU & RSS
        pid = self._proc_stats.get("pid")
        pname = self._proc_stats.get("name") or "CrashCore"
        if not pid or not os.path.exists(f"/proc/{pid}/stat"):
            pid, pname = _find_clash_pid()
        if pid:
            pj, rss = _read_proc_cpu_mem(pid)
            tj = _read_total_cpu_jiffies()
            cpu_pct = 0.0
            if pj is not None and self._prev_proc and self._prev_proc[0] == pid:
                dp = pj - self._prev_proc[1]
                dtj = tj - self._prev_proc[2]
                if dtj > 0 and dp >= 0:
                    cpu_pct = round(min(100.0 * (os.cpu_count() or 1), (dp / dtj) * 100.0 * (os.cpu_count() or 1)), 1)
            self._prev_proc = (pid, pj or 0, tj)
            with self._lock:
                self._proc_stats = {"pid": pid, "name": pname, "cpu_pct": cpu_pct, "rss_bytes": rss}

        # 2. Sample Clash /connections
        try:
            _, data = self._clash_req("GET", "/connections", timeout=3)
            dl_tot = int(data.get("downloadTotal") or 0)
            ul_tot = int(data.get("uploadTotal") or 0)
            conns = data.get("connections") or []

            rx_bps = tx_bps = 0.0
            if self._prev_totals:
                dt = max(0.5, now_m - self._prev_totals[2])
                rx_bps = round(max(0.0, (dl_tot - self._prev_totals[0]) / dt), 1)
                tx_bps = round(max(0.0, (ul_tot - self._prev_totals[1]) / dt), 1)
            self._prev_totals = (dl_tot, ul_tot, now_m)

            with self._lock:
                known_nodes = set(self._nodes.keys())

            node_agg = {}
            top_conns = []
            for c in conns:
                chains = c.get("chains") or []
                dl = int(c.get("download") or 0)
                ul = int(c.get("upload") or 0)
                meta = c.get("metadata") or {}
                host = meta.get("host") or meta.get("destinationIP") or "-"
                port = meta.get("destinationPort") or ""
                node_hit = next((ch for ch in chains if ch in known_nodes), chains[0] if chains else "DIRECT")
                if node_hit in known_nodes:
                    a = node_agg.setdefault(node_hit, {"conns": 0, "dl_bytes": 0, "ul_bytes": 0})
                    a["conns"] += 1
                    a["dl_bytes"] += dl
                    a["ul_bytes"] += ul
                top_conns.append(
                    {
                        "host": f"{host}:{port}" if port else host,
                        "network": meta.get("network") or "",
                        "node": node_hit,
                        "chains": " → ".join(reversed(chains[:3])),
                        "dl": dl,
                        "ul": ul,
                        "rule": c.get("rule") or "",
                    }
                )
            top_conns.sort(key=lambda x: x["dl"] + x["ul"], reverse=True)

            # Compute per-node approximate rate from active conn totals
            per_node_out = {}
            for nname, a in node_agg.items():
                prev = self._prev_node_bytes.get(nname)
                n_rx = n_tx = 0.0
                if prev:
                    dt = max(0.5, now_m - prev[2])
                    if a["dl_bytes"] >= prev[0]:
                        n_rx = round((a["dl_bytes"] - prev[0]) / dt, 1)
                    if a["ul_bytes"] >= prev[1]:
                        n_tx = round((a["ul_bytes"] - prev[1]) / dt, 1)
                self._prev_node_bytes[nname] = (a["dl_bytes"], a["ul_bytes"], now_m)
                per_node_out[nname] = {**a, "rx_bps": n_rx, "tx_bps": n_tx}

            with self._lock:
                self._clash_online = True
                self._conn_stats = {
                    "active_conns": len(conns),
                    "download_total": dl_tot,
                    "upload_total": ul_tot,
                    "rx_bps": rx_bps,
                    "tx_bps": tx_bps,
                    "top_connections": top_conns[:15],
                    "per_node": per_node_out,
                }
                self._traffic_history.append({"t": time.strftime("%H:%M:%S"), "rx": rx_bps, "tx": tx_bps})
        except Exception:
            pass

    def _traffic_loop(self):
        self.refresh_clash_proxies()
        tick = 0
        while True:
            try:
                self._sample_traffic_and_proc()
                tick += 1
                if tick % 10 == 0:
                    self.refresh_clash_proxies()
            except Exception:
                pass
            time.sleep(2.0)

    def _probe_single_node(self, node_name, test_url=None, timeout_ms=None):
        u = test_url or self.config.get("test_url") or TEST_URL_PRESETS["gstatic"]
        tm = int(timeout_ms or self.config.get("timeout_ms") or 5000)
        q = urllib.parse.urlencode({"timeout": tm, "url": u})
        enc_name = urllib.parse.quote(node_name, safe="")
        now = time.time()
        try:
            _, res = self._clash_req("GET", f"/proxies/{enc_name}/delay?{q}", timeout=(tm / 1000.0) + 3)
            delay = int(res.get("delay") or 0)
            ok = delay > 0
            point = {"t": time.strftime("%H:%M:%S", time.localtime(now)), "ts": int(now), "ms": delay, "ok": ok}
        except Exception:
            point = {"t": time.strftime("%H:%M:%S", time.localtime(now)), "ts": int(now), "ms": 0, "ok": False}

        with self._lock:
            dq = self.node_history.get(node_name)
            if dq is None:
                dq = self.node_history[node_name] = collections.deque(maxlen=48)
            dq.append(point)
        return {"name": node_name, **point}

    def test_nodes(self, node_names=None, test_url=None):
        self.refresh_clash_proxies()
        with self._lock:
            targets = list(node_names) if node_names else list(self._nodes.keys())
        if not targets:
            return {"ok": False, "msg": "未发现可测速节点", "results": []}
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as ex:
            futs = [ex.submit(self._probe_single_node, n, test_url) for n in targets]
            for f in concurrent.futures.as_completed(futs):
                results.append(f.result())
        self._save_state()
        return {"ok": True, "results": results}

    def _latency_loop(self):
        time.sleep(3)
        while True:
            interval = int(self.config.get("probe_interval_sec") or 60)
            if interval > 0:
                try:
                    self.test_nodes()
                except Exception:
                    pass
                time.sleep(max(15, interval))
            else:
                time.sleep(5)

    def select_node(self, group_name, node_name):
        enc = urllib.parse.quote(group_name, safe="")
        try:
            self._clash_req("PUT", f"/proxies/{enc}", body={"name": node_name}, timeout=5)
            self.refresh_clash_proxies()
            return {"ok": True, "msg": f"已将「{group_name}」切换为「{node_name}」"}
        except Exception as e:
            return {"ok": False, "msg": f"切换失败: {e}"}

    # ================= DOWNLOAD SPEEDTEST =================
    def get_speedtest_status(self):
        with self._lock:
            job = dict(self._speedtest_job)
            job["samples"] = list(self._speedtest_job.get("samples") or [])
            job["results"] = list(self._speedtest_job.get("results") or [])
            return {
                "ok": True,
                "job": job,
                "node_speedtests": dict(self.node_speedtests),
            }

    def stop_speedtest(self):
        self._speedtest_stop.set()
        return {"ok": True, "msg": "正在停止测速并恢复原节点..."}

    def start_speedtest(self, node_names=None, group_name=None, source="cloudflare", duration_sec=6):
        source_key = source if source in SPEEDTEST_SOURCES else "cloudflare"
        src_cfg = SPEEDTEST_SOURCES[source_key]
        dur = max(3, min(15, int(duration_sec or 6)))

        with self._lock:
            if self._speedtest_job.get("running"):
                return {"ok": False, "msg": f"正在测速「{self._speedtest_job.get('current_node')}」，请等待完成或先点击停止"}

        self.refresh_clash_proxies()
        with self._lock:
            groups = list(self._groups)
            nodes_map = dict(self._nodes)

        # Pick a Selector group that can switch to the target nodes
        grp = None
        if group_name:
            cand = next((g for g in groups if g["name"] == group_name and g.get("type") == "Selector"), None)
            if cand:
                grp = cand
        if grp is None:
            grp = next((g for g in groups if g["name"] == self.config.get("default_group") and g.get("type") == "Selector"), None)
        if grp is None:
            grp = next((g for g in groups if g.get("type") == "Selector" and g["name"] != "GLOBAL"), None)
        if grp is None:
            return {"ok": False, "msg": "未找到可切换的 Clash Selector 策略组"}

        if node_names:
            targets = [n for n in node_names if n in nodes_map]
        else:
            # Test all real proxy nodes inside this group (or all discovered nodes)
            grp_members = [n for n in (grp.get("all") or []) if n in nodes_map]
            targets = grp_members if grp_members else list(nodes_map.keys())

        if not targets:
            return {"ok": False, "msg": "未找到可进行下载测速的代理节点"}

        # If target node isn't inside chosen group, try to find a Selector group containing it
        if len(targets) == 1 and targets[0] not in (grp.get("all") or []):
            alt = next((g for g in groups if g.get("type") == "Selector" and targets[0] in (g.get("all") or [])), None)
            if alt:
                grp = alt

        self._speedtest_stop.clear()
        with self._lock:
            self._speedtest_job = {
                "running": True,
                "mode": "all" if len(targets) > 1 else "single",
                "group": grp["name"],
                "queue": list(targets),
                "completed": 0,
                "total": len(targets),
                "current_node": targets[0],
                "restore_node": grp.get("now") or "",
                "source": source_key,
                "source_label": src_cfg["label"],
                "duration_sec": dur,
                "elapsed_sec": 0.0,
                "progress_pct": 0,
                "bytes": 0,
                "current_bps": 0.0,
                "avg_bps": 0.0,
                "peak_bps": 0.0,
                "ttfb_ms": 0,
                "samples": [],
                "results": [],
                "error": "",
                "cancelled": False,
                "finished_at": "",
            }

        threading.Thread(
            target=self._run_speedtest_worker,
            args=(targets, grp["name"], grp.get("now") or "", source_key, dur),
            daemon=True,
        ).start()
        return {"ok": True, "msg": f"已启动下载测速（{len(targets)} 个节点 · {src_cfg['label']}）", "job": self.get_speedtest_status()["job"]}

    def _run_speedtest_worker(self, targets, group_name, orig_group_now, source_key, duration_sec):
        src_cfg = SPEEDTEST_SOURCES[source_key]
        url = src_cfg["url"]
        max_bytes = src_cfg["max_bytes"]
        proxy_port = self._mixed_port or 7890
        proxy_url = f"http://127.0.0.1:{proxy_port}"

        switched_group = False
        orig_fallback_now = None
        fallback_group = "🐟 漏网之鱼"

        with self._speedtest_lock:
            try:
                # Ensure fallback group routes through target Selector for Match-routed sources
                if source_key != "cachefly":
                    with self._lock:
                        fb = next((g for g in self._groups if g["name"] == fallback_group and g.get("type") == "Selector"), None)
                    if fb and fb.get("now") != group_name and group_name in (fb.get("all") or []):
                        orig_fallback_now = fb.get("now")
                        try:
                            self._clash_req("PUT", f"/proxies/{urllib.parse.quote(fallback_group, safe='')}", body={"name": group_name}, timeout=4)
                        except Exception:
                            orig_fallback_now = None

                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
                enc_grp = urllib.parse.quote(group_name, safe="")

                for idx, node_name in enumerate(targets):
                    if self._speedtest_stop.is_set():
                        break

                    # Switch group to target node if not already active
                    need_switch = (idx > 0) or (node_name != orig_group_now)
                    if need_switch:
                        try:
                            self._clash_req("PUT", f"/proxies/{enc_grp}", body={"name": node_name}, timeout=5)
                            switched_group = True
                            time.sleep(0.18)
                        except Exception as e:
                            err_rec = {
                                "node": node_name,
                                "ok": False,
                                "avg_bps": 0.0,
                                "peak_bps": 0.0,
                                "ttfb_ms": 0,
                                "bytes": 0,
                                "duration_sec": 0.0,
                                "source": source_key,
                                "source_label": src_cfg["label"],
                                "tested_at": time.strftime("%H:%M:%S"),
                                "ts": int(time.time()),
                                "samples": [],
                                "error": f"切换节点失败: {e}",
                            }
                            with self._lock:
                                self.node_speedtests[node_name] = err_rec
                                self._speedtest_job["results"].append(err_rec)
                                self._speedtest_job["completed"] = idx + 1
                            continue

                    with self._lock:
                        self._speedtest_job.update(
                            {
                                "current_node": node_name,
                                "restore_node": orig_group_now if (orig_group_now and node_name != orig_group_now) else "",
                                "elapsed_sec": 0.0,
                                "progress_pct": 2,
                                "bytes": 0,
                                "current_bps": 0.0,
                                "avg_bps": 0.0,
                                "peak_bps": 0.0,
                                "ttfb_ms": 0,
                                "samples": [],
                                "error": "",
                            }
                        )

                    t_req = time.monotonic()
                    total_bytes = 0
                    ttfb_ms = 0
                    peak_bps = 0.0
                    avg_bps = 0.0
                    elapsed = 0.0
                    samples = []
                    err_msg = ""

                    try:
                        req = urllib.request.Request(
                            url,
                            headers={
                                "User-Agent": "curl/8.5.0",
                                "Cache-Control": "no-cache",
                            },
                        )
                        with opener.open(req, timeout=8) as resp:
                            t_dl_start = time.monotonic()
                            ttfb_ms = int(round((t_dl_start - t_req) * 1000))
                            win_t = t_dl_start
                            win_bytes = 0

                            with self._lock:
                                self._speedtest_job["ttfb_ms"] = ttfb_ms

                            while not self._speedtest_stop.is_set():
                                chunk = resp.read(65536)
                                if not chunk:
                                    break
                                clen = len(chunk)
                                total_bytes += clen
                                win_bytes += clen
                                now_m = time.monotonic()
                                dt_win = now_m - win_t
                                dt_all = max(0.05, now_m - t_dl_start)

                                if dt_win >= 0.30:
                                    cur_bps = win_bytes / dt_win
                                    avg_bps = total_bytes / dt_all
                                    if cur_bps > peak_bps:
                                        peak_bps = cur_bps
                                    elapsed = round(dt_all, 2)
                                    pct = min(100, int(max(dt_all / duration_sec, total_bytes / max_bytes) * 100))
                                    samples.append({"t": round(dt_all, 1), "bps": round(cur_bps, 1)})
                                    if len(samples) > 40:
                                        samples = samples[-40:]
                                    with self._lock:
                                        self._speedtest_job.update(
                                            {
                                                "elapsed_sec": elapsed,
                                                "progress_pct": pct,
                                                "bytes": total_bytes,
                                                "current_bps": round(cur_bps, 1),
                                                "avg_bps": round(avg_bps, 1),
                                                "peak_bps": round(peak_bps, 1),
                                                "samples": list(samples),
                                            }
                                        )
                                    win_t = now_m
                                    win_bytes = 0

                                if dt_all >= duration_sec or total_bytes >= max_bytes:
                                    break

                            # Final tail flush
                            now_end = time.monotonic()
                            dt_all = max(0.05, now_end - t_dl_start)
                            elapsed = round(dt_all, 2)
                            avg_bps = total_bytes / dt_all if total_bytes > 0 else 0.0
                            if win_bytes > 0 and (now_end - win_t) >= 0.12:
                                tail_bps = win_bytes / (now_end - win_t)
                                if tail_bps > peak_bps:
                                    peak_bps = tail_bps
                                samples.append({"t": round(dt_all, 1), "bps": round(tail_bps, 1)})
                            if peak_bps < avg_bps:
                                peak_bps = avg_bps
                    except Exception as e:
                        err_msg = str(e)[:120]

                    ok_res = (total_bytes > 65536) and (not err_msg or total_bytes > 524288)
                    rec = {
                        "node": node_name,
                        "ok": ok_res,
                        "avg_bps": round(avg_bps, 1),
                        "peak_bps": round(peak_bps, 1),
                        "ttfb_ms": ttfb_ms,
                        "bytes": total_bytes,
                        "duration_sec": elapsed,
                        "source": source_key,
                        "source_label": src_cfg["label"],
                        "tested_at": time.strftime("%H:%M:%S"),
                        "ts": int(time.time()),
                        "samples": samples[-36:],
                        "error": "" if ok_res else (err_msg or "下载超时或无数据"),
                    }
                    with self._lock:
                        # Only overwrite saved node speedtest if not cancelled before getting meaningful bytes
                        if not (self._speedtest_stop.is_set() and total_bytes < 262144):
                            self.node_speedtests[node_name] = rec
                        self._speedtest_job["results"].append(rec)
                        self._speedtest_job["completed"] = idx + 1
                        self._speedtest_job.update(
                            {
                                "elapsed_sec": elapsed,
                                "progress_pct": 100 if not self._speedtest_stop.is_set() else self._speedtest_job["progress_pct"],
                                "bytes": total_bytes,
                                "avg_bps": rec["avg_bps"],
                                "peak_bps": rec["peak_bps"],
                                "samples": list(samples[-36:]),
                                "error": rec["error"],
                            }
                        )
                    self._save_state()
            finally:
                # Always restore original Clash routing immediately
                if switched_group and orig_group_now:
                    try:
                        self._clash_req("PUT", f"/proxies/{urllib.parse.quote(group_name, safe='')}", body={"name": orig_group_now}, timeout=5)
                    except Exception:
                        pass
                if orig_fallback_now:
                    try:
                        self._clash_req("PUT", f"/proxies/{urllib.parse.quote(fallback_group, safe='')}", body={"name": orig_fallback_now}, timeout=5)
                    except Exception:
                        pass
                self.refresh_clash_proxies()
                with self._lock:
                    self._speedtest_job["running"] = False
                    self._speedtest_job["cancelled"] = self._speedtest_stop.is_set()
                    self._speedtest_job["finished_at"] = time.strftime("%H:%M:%S")
                self._save_state()

    # ================= VPS PROBE RECEIVER =================
    def verify_probe_token(self, token):
        return bool(token and self.probe_token and hmac.compare_digest(str(token), self.probe_token))

    def ingest_probe(self, payload):
        agent_id = str(payload.get("agent_id") or payload.get("hostname") or "").strip()[:64]
        if not agent_id:
            return {"ok": False, "msg": "missing agent_id"}
        now = time.time()
        with self._lock:
            p = self.vps_probes.get(agent_id)
            if p is None:
                p = {
                    "agent_id": agent_id,
                    "label": str(payload.get("label") or agent_id)[:64],
                    "quota_gb": 1000,
                    "reset_day": 1,
                    "billing_period": _billing_period_key(1),
                    "month_rx_bytes": 0,
                    "month_tx_bytes": 0,
                    "last_raw_rx": None,
                    "last_raw_tx": None,
                    "history": collections.deque(maxlen=48),
                }
                self.vps_probes[agent_id] = p

            # Billing month rollover check
            cur_period = _billing_period_key(p.get("reset_day", 1))
            if p.get("billing_period") != cur_period:
                p["billing_period"] = cur_period
                p["month_rx_bytes"] = 0
                p["month_tx_bytes"] = 0

            # Accumulate reboot-safe monthly traffic delta
            raw_rx = int(payload.get("net_rx_total") or 0)
            raw_tx = int(payload.get("net_tx_total") or 0)
            if p.get("last_raw_rx") is not None and raw_rx >= p["last_raw_rx"]:
                p["month_rx_bytes"] += raw_rx - p["last_raw_rx"]
            if p.get("last_raw_tx") is not None and raw_tx >= p["last_raw_tx"]:
                p["month_tx_bytes"] += raw_tx - p["last_raw_tx"]
            p["last_raw_rx"] = raw_rx
            p["last_raw_tx"] = raw_tx

            # Update latest snapshot
            for k in (
                "hostname", "os", "uptime_sec", "cpu_model", "cpu_cores", "cpu_pct",
                "load", "mem_total", "mem_used", "mem_pct",
                "disk_total", "disk_used", "disk_pct", "net_rx_bps", "net_tx_bps",
            ):
                if k in payload:
                    p[k] = payload[k]
            if payload.get("label"):
                p["label"] = str(payload["label"])[:64]
            p["last_seen"] = now
            p["last_seen_str"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
            p["history"].append(
                {
                    "t": time.strftime("%H:%M:%S", time.localtime(now)),
                    "cpu": float(payload.get("cpu_pct") or 0),
                    "mem": float(payload.get("mem_pct") or 0),
                    "rx": float(payload.get("net_rx_bps") or 0),
                    "tx": float(payload.get("net_tx_bps") or 0),
                }
            )
            should_save = (now - self._last_save_ts) > 30
        if should_save:
            self._save_state()
        return {"ok": True}

    def bind_probe(self, node_name, agent_id):
        with self._lock:
            if not agent_id:
                self.node_bindings.pop(node_name, None)
            else:
                self.node_bindings[node_name] = str(agent_id)
        self._save_state()
        return {"ok": True, "bindings": dict(self.node_bindings)}

    def update_probe_meta(self, agent_id, label=None, quota_gb=None, reset_day=None):
        with self._lock:
            p = self.vps_probes.get(agent_id)
            if not p:
                return {"ok": False, "msg": "探针不存在"}
            if label is not None and str(label).strip():
                p["label"] = str(label).strip()[:64]
            if quota_gb is not None:
                p["quota_gb"] = max(0, float(quota_gb))
            if reset_day is not None:
                p["reset_day"] = max(1, min(28, int(reset_day)))
        self._save_state()
        return {"ok": True}

    def delete_probe(self, agent_id):
        with self._lock:
            self.vps_probes.pop(agent_id, None)
            self.pull_targets.pop(agent_id, None)
            for k in [n for n, aid in self.node_bindings.items() if aid == agent_id]:
                self.node_bindings.pop(k, None)
        self._save_state()
        return {"ok": True}

    # ================= PULL-MODE VPS PROBE (FOR IPv4-ONLY VPS) =================
    def _normalize_pull_url(self, host_or_url, port=19529):
        raw = str(host_or_url or "").strip()
        if not raw:
            return ""
        if not raw.startswith(("http://", "https://")):
            raw = "http://" + raw
        u = urllib.parse.urlsplit(raw)
        host = u.hostname or ""
        if not host:
            return ""
        p = u.port or max(1, min(65535, int(port or 19529)))
        host_fmt = f"[{host}]" if ":" in host else host
        path = u.path if u.path and u.path != "/" else "/metrics"
        return f"{u.scheme}://{host_fmt}:{p}{path}"

    def _poll_pull_target(self, target):
        aid = target["agent_id"]
        url = target["url"]
        tok = target.get("token") or self.probe_token
        use_proxy = bool(target.get("use_proxy"))
        try:
            if use_proxy:
                px = f"http://127.0.0.1:{self._mixed_port or 7890}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
            else:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Accept": "application/json",
                    "User-Agent": "nas-hub-puller/1.5",
                },
            )
            with opener.open(req, timeout=6) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            if not isinstance(payload, dict):
                raise RuntimeError("返回格式无效")
            payload["agent_id"] = aid
            if target.get("label"):
                payload["label"] = target["label"]
            self.ingest_probe(payload)
            with self._lock:
                if aid in self.pull_targets:
                    self.pull_targets[aid]["last_error"] = ""
            return True, ""
        except Exception as e:
            err = str(e)[:120]
            with self._lock:
                if aid in self.pull_targets:
                    self.pull_targets[aid]["last_error"] = err
            return False, err

    def _pull_loop(self):
        time.sleep(2)
        while True:
            with self._lock:
                targets = [dict(t) for t in self.pull_targets.values() if t.get("enabled", True)]
            if targets:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(targets))) as ex:
                    list(ex.map(self._poll_pull_target, targets))
            time.sleep(5)

    def add_pull_probe(self, agent_id, label, host_or_url, port=19529, use_proxy=False, quota_gb=1000, reset_day=1):
        safe_id = "".join(c for c in str(agent_id or "").strip() if c.isalnum() or c in "-_.")[:48]
        if not safe_id:
            return {"ok": False, "msg": "请填写有效的探针 ID（英文/数字）"}
        url = self._normalize_pull_url(host_or_url, port=port)
        if not url:
            return {"ok": False, "msg": "请填写有效的 VPS IP 或域名"}
        safe_label = (str(label or "").strip() or safe_id)[:64]

        target = {
            "agent_id": safe_id,
            "label": safe_label,
            "url": url,
            "token": self.probe_token,
            "use_proxy": bool(use_proxy),
            "enabled": True,
            "last_error": "",
        }
        with self._lock:
            self.pull_targets[safe_id] = target
            p = self.vps_probes.get(safe_id)
            if p is None:
                p = {
                    "agent_id": safe_id,
                    "label": safe_label,
                    "quota_gb": max(0.0, float(quota_gb or 0)),
                    "reset_day": max(1, min(28, int(reset_day or 1))),
                    "billing_period": _billing_period_key(reset_day or 1),
                    "month_rx_bytes": 0,
                    "month_tx_bytes": 0,
                    "last_raw_rx": None,
                    "last_raw_tx": None,
                    "history": collections.deque(maxlen=48),
                }
                self.vps_probes[safe_id] = p
            else:
                p["label"] = safe_label
                p["quota_gb"] = max(0.0, float(quota_gb or 0))
                p["reset_day"] = max(1, min(28, int(reset_day or 1)))
        self._save_state()

        ok, err = self._poll_pull_target(target)
        if ok:
            self._save_state()
            return {"ok": True, "connected": True, "msg": f"已接入并成功拉取「{safe_label}」({url})"}
        return {
            "ok": True,
            "connected": False,
            "msg": f"已保存探针「{safe_label}」，但首次连接 {url} 失败：{err}（请确认 VPS 探针已启动且端口已放行）",
        }

    def build_pull_install_cmd(self, agent_id="de-vps", label="", port=19529):
        safe_id = "".join(c for c in (agent_id or "de-vps") if c.isalnum() or c in "-_.")[:48] or "de-vps"
        safe_label = (label or safe_id).replace('"', "").replace("'", "").replace("\n", "")[:48]
        p = max(1024, min(65535, int(port or 19529)))
        b64 = base64.b64encode(VPS_PULL_AGENT_SCRIPT.encode("utf-8")).decode("ascii")
        cmd = (
            f"mkdir -p /opt/nas-hub-probe && "
            f"echo '{b64}' | base64 -d > /opt/nas-hub-probe/pull_agent.py && "
            f"chmod 755 /opt/nas-hub-probe/pull_agent.py && "
            f"cat <<'EOF' > /etc/systemd/system/nas-hub-probe-pull.service\n"
            f"[Unit]\nDescription=NAS Hub VPS Pull Probe\nAfter=network-online.target\nWants=network-online.target\n\n"
            f"[Service]\nType=simple\n"
            f"Environment=PROBE_PORT={p}\n"
            f"Environment=PROBE_TOKEN={self.probe_token}\n"
            f"Environment=AGENT_ID={safe_id}\n"
            f"Environment=AGENT_LABEL={safe_label}\n"
            f"ExecStart=/usr/bin/python3 /opt/nas-hub-probe/pull_agent.py\n"
            f"Restart=always\nRestartSec=5\n\n"
            f"[Install]\nWantedBy=multi-user.target\nEOF\n"
            f"systemctl daemon-reload && systemctl enable --now nas-hub-probe-pull && systemctl restart nas-hub-probe-pull && "
            f"(command -v ufw >/dev/null 2>&1 && ufw status | grep -qi active && ufw allow {p}/tcp || true) && "
            f"sleep 1 && curl -fsS -H 'Authorization: Bearer {self.probe_token}' http://127.0.0.1:{p}/metrics | head -c 180 && "
            f"echo '' && echo '[nas-hub-probe] 安装成功！监听端口 {p}，现在回到 NAS Hub 填入本机 IP 即可接入。'"
        )
        uninstall = (
            "systemctl disable --now nas-hub-probe-pull 2>/dev/null || true; "
            "rm -f /etc/systemd/system/nas-hub-probe-pull.service /opt/nas-hub-probe/pull_agent.py && "
            "systemctl daemon-reload"
        )
        return cmd, uninstall

    # ================= CLASH / MIHOMO SUBSCRIPTION MANAGER =================
    def _shellcrash_cfg_path(self):
        return os.path.join(self.shellcrash_dir, "configs", "ShellCrash.cfg")

    def _shellcrash_yamls_cfg(self):
        return os.path.join(self.shellcrash_dir, "yamls", "config.yaml")

    def _shellcrash_live_cfg(self):
        return os.path.join(self.shellcrash_tmp, "config.yaml")

    def _shellcrash_core_bin(self):
        return os.path.join(self.shellcrash_tmp, "CrashCore")

    def _shellcrash_providers_dir(self):
        return os.path.join(self.shellcrash_dir, "providers")

    def _read_shellcrash_https_url(self):
        p = self._shellcrash_cfg_path()
        if not os.path.exists(p):
            return ""
        try:
            for ln in open(p, "r", encoding="utf-8", errors="replace"):
                m = re.match(r"^\s*Https=['\"]?([^'\"\r\n]+)['\"]?\s*$", ln)
                if m and m.group(1).startswith(("http://", "https://")):
                    return m.group(1).strip()
        except Exception:
            pass
        return ""

    def _write_shellcrash_https_url(self, url):
        p = self._shellcrash_cfg_path()
        if not os.path.exists(p):
            return
        try:
            lines = open(p, "r", encoding="utf-8", errors="replace").readlines()
            found = False
            out = []
            for ln in lines:
                if re.match(r"^\s*Https=", ln):
                    out.append(f"Https='{url}'\n")
                    found = True
                else:
                    out.append(ln)
            if not found:
                out.append(f"Https='{url}'\n")
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(out)
            os.chmod(tmp, 0o644)
            os.replace(tmp, p)
        except Exception:
            pass

    def _extract_runtime_header(self):
        """Extract ShellCrash runtime header (ports/tproxy/dns/sniffer/hosts) from live config."""
        live = self._shellcrash_live_cfg()
        if os.path.exists(live):
            try:
                lines = open(live, "r", encoding="utf-8", errors="replace").readlines()
                hdr = []
                for ln in lines:
                    if re.match(r"^(proxies|proxy-providers|proxy-groups|rules|rule-providers|sub-rules)\s*:", ln):
                        break
                    hdr.append(ln)
                if hdr:
                    text = "".join(hdr)
                    try:
                        with open(self.header_yaml_file, "w", encoding="utf-8") as f:
                            f.write(text)
                    except Exception:
                        pass
                    return text
            except Exception:
                pass
        if os.path.exists(self.header_yaml_file):
            return open(self.header_yaml_file, "r", encoding="utf-8", errors="replace").read()
        return "mixed-port: 7890\nallow-lan: true\nmode: Rule\nexternal-controller: :9999\n"

    def _init_subscriptions_and_base(self):
        try:
            os.makedirs(self.backup_dir, exist_ok=True)
            # Capture initial ShellCrash runtime header
            self._extract_runtime_header()
            # Capture pristine base YAML if not yet saved
            yamls_cfg = self._shellcrash_yamls_cfg()
            if not os.path.exists(self.base_yaml_file) and os.path.exists(yamls_cfg):
                shutil.copy2(yamls_cfg, self.base_yaml_file)
            # Seed existing ShellCrash subscription URL if subscriptions list is empty
            if not self.subscriptions:
                cur_url = self._read_shellcrash_https_url()
                if cur_url:
                    self.subscriptions.append(
                        {
                            "id": "main",
                            "name": "主配置订阅 (ShellCrash)",
                            "url": cur_url,
                            "mode": "replace",
                            "enabled": True,
                            "fetch_mode": "auto",
                            "node_count": 0,
                            "userinfo": {},
                            "updated_at": "",
                            "last_error": "",
                            "size_bytes": os.path.getsize(yamls_cfg) if os.path.exists(yamls_cfg) else 0,
                            "is_builtin_main": True,
                        }
                    )
                    self._save_state()
        except Exception:
            pass

    @staticmethod
    def _split_yaml_sections(text):
        """Split YAML text into ordered [(top_key_or_None, lines)] preserving exact formatting."""
        sections = []
        cur_key = None
        cur_lines = []
        for ln in text.splitlines(keepends=True):
            m = re.match(r"^([A-Za-z0-9_-]+)\s*:", ln)
            if m and not ln.startswith((" ", "\t", "#", "-")):
                if cur_lines:
                    sections.append((cur_key, cur_lines))
                cur_key = m.group(1)
                cur_lines = [ln]
            else:
                cur_lines.append(ln)
        if cur_lines:
            sections.append((cur_key, cur_lines))
        return sections

    @staticmethod
    def _parse_userinfo_header(hdr_val):
        info = {}
        if not hdr_val:
            return info
        for part in str(hdr_val).split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                k = k.strip().lower()
                v = v.strip()
                if k in ("upload", "download", "total", "expire"):
                    try:
                        info[k] = int(float(v))
                    except Exception:
                        pass
        return info

    def _fetch_sub_url(self, url, fetch_mode="auto"):
        url = (url or "").strip()
        if not url.startswith(("http://", "https://")):
            raise RuntimeError("订阅链接必须以 http:// 或 https:// 开头")

        def _do(use_proxy):
            if use_proxy:
                px = f"http://127.0.0.1:{self._mixed_port or 7890}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
            else:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "clash.meta/mihomo",
                    "Accept": "*/*",
                },
            )
            with opener.open(req, timeout=18) as r:
                raw = r.read(10 * 1024 * 1024)
                ui_hdr = r.headers.get("Subscription-Userinfo") or r.headers.get("subscription-userinfo") or ""
                return raw, self._parse_userinfo_header(ui_hdr)

        if fetch_mode == "proxy":
            raw, userinfo = _do(True)
        elif fetch_mode == "direct":
            raw, userinfo = _do(False)
        else:
            try:
                raw, userinfo = _do(False)
            except Exception as e1:
                if self._clash_online:
                    try:
                        raw, userinfo = _do(True)
                    except Exception as e2:
                        raise RuntimeError(f"直连失败({e1})，经代理也失败({e2})")
                else:
                    raise RuntimeError(f"拉取失败: {e1}")

        text = raw.decode("utf-8", "replace").lstrip("\ufeff")
        low = text[:400].lower()
        if len(text.strip()) < 20:
            raise RuntimeError("订阅返回内容为空或过短")
        if "<html" in low or "<!doctype html" in low:
            raise RuntimeError("订阅链接返回了 HTML 网页而非 Clash/节点订阅，请检查链接是否有效或需要登录")
        return text, userinfo

    @staticmethod
    def _ensure_nas_direct_rule(rules_lines):
        nas_domain = os.environ.get("NAS_DOMAIN", "").strip()
        if not nas_domain:
            return rules_lines
        joined = "".join(rules_lines)
        if nas_domain in joined:
            return rules_lines
        out = [rules_lines[0]]
        out.append(f"  - DOMAIN-SUFFIX,{nas_domain},DIRECT\n")
        out.extend(rules_lines[1:])
        return out

    @staticmethod
    def _ensure_cn_rule_provider(sections):
        for idx, (k, lns) in enumerate(sections):
            if k == "rule-providers":
                if not any(re.match(r"^\s+cn\s*:", ln) for ln in lns):
                    lns = list(lns)
                    if lns and not lns[-1].endswith("\n"):
                        lns[-1] += "\n"
                    lns.append(CN_RULE_PROVIDER_LINE + "\n")
                    sections[idx] = (k, lns)
                return sections
        sections.append(("rule-providers", ["rule-providers:\n", CN_RULE_PROVIDER_LINE + "\n"]))
        return sections

    @staticmethod
    def _inject_use_into_proxy_groups(pg_lines, provider_ids):
        """Inject `use: [sub_xxx]` into appropriate selector/url-test proxy groups without PyYAML."""
        if not provider_ids or len(pg_lines) < 2:
            return pg_lines

        header = pg_lines[0]
        body = pg_lines[1:]

        # Split body into individual group blocks starting with `  - ` or `- `
        groups = []
        cur = []
        item_re = re.compile(r"^(\s*)-\s+(.*)$")
        first_indent = None
        for ln in body:
            m = item_re.match(ln)
            if m:
                ind = len(m.group(1))
                if first_indent is None:
                    first_indent = ind
                if ind == first_indent:
                    if cur:
                        groups.append(cur)
                    cur = [ln]
                    continue
            if cur:
                cur.append(ln)
            else:
                groups.append([ln])
        if cur:
            groups.append(cur)

        skip_words = ("直连", "DIRECT", "REJECT", "拦截", "广告", "漏网", "AI 专用", "AI专用", "GlobalMedia", "国内")
        prefer_words = ("节点选择", "自动选择", "手动", "选择", "代理", "Proxy", "Select", "Auto", "Fallback")

        # Determine which groups should receive `use:`
        eligible_idx = []
        preferred_idx = []
        for gi, glns in enumerate(groups):
            blk = "".join(glns)
            nm = re.search(r"name\s*:\s*['\"]?([^'\"\r\n]+)['\"]?", blk)
            tp = re.search(r"type\s*:\s*['\"]?([a-zA-Z0-9_-]+)['\"]?", blk)
            if not nm or not tp:
                continue
            gname = nm.group(1).strip()
            gtype = tp.group(1).strip().lower()
            if gtype not in ("select", "url-test", "fallback", "load-balance"):
                continue
            if any(sw.lower() in gname.lower() for sw in skip_words):
                continue
            eligible_idx.append(gi)
            if any(pw.lower() in gname.lower() for pw in prefer_words):
                preferred_idx.append(gi)

        target_indices = preferred_idx if preferred_idx else eligible_idx[:2]
        if not target_indices:
            return pg_lines

        for gi in target_indices:
            glns = list(groups[gi])
            # Determine key indentation (e.g. `  type:` -> 2 spaces, `    type:` -> 4 spaces)
            key_indent = "  "
            for ln in glns[1:]:
                km = re.match(r"^(\s+)[A-Za-z0-9_-]+\s*:", ln)
                if km:
                    key_indent = km.group(1)
                    break

            # Remove any existing `sub_` entries inside `use:` if re-composing
            has_use = False
            new_glns = []
            i = 0
            while i < len(glns):
                ln = glns[i]
                um = re.match(r"^(\s*)use\s*:\s*(.*)$", ln)
                if um and um.group(1) == key_indent:
                    has_use = True
                    rest = um.group(2).strip()
                    if rest.startswith("[") and rest.endswith("]"):
                        existing = [x.strip().strip("'\"") for x in rest[1:-1].split(",") if x.strip()]
                        merged = [x for x in existing if not x.startswith("sub_")] + list(provider_ids)
                        new_glns.append(f"{key_indent}use: [{', '.join(merged)}]\n")
                        i += 1
                        continue
                    # Block-style `use:` list
                    new_glns.append(ln if ln.endswith("\n") else ln + "\n")
                    i += 1
                    existing = []
                    while i < len(glns) and re.match(rf"^{re.escape(key_indent)}\s*-\s+", glns[i]):
                        val = re.sub(r"^\s*-\s+", "", glns[i]).strip().strip("'\"")
                        if val and not val.startswith("sub_"):
                            existing.append(val)
                            new_glns.append(glns[i])
                        i += 1
                    for pid in provider_ids:
                        if pid not in existing:
                            new_glns.append(f"{key_indent}  - {pid}\n")
                    continue
                new_glns.append(ln)
                i += 1

            if not has_use:
                if new_glns and not new_glns[-1].endswith("\n"):
                    new_glns[-1] += "\n"
                new_glns.append(f"{key_indent}use:\n")
                for pid in provider_ids:
                    new_glns.append(f"{key_indent}  - {pid}\n")
            groups[gi] = new_glns

        out = [header]
        for glns in groups:
            out.extend(glns)
        return out

    def _compose_yaml_from_base(self, base_text):
        """Compose base YAML + all enabled overlay subscriptions as Mihomo file proxy-providers."""
        sections = self._split_yaml_sections(base_text)
        with self._lock:
            overlays = [
                dict(s)
                for s in self.subscriptions
                if s.get("mode") == "overlay" and s.get("enabled", True)
            ]

        active_pids = []
        provider_blocks = []
        for s in overlays:
            pid = f"sub_{s['id']}"
            fpath = os.path.join(self._shellcrash_providers_dir(), f"{pid}.yaml")
            if os.path.exists(fpath) and os.path.getsize(fpath) > 0:
                active_pids.append(pid)
                provider_blocks.append(
                    f"  {pid}:\n"
                    f"    type: file\n"
                    f"    path: ./providers/{pid}.yaml\n"
                    f"    health-check:\n"
                    f"      enable: true\n"
                    f"      url: http://www.gstatic.com/generate_204\n"
                    f"      interval: 300\n"
                )

        if active_pids:
            # Merge or add proxy-providers section
            pp_idx = next((i for i, (k, _) in enumerate(sections) if k == "proxy-providers"), None)
            if pp_idx is not None:
                lns = list(sections[pp_idx][1])
                if lns and not lns[-1].endswith("\n"):
                    lns[-1] += "\n"
                lns.extend(provider_blocks)
                sections[pp_idx] = ("proxy-providers", lns)
            else:
                # Insert right before proxy-groups if present
                pg_idx = next((i for i, (k, _) in enumerate(sections) if k == "proxy-groups"), len(sections))
                sections.insert(pg_idx, ("proxy-providers", ["proxy-providers:\n"] + provider_blocks))

            # Inject `use: [sub_...]` into proxy-groups
            pg_idx = next((i for i, (k, _) in enumerate(sections) if k == "proxy-groups"), None)
            if pg_idx is not None:
                sections[pg_idx] = ("proxy-groups", self._inject_use_into_proxy_groups(sections[pg_idx][1], active_pids))

        # Ensure NAS DDNS direct rule
        r_idx = next((i for i, (k, _) in enumerate(sections) if k == "rules"), None)
        if r_idx is not None:
            sections[r_idx] = ("rules", self._ensure_nas_direct_rule(sections[r_idx][1]))

        return "".join("".join(lns) for _, lns in sections)

    def _build_live_yaml(self, composed_yaml):
        """Combine ShellCrash runtime header + payload sections + cn rule-provider."""
        hdr = self._extract_runtime_header()
        if hdr and not hdr.endswith("\n"):
            hdr += "\n"
        sections = self._split_yaml_sections(composed_yaml)
        payload_secs = [(k, lns) for k, lns in sections if k in PAYLOAD_YAML_SECTIONS]
        payload_secs = self._ensure_cn_rule_provider(payload_secs)
        parts = [hdr]
        for _, lns in payload_secs:
            blk = "".join(lns)
            if blk and not blk.endswith("\n"):
                blk += "\n"
            parts.append(blk)
        return "".join(parts)

    def _test_clash_yaml(self, yaml_text):
        core = self._shellcrash_core_bin()
        if not os.path.exists(core):
            return True, "未找到 CrashCore 二进制，跳过预检"
        test_path = os.path.join(self.shellcrash_tmp, ".config.yaml.test")
        try:
            with open(test_path, "w", encoding="utf-8") as f:
                f.write(yaml_text)
            os.chmod(test_path, 0o644)
            cp = subprocess.run(
                [core, "-t", "-d", self.shellcrash_dir, "-f", test_path],
                capture_output=True,
                text=True,
                timeout=15,
            )
            out = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
            if cp.returncode == 0:
                return True, "校验通过"
            err_lines = [ln for ln in out.splitlines() if "error" in ln.lower() or "failed" in ln.lower()]
            msg = " | ".join(err_lines[-3:]) if err_lines else out[-220:]
            return False, msg or "配置语法校验失败"
        except Exception as e:
            return False, f"预检执行异常: {e}"
        finally:
            try:
                if os.path.exists(test_path):
                    os.remove(test_path)
            except Exception:
                pass

    def _backup_current_configs(self):
        os.makedirs(self.backup_dir, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        bdir = os.path.join(self.backup_dir, ts)
        os.makedirs(bdir, exist_ok=True)
        for src, name in (
            (self._shellcrash_yamls_cfg(), "yamls_config.yaml"),
            (self._shellcrash_live_cfg(), "live_config.yaml"),
            (self.base_yaml_file, "clash_base.yaml"),
        ):
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(bdir, name))
        # Prune old backups, keep latest 10
        entries = sorted(
            [e for e in os.listdir(self.backup_dir) if os.path.isdir(os.path.join(self.backup_dir, e))],
            reverse=True,
        )
        for old in entries[10:]:
            shutil.rmtree(os.path.join(self.backup_dir, old), ignore_errors=True)
        return bdir

    def _list_backups(self):
        if not os.path.isdir(self.backup_dir):
            return []
        return sorted(
            [e for e in os.listdir(self.backup_dir) if os.path.isdir(os.path.join(self.backup_dir, e))],
            reverse=True,
        )

    def _hot_reload_clash(self):
        etc_cfg = os.path.join(self.shellcrash_dir, "config.yaml")
        live_cfg = self._shellcrash_live_cfg()
        if os.path.exists(etc_cfg):
            self._clash_req("PUT", "/configs?force=true", body={"path": etc_cfg}, timeout=12)
        else:
            payload = open(live_cfg, "r", encoding="utf-8", errors="replace").read()
            self._clash_req("PUT", "/configs?force=true", body={"path": "", "payload": payload}, timeout=12)
        time.sleep(0.4)
        self.refresh_clash_proxies()
        self._refresh_provider_counts()

    def _refresh_provider_counts(self):
        try:
            _, res = self._clash_req("GET", "/providers/proxies", timeout=4)
            provs = res.get("providers") or {}
            with self._lock:
                for s in self.subscriptions:
                    if s.get("mode") == "overlay":
                        pinfo = provs.get(f"sub_{s['id']}")
                        if pinfo and isinstance(pinfo.get("proxies"), list):
                            s["node_count"] = len(pinfo["proxies"])
                    elif s.get("mode") == "replace":
                        s["node_count"] = len(self._nodes)
        except Exception:
            pass

    def _apply_composed_and_reload(self, base_text, update_https_url=None):
        """Compose, validate with CrashCore -t, backup, write atomically, and hot-reload."""
        composed = self._compose_yaml_from_base(base_text)
        live_yaml = self._build_live_yaml(composed)

        ok_test, test_msg = self._test_clash_yaml(live_yaml)
        if not ok_test:
            return False, f"Mihomo 配置预检失败（未修改运行配置）：{test_msg}"

        bdir = self._backup_current_configs()
        yamls_cfg = self._shellcrash_yamls_cfg()
        live_cfg = self._shellcrash_live_cfg()

        try:
            for target_p, content in (
                (self.base_yaml_file, base_text),
                (yamls_cfg, composed),
                (live_cfg, live_yaml),
            ):
                os.makedirs(os.path.dirname(target_p), exist_ok=True)
                tmp = target_p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(content)
                os.chmod(tmp, 0o644)
                os.replace(tmp, target_p)
            if update_https_url:
                self._write_shellcrash_https_url(update_https_url)
            self._hot_reload_clash()
            return True, f"配置校验并热重载成功，当前共 {len(self._nodes)} 个可用节点"
        except Exception as e:
            # Automatic rollback on hot-reload failure!
            try:
                for bname, dst in (
                    ("clash_base.yaml", self.base_yaml_file),
                    ("yamls_config.yaml", yamls_cfg),
                    ("live_config.yaml", live_cfg),
                ):
                    bsrc = os.path.join(bdir, bname)
                    if os.path.exists(bsrc):
                        shutil.copy2(bsrc, dst)
                        os.chmod(dst, 0o644)
                self._hot_reload_clash()
            except Exception:
                pass
            return False, f"热重载失败（已自动回滚旧配置）：{e}"

    def add_subscription(self, name, url, mode="overlay", fetch_mode="auto"):
        url = (url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "msg": "请输入有效的 http:// 或 https:// 订阅链接"}
        mode = "replace" if mode == "replace" else "overlay"
        fetch_mode = fetch_mode if fetch_mode in ("auto", "direct", "proxy") else "auto"
        safe_name = (str(name or "").strip() or urllib.parse.urlsplit(url).hostname or "新订阅")[:48]
        sub_id = secrets.token_hex(4)

        with self._sub_lock:
            try:
                text, userinfo = self._fetch_sub_url(url, fetch_mode=fetch_mode)
            except Exception as e:
                return {"ok": False, "msg": str(e)}

            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            if mode == "replace":
                secs = dict(self._split_yaml_sections(text))
                if "proxies" not in secs and "proxy-providers" not in secs:
                    return {
                        "ok": False,
                        "msg": "该链接不含 proxies / proxy-providers（可能是纯节点/Base64订阅），请切换为「叠加节点池」模式导入，可原生解析并保留当前规则！",
                    }
                entry = {
                    "id": sub_id,
                    "name": safe_name,
                    "url": url,
                    "mode": "replace",
                    "enabled": True,
                    "fetch_mode": fetch_mode,
                    "node_count": 0,
                    "userinfo": userinfo,
                    "updated_at": now_str,
                    "last_error": "",
                    "size_bytes": len(text.encode("utf-8")),
                }
                ok, msg = self._apply_composed_and_reload(text, update_https_url=url)
                if not ok:
                    return {"ok": False, "msg": msg}
                with self._lock:
                    for old in self.subscriptions:
                        if old.get("mode") == "replace":
                            old["enabled"] = False
                    entry["node_count"] = len(self._nodes)
                    self.subscriptions.insert(0, entry)
                self._save_state()
                return {"ok": True, "msg": f"主配置「{safe_name}」已生效：{msg}", "sub": entry}

            # Overlay mode: write provider file, compose & test with CrashCore -t
            os.makedirs(self._shellcrash_providers_dir(), exist_ok=True)
            prov_path = os.path.join(self._shellcrash_providers_dir(), f"sub_{sub_id}.yaml")
            with open(prov_path, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(prov_path, 0o644)

            entry = {
                "id": sub_id,
                "name": safe_name,
                "url": url,
                "mode": "overlay",
                "enabled": True,
                "fetch_mode": fetch_mode,
                "node_count": 0,
                "userinfo": userinfo,
                "updated_at": now_str,
                "last_error": "",
                "size_bytes": len(text.encode("utf-8")),
            }
            with self._lock:
                self.subscriptions.append(entry)

            base_text = open(self.base_yaml_file, "r", encoding="utf-8", errors="replace").read()
            ok, msg = self._apply_composed_and_reload(base_text)
            if not ok:
                with self._lock:
                    self.subscriptions = [s for s in self.subscriptions if s["id"] != sub_id]
                try:
                    os.remove(prov_path)
                except Exception:
                    pass
                return {"ok": False, "msg": msg}

            self._save_state()
            return {"ok": True, "msg": f"订阅「{safe_name}」已叠加生效（新增 {entry.get('node_count', 0)} 个节点）", "sub": entry}

    def update_subscription(self, sub_id=None):
        with self._sub_lock:
            with self._lock:
                targets = (
                    [s for s in self.subscriptions if s["id"] == sub_id]
                    if sub_id
                    else [s for s in self.subscriptions if s.get("enabled", True)]
                )
            if not targets:
                return {"ok": False, "msg": "未找到可更新的订阅"}

            updated = 0
            errors = []
            new_base_text = None
            new_https_url = None
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")

            for s in targets:
                try:
                    text, userinfo = self._fetch_sub_url(s["url"], fetch_mode=s.get("fetch_mode", "auto"))
                    if s.get("mode") == "replace":
                        secs = dict(self._split_yaml_sections(text))
                        if "proxies" not in secs and "proxy-providers" not in secs:
                            raise RuntimeError("返回内容不含 proxies/proxy-providers")
                        new_base_text = text
                        new_https_url = s["url"]
                        with self._lock:
                            for other in self.subscriptions:
                                if other.get("mode") == "replace":
                                    other["enabled"] = (other["id"] == s["id"])
                    else:
                        os.makedirs(self._shellcrash_providers_dir(), exist_ok=True)
                        prov_path = os.path.join(self._shellcrash_providers_dir(), f"sub_{s['id']}.yaml")
                        with open(prov_path, "w", encoding="utf-8") as f:
                            f.write(text)
                        os.chmod(prov_path, 0o644)
                    with self._lock:
                        s["userinfo"] = userinfo or s.get("userinfo") or {}
                        s["updated_at"] = now_str
                        s["last_error"] = ""
                        s["size_bytes"] = len(text.encode("utf-8"))
                    updated += 1
                except Exception as e:
                    with self._lock:
                        s["last_error"] = str(e)[:120]
                    errors.append(f"{s['name']}: {e}")

            if updated == 0:
                self._save_state()
                return {"ok": False, "msg": "更新失败：" + "；".join(errors)}

            base_text = (
                new_base_text
                if new_base_text is not None
                else open(self.base_yaml_file, "r", encoding="utf-8", errors="replace").read()
            )
            ok, msg = self._apply_composed_and_reload(base_text, update_https_url=new_https_url)
            self._save_state()
            if not ok:
                return {"ok": False, "msg": msg}
            err_tail = f"（部分失败：{'; '.join(errors)}）" if errors else ""
            return {"ok": True, "msg": f"已更新 {updated} 个订阅并热重载，当前共 {len(self._nodes)} 个节点{err_tail}"}

    def toggle_subscription(self, sub_id):
        with self._sub_lock:
            with self._lock:
                s = next((x for x in self.subscriptions if x["id"] == sub_id), None)
            if not s:
                return {"ok": False, "msg": "订阅不存在"}
            if s.get("mode") == "replace":
                return self.update_subscription(sub_id=sub_id)
            prev = bool(s.get("enabled", True))
            with self._lock:
                s["enabled"] = not prev
            base_text = open(self.base_yaml_file, "r", encoding="utf-8", errors="replace").read()
            ok, msg = self._apply_composed_and_reload(base_text)
            if not ok:
                with self._lock:
                    s["enabled"] = prev
                return {"ok": False, "msg": msg}
            self._save_state()
            return {"ok": True, "msg": f"已{'启用' if not prev else '停用'}「{s['name']}」并热重载"}

    def delete_subscription(self, sub_id):
        with self._sub_lock:
            with self._lock:
                s = next((x for x in self.subscriptions if x["id"] == sub_id), None)
            if not s:
                return {"ok": False, "msg": "订阅不存在"}
            was_active_overlay = (s.get("mode") == "overlay" and s.get("enabled", True))
            with self._lock:
                self.subscriptions = [x for x in self.subscriptions if x["id"] != sub_id]
            prov_path = os.path.join(self._shellcrash_providers_dir(), f"sub_{sub_id}.yaml")
            if os.path.exists(prov_path):
                try:
                    os.remove(prov_path)
                except Exception:
                    pass
            if was_active_overlay and os.path.exists(self.base_yaml_file):
                base_text = open(self.base_yaml_file, "r", encoding="utf-8", errors="replace").read()
                ok, msg = self._apply_composed_and_reload(base_text)
                self._save_state()
                return {"ok": ok, "msg": f"已删除「{s['name']}」：" + msg}
            self._save_state()
            return {"ok": True, "msg": f"已删除订阅「{s['name']}」"}

    def rollback_config(self):
        with self._sub_lock:
            bks = self._list_backups()
            if not bks:
                return {"ok": False, "msg": "暂无可回滚的历史备份"}
            latest = os.path.join(self.backup_dir, bks[0])
            try:
                for bname, dst in (
                    ("clash_base.yaml", self.base_yaml_file),
                    ("yamls_config.yaml", self._shellcrash_yamls_cfg()),
                    ("live_config.yaml", self._shellcrash_live_cfg()),
                ):
                    bsrc = os.path.join(latest, bname)
                    if os.path.exists(bsrc):
                        shutil.copy2(bsrc, dst)
                        os.chmod(dst, 0o644)
                self._hot_reload_clash()
                return {"ok": True, "msg": f"已回滚至备份 {bks[0]} 并热重载，当前 {len(self._nodes)} 个节点"}
            except Exception as e:
                return {"ok": False, "msg": f"回滚失败: {e}"}

    def update_config(self, cfg):
        with self._lock:
            if "test_url" in cfg and str(cfg["test_url"]).startswith(("http://", "https://")):
                self.config["test_url"] = str(cfg["test_url"]).strip()
            if "probe_interval_sec" in cfg:
                self.config["probe_interval_sec"] = max(0, min(3600, int(cfg["probe_interval_sec"])))
            if "green_ms" in cfg:
                self.config["green_ms"] = max(30, min(1000, int(cfg["green_ms"])))
            if "yellow_ms" in cfg:
                self.config["yellow_ms"] = max(self.config["green_ms"] + 50, min(3000, int(cfg["yellow_ms"])))
            if "default_group" in cfg and cfg["default_group"]:
                self.config["default_group"] = str(cfg["default_group"])
        self._save_state()
        return {"ok": True, "config": dict(self.config)}

    def build_install_script(self, hub_base, agent_id="vps-1", label=""):
        hub_base = hub_base.rstrip("/")
        safe_id = "".join(c for c in (agent_id or "vps-1") if c.isalnum() or c in "-_.")[:48] or "vps-1"
        safe_label = (label or safe_id).replace('"', "").replace("'", "").replace("\n", "")[:48]
        agent_url = f"{hub_base}/api/vpn/probe/agent.py?token={self.probe_token}"
        push_url = f"{hub_base}/api/vpn/probe/push"
        return f"""#!/bin/bash
set -e
echo "[nas-hub-probe] 安装轻量 VPS 探针 (ID={safe_id})..."
mkdir -p /opt/nas-hub-probe
curl -fsSL "{agent_url}" -o /opt/nas-hub-probe/agent.py
chmod 755 /opt/nas-hub-probe/agent.py

cat <<'EOF' > /etc/systemd/system/nas-hub-probe.service
[Unit]
Description=NAS Hub Lightweight VPS Probe
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Environment=HUB_PUSH_URL={push_url}
Environment=HUB_TOKEN={self.probe_token}
Environment=AGENT_ID={safe_id}
Environment=AGENT_LABEL={safe_label}
Environment=PUSH_INTERVAL=5
ExecStart=/usr/bin/python3 /opt/nas-hub-probe/agent.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now nas-hub-probe
systemctl restart nas-hub-probe
sleep 1
systemctl --no-pager status nas-hub-probe | head -n 12
echo "[nas-hub-probe] 安装完成！几秒后即可在 NAS Hub VPN 页面看到实时数据。"
"""

    def _classify_lamp(self, ms, ok):
        if not ok or ms <= 0:
            return "red"
        if ms <= self.config.get("green_ms", 200):
            return "green"
        if ms <= self.config.get("yellow_ms", 450):
            return "yellow"
        return "red"

    def _serialize_probe(self, p, now):
        last_seen = float(p.get("last_seen") or 0)
        online = (now - last_seen) < 25
        month_total = int(p.get("month_rx_bytes") or 0) + int(p.get("month_tx_bytes") or 0)
        quota_gb = float(p.get("quota_gb") or 0)
        quota_pct = round((month_total / (quota_gb * 1024**3)) * 100, 1) if quota_gb > 0 else 0.0
        pt = self.pull_targets.get(p["agent_id"])
        return {
            "agent_id": p["agent_id"],
            "label": p.get("label") or p["agent_id"],
            "mode": "pull" if pt else "push",
            "pull_url": pt.get("url", "") if pt else "",
            "pull_use_proxy": bool(pt.get("use_proxy")) if pt else False,
            "pull_error": pt.get("last_error", "") if pt else "",
            "online": online,
            "last_seen_sec": int(now - last_seen) if last_seen else None,
            "last_seen_str": p.get("last_seen_str") or "",
            "hostname": p.get("hostname") or "",
            "os": p.get("os") or "",
            "uptime_sec": p.get("uptime_sec") or 0,
            "cpu_model": p.get("cpu_model") or "",
            "cpu_cores": p.get("cpu_cores") or 0,
            "cpu_pct": p.get("cpu_pct") or 0.0,
            "load": p.get("load") or [0, 0, 0],
            "mem_total": p.get("mem_total") or 0,
            "mem_used": p.get("mem_used") or 0,
            "mem_pct": p.get("mem_pct") or 0.0,
            "disk_total": p.get("disk_total") or 0,
            "disk_used": p.get("disk_used") or 0,
            "disk_pct": p.get("disk_pct") or 0.0,
            "net_rx_bps": p.get("net_rx_bps") or 0.0,
            "net_tx_bps": p.get("net_tx_bps") or 0.0,
            "month_rx_bytes": int(p.get("month_rx_bytes") or 0),
            "month_tx_bytes": int(p.get("month_tx_bytes") or 0),
            "month_total_bytes": month_total,
            "quota_gb": quota_gb,
            "quota_pct": min(100.0, quota_pct),
            "reset_day": int(p.get("reset_day") or 1),
            "billing_period": p.get("billing_period") or "",
            "history": list(p.get("history") or [])[-36:],
        }

    def get_status(self):
        now = time.time()
        with self._lock:
            probes_map = {aid: self._serialize_probe(p, now) for aid, p in self.vps_probes.items()}
            per_node_conn = self._conn_stats.get("per_node") or {}
            default_grp = next((g for g in self._groups if g["name"] == self.config.get("default_group")), None)
            if not default_grp and self._groups:
                default_grp = self._groups[0]
            active_node_name = default_grp["now"] if default_grp else ""

            nodes_list = []
            for name, nd in self._nodes.items():
                hist = list(self.node_history.get(name) or [])
                if hist:
                    latest = hist[-1]
                    ms, ok = int(latest.get("ms") or 0), bool(latest.get("ok"))
                    lamp = self._classify_lamp(ms, ok)
                    valid_ms = [p["ms"] for p in hist if p.get("ok") and p.get("ms", 0) > 0]
                    avg_ms = round(sum(valid_ms) / len(valid_ms)) if valid_ms else 0
                    min_ms = min(valid_ms) if valid_ms else 0
                    max_ms = max(valid_ms) if valid_ms else 0
                    avail_pct = round(len(valid_ms) / len(hist) * 100, 1)
                else:
                    ms = nd.get("clash_last_delay") or 0
                    ok = ms > 0
                    lamp = self._classify_lamp(ms, ok) if ms > 0 else "unknown"
                    avg_ms = min_ms = max_ms = ms
                    avail_pct = 100.0 if ok else 0.0

                bound_aid = self.node_bindings.get(name)
                bound_probe = probes_map.get(bound_aid) if bound_aid else None
                nc = per_node_conn.get(name) or {"conns": 0, "rx_bps": 0.0, "tx_bps": 0.0, "dl_bytes": 0, "ul_bytes": 0}
                nodes_list.append(
                    {
                        "name": name,
                        "type": nd["type"],
                        "udp": nd["udp"],
                        "is_active": name == active_node_name,
                        "ms": ms,
                        "ok": ok,
                        "lamp": lamp,
                        "avg_ms": avg_ms,
                        "min_ms": min_ms,
                        "max_ms": max_ms,
                        "avail_pct": avail_pct,
                        "history": hist[-36:],
                        "conns": nc["conns"],
                        "rx_bps": nc["rx_bps"],
                        "tx_bps": nc["tx_bps"],
                        "speedtest": self.node_speedtests.get(name),
                        "bound_probe_id": bound_aid or "",
                        "probe": bound_probe,
                    }
                )

            # Sort active node first, then by lowest valid latency
            nodes_list.sort(key=lambda x: (not x["is_active"], not x["ok"], x["ms"] or 99999, x["name"]))
            probes_list = list(probes_map.values())
            online_probes = sum(1 for p in probes_list if p["online"])

            active_node_obj = next((x for x in nodes_list if x["name"] == active_node_name), nodes_list[0] if nodes_list else None)
            st_job = dict(self._speedtest_job)
            st_job["samples"] = list(self._speedtest_job.get("samples") or [])
            st_job["results"] = list(self._speedtest_job.get("results") or [])
            return {
                "ok": True,
                "online": self._clash_online,
                "version": self._clash_version,
                "mode": self._clash_mode,
                "mixed_port": self._mixed_port,
                "active_group": default_grp["name"] if default_grp else "",
                "active_node": active_node_obj,
                "groups": list(self._groups),
                "nodes": nodes_list,
                "proc": dict(self._proc_stats),
                "speedtest": st_job,
                "speedtest_sources": {k: v["label"] for k, v in SPEEDTEST_SOURCES.items()},
                "traffic": {
                    "active_conns": self._conn_stats["active_conns"],
                    "download_total": self._conn_stats["download_total"],
                    "upload_total": self._conn_stats["upload_total"],
                    "rx_bps": self._conn_stats["rx_bps"],
                    "tx_bps": self._conn_stats["tx_bps"],
                    "history": list(self._traffic_history),
                    "top_connections": self._conn_stats["top_connections"],
                },
                "probes": probes_list,
                "probes_online": online_probes,
                "probes_total": len(probes_list),
                "probe_token": self.probe_token,
                "subscriptions": list(self.subscriptions),
                "backup_count": len(self._list_backups()),
                "config": dict(self.config),
            }

    def get_brief(self):
        st = self.get_status()
        an = st.get("active_node") or {}
        return {
            "ok": st["online"],
            "version": st["version"],
            "active_node": an.get("name") or "",
            "active_ms": an.get("ms") or 0,
            "active_lamp": an.get("lamp") or "unknown",
            "nodes_count": len(st["nodes"]),
            "rx_bps": st["traffic"]["rx_bps"],
            "tx_bps": st["traffic"]["tx_bps"],
            "active_conns": st["traffic"]["active_conns"],
            "probes_online": st["probes_online"],
            "probes_total": st["probes_total"],
        }
