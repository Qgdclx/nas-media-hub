#!/usr/bin/env python3
"""Lightweight Linux host hardware telemetry sampler (/proc & /sys, zero deps)."""
import collections
import glob
import os
import shutil
import threading
import time

IGNORE_IFACE_PREFIXES = ("lo", "docker", "br-", "veth", "wg-", "tun", "tap", "virbr", "tailscale")


def _read_cpu_times():
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            parts = f.readline().split()
        if not parts or parts[0] != "cpu":
            return 0, 0
        vals = [int(x) for x in parts[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        return total, idle
    except Exception:
        return 0, 0


def _read_net_bytes():
    rx_total = 0
    tx_total = 0
    active_ifaces = []
    try:
        with open("/proc/net/dev", "r", encoding="utf-8") as f:
            lines = f.readlines()[2:]
        for ln in lines:
            if ":" not in ln:
                continue
            name, rest = ln.split(":", 1)
            name = name.strip()
            if any(name.startswith(p) for p in IGNORE_IFACE_PREFIXES):
                continue
            cols = rest.split()
            if len(cols) >= 9:
                rx = int(cols[0])
                tx = int(cols[8])
                rx_total += rx
                tx_total += tx
                if rx > 0 or tx > 0:
                    active_ifaces.append(name)
    except Exception:
        pass
    return rx_total, tx_total, active_ifaces


def _read_cpu_model():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for ln in f:
                if ln.lower().startswith("model name"):
                    raw = ln.split(":", 1)[1].strip()
                    # Clean verbose trademarks for compact display
                    for s in ("(R)", "(TM)", "CPU ", "  "):
                        raw = raw.replace(s, " ")
                    return " ".join(raw.split())
    except Exception:
        pass
    return "Linux Host"


def _read_cpu_temp():
    # Prefer x86_pkg_temp or coretemp
    try:
        for p in sorted(glob.glob("/sys/class/thermal/thermal_zone*/temp")):
            t_type_path = os.path.join(os.path.dirname(p), "type")
            t_type = open(t_type_path, "r", encoding="utf-8").read().strip() if os.path.exists(t_type_path) else ""
            if "pkg" in t_type.lower() or "cpu" in t_type.lower():
                val = int(open(p, "r", encoding="utf-8").read().strip())
                return round(val / 1000.0, 1)
    except Exception:
        pass
    try:
        for p in sorted(glob.glob("/sys/class/hwmon/hwmon*/name")):
            name = open(p, "r", encoding="utf-8").read().strip().lower()
            if "coretemp" in name or "k10temp" in name or "zenpower" in name:
                tp = os.path.join(os.path.dirname(p), "temp1_input")
                if os.path.exists(tp):
                    val = int(open(tp, "r", encoding="utf-8").read().strip())
                    return round(val / 1000.0, 1)
    except Exception:
        pass
    return None


def _read_meminfo():
    mem = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for ln in f:
                if ":" not in ln:
                    continue
                k, v = ln.split(":", 1)
                parts = v.strip().split()
                if parts and parts[0].isdigit():
                    mem[k] = int(parts[0]) * 1024  # bytes
    except Exception:
        pass
    total = mem.get("MemTotal", 0)
    avail = mem.get("MemAvailable", mem.get("MemFree", 0))
    used = max(0, total - avail)
    pct = round((used / total) * 100, 1) if total > 0 else 0.0
    return {
        "total_bytes": total,
        "used_bytes": used,
        "avail_bytes": avail,
        "cached_bytes": mem.get("Cached", 0),
        "percent": pct,
    }


def _read_loadavg():
    try:
        parts = open("/proc/loadavg", "r", encoding="utf-8").read().split()
        return [float(parts[0]), float(parts[1]), float(parts[2])]
    except Exception:
        return [0.0, 0.0, 0.0]


def _read_uptime():
    try:
        return int(float(open("/proc/uptime", "r", encoding="utf-8").read().split()[0]))
    except Exception:
        return 0


class SystemMonitor:
    def __init__(self, disk_path="/media", interval=2.0, history_len=30):
        self.disk_path = disk_path
        self.interval = interval
        self.cpu_model = _read_cpu_model()
        self.cpu_cores = os.cpu_count() or 1
        self._lock = threading.Lock()
        self._cpu_pct = 0.0
        self._rx_bps = 0.0
        self._tx_bps = 0.0
        self._ifaces = []
        self._history = collections.deque(maxlen=history_len)
        self._prev_cpu = _read_cpu_times()
        self._prev_net = _read_net_bytes()[:2]
        self._prev_ts = time.monotonic()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _sample_once(self):
        now_m = time.monotonic()
        dt = max(0.2, now_m - self._prev_ts)
        cur_cpu = _read_cpu_times()
        cur_rx, cur_tx, ifaces = _read_net_bytes()

        d_total = cur_cpu[0] - self._prev_cpu[0]
        d_idle = cur_cpu[1] - self._prev_cpu[1]
        cpu_pct = round(max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0)), 1) if d_total > 0 else 0.0

        rx_bps = max(0.0, (cur_rx - self._prev_net[0]) / dt)
        tx_bps = max(0.0, (cur_tx - self._prev_net[1]) / dt)

        self._prev_cpu = cur_cpu
        self._prev_net = (cur_rx, cur_tx)
        self._prev_ts = now_m

        point = {
            "t": time.strftime("%H:%M:%S"),
            "cpu": cpu_pct,
            "rx": round(rx_bps, 1),
            "tx": round(tx_bps, 1),
        }
        with self._lock:
            self._cpu_pct = cpu_pct
            self._rx_bps = round(rx_bps, 1)
            self._tx_bps = round(tx_bps, 1)
            self._ifaces = ifaces
            self._history.append(point)

    def _loop(self):
        while True:
            time.sleep(self.interval)
            try:
                self._sample_once()
            except Exception:
                pass

    def snapshot(self):
        disk = {"path": self.disk_path, "total_bytes": 0, "used_bytes": 0, "free_bytes": 0, "percent": 0.0}
        try:
            st = shutil.disk_usage(self.disk_path)
            disk = {
                "path": self.disk_path,
                "total_bytes": st.total,
                "used_bytes": st.used,
                "free_bytes": st.free,
                "percent": round((st.used / st.total) * 100, 1) if st.total > 0 else 0.0,
            }
        except Exception:
            pass

        with self._lock:
            cpu_pct = self._cpu_pct
            rx_bps = self._rx_bps
            tx_bps = self._tx_bps
            ifaces = list(self._ifaces)
            history = list(self._history)

        return {
            "ts": int(time.time()),
            "uptime_sec": _read_uptime(),
            "cpu": {
                "model": self.cpu_model,
                "cores": self.cpu_cores,
                "percent": cpu_pct,
                "load": _read_loadavg(),
                "temp_c": _read_cpu_temp(),
            },
            "memory": _read_meminfo(),
            "network": {
                "rx_bps": rx_bps,
                "tx_bps": tx_bps,
                "ifaces": ifaces,
            },
            "disk": disk,
            "history": history,
        }
