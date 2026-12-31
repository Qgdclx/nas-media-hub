#!/usr/bin/env python3
"""Media library indexer & smart duplicate checker for CMS transfer."""
import base64
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".ts", ".m2ts", ".m4v", ".iso", ".strm"}

# Common noise words / site tags that look like codes but are not media IDs
CODE_BLOCKLIST_PREFIX = {
    "HHD", "AVFAN", "AV4CH", "MP", "X", "H", "HDR", "DTS", "AAC", "AC", "AV", "HEVC", "AVC",
    "WEB", "BLU", "HD", "FHD", "UHD", "FPS", "BIT", "DVD", "ISO", "MKV", "WMV", "AVI", "MOV",
    "HTTP", "HTTPS", "WWW", "COM", "NET", "ORG", "VIP", "LTX", "THZ", "SIS", "BT", "ED2K",
    "SHA", "MD", "UTF", "WIN", "MAC", "IOS", "CN", "JP", "EN", "CH", "SUB", "RAW", "REMUX",
}
CODE_BLOCKLIST_FULL = {
    "HHD-800", "98T-LA", "H264", "H265", "X264", "X265", "MP4", "HDR-10", "DTS-51", "AC-3",
    "AV-1", "WEB-DL", "BLU-RAY", "1080-P", "2160-P", "720-P", "480-P",
}

SITE_PREFIX_RE = re.compile(
    r"(?:https?://)?(?:www\.)?[a-z0-9\-]{2,24}\.(?:com|net|org|la|cc|tv|me|xyz|top|vip|club|pw|to|in|io|cn|jp)@",
    re.IGNORECASE,
)
FC2_RE = re.compile(r"(?<![A-Za-z0-9])FC2[\s._-]*(?:PPV[\s._-]*)?(\d{5,8})(?![0-9])", re.IGNORECASE)
# e.g. 259LUXU-1234, 300MIUM-123
NUM_PREFIX_CODE_RE = re.compile(r"(?<![A-Za-z0-9])(\d{2,3}[A-Za-z]{2,6})[\s_-]+(\d{2,5})(?:[A-Za-z])?(?![0-9])")
# e.g. T28-645, S2M-012
ALPHA_NUM_HYPHEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]\d{2}|[A-Za-z]\d[A-Za-z])[\s_-]+(\d{2,5})(?:[A-Za-z])?(?![0-9])")
# e.g. MIMK-105, DLDSS-561, IBW-518z, HR-011, OMHD-026
STD_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,6})[\s_-]+(\d{2,5})(?:[zZcC])?(?![0-9])")
# Unhyphenated conservative: e.g. mimk105, dldss561
COMPACT_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{3,5})(\d{3,4})(?![A-Za-z0-9])")

MAGNET_RE = re.compile(r"magnet:\?[^\s\"'<>]+", re.IGNORECASE)
BTIH_RE = re.compile(r"xt=urn:btih:([A-Za-z0-9]{32,40})", re.IGNORECASE)
ED2K_RE = re.compile(r"ed2k://\|file\|[^|\r\n]+\|\d+\|[A-Fa-f0-9]{32}\|[^\s\"'<>]*", re.IGNORECASE)
SHARE115_RE = re.compile(
    r"https?://(?:[\w\-]+\.)?(?:115\.com|115cdn\.com|anxia\.com)/s/([A-Za-z0-9]+)([^\s\"'<>]*)",
    re.IGNORECASE,
)
ALIYUN_RE = re.compile(
    r"https?://(?:www\.)?(?:alipan\.com|aliyundrive\.com)/s/([A-Za-z0-9]+)([^\s\"'<>]*)",
    re.IGNORECASE,
)
PWD_INLINE_RE = re.compile(r"(?:访问码|提取码|密码|password|pwd|code)\s*[:：=#]?\s*([A-Za-z0-9]{4})", re.IGNORECASE)


def _strip_noise(text):
    s = urllib.parse.unquote(text or "")
    s = SITE_PREFIX_RE.sub(" ", s)
    return s


def _normalize_code_num(prefix, num_str):
    p = prefix.upper()
    # Normalize 00105 -> 105 when >=4 digits with leading zeros (keep at least 3 digits)
    n = num_str
    while len(n) > 3 and n.startswith("0"):
        n = n[1:]
    return f"{p}-{n}"


def extract_codes(text):
    """Extract normalized media IDs/codes (番号) from filename, title, or link."""
    if not text:
        return []
    s = _strip_noise(text)
    codes = []
    seen = set()

    def add(code):
        c = code.upper()
        if c in CODE_BLOCKLIST_FULL or c in seen:
            return
        seen.add(c)
        codes.append(c)

    for m in FC2_RE.finditer(s):
        add(f"FC2-PPV-{m.group(1)}")

    for m in NUM_PREFIX_CODE_RE.finditer(s):
        p, n = m.group(1).upper(), m.group(2)
        if p not in CODE_BLOCKLIST_PREFIX:
            add(_normalize_code_num(p, n))

    for m in ALPHA_NUM_HYPHEN_RE.finditer(s):
        p, n = m.group(1).upper(), m.group(2)
        if p not in CODE_BLOCKLIST_PREFIX:
            add(_normalize_code_num(p, n))

    for m in STD_CODE_RE.finditer(s):
        p, n = m.group(1).upper(), m.group(2)
        if p in CODE_BLOCKLIST_PREFIX or p == "FC":
            continue
        # Skip season/episode patterns like S01-E02 or years like 2024-01
        if len(p) == 2 and p in ("EP", "CD", "PT", "CH", "NO") and len(n) <= 2:
            continue
        add(_normalize_code_num(p, n))

    # Only try compact unhyphenated codes if nothing matched yet (reduces false positives on normal text)
    if not codes:
        for m in COMPACT_CODE_RE.finditer(s):
            p, n = m.group(1).upper(), m.group(2)
            if p in CODE_BLOCKLIST_PREFIX:
                continue
            # Filter obvious years or resolutions
            if n in ("1080", "2160", "4320", "0720", "0480", "2020", "2021", "2022", "2023", "2024", "2025", "2026"):
                continue
            add(_normalize_code_num(p, n))

    return codes


def detect_tags(name):
    s = (name or "").upper()
    tags = []
    if re.search(r"[-_.\s]C(?:\b|[.\-_])|中字|中文|SUB", s):
        tags.append("中字")
    if re.search(r"[-_.\s]U(?:\b|[.\-_])|破解|无码|RESTORED|UNCENSORED|LTX|UMR|UC\b", s):
        tags.append("破解/无码")
    if re.search(r"4K|2160P|UHD", s):
        tags.append("4K")
    return tags


def normalize_title(text):
    """Normalize a filename or title for non-code fuzzy matching."""
    s = _strip_noise(text)
    s = os.path.splitext(s)[0]
    s = re.sub(r"\[[^\]]*\]|\([^\)]*\)|【[^】]*】", " ", s)
    s = re.sub(
        r"\b(1080p|2160p|720p|4k|uhd|fhd|hd|x264|x265|h264|h265|hevc|avc|web-dl|webrip|bluray|bdrip|remux|aac|dts|restored|wm|ltx|uncensored|mp4|mkv|avi|m4v)\b",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"[\s._\-@|/+]+", " ", s).strip().lower()
    return s


def btih_to_hex(raw):
    raw = (raw or "").strip()
    if len(raw) == 40 and re.fullmatch(r"[0-9a-fA-F]{40}", raw):
        return raw.upper()
    if len(raw) == 32:
        try:
            return base64.b32decode(raw.upper()).hex().upper()
        except Exception:
            return raw.upper()
    return raw.upper()


def fetch_115_share_snap(share_code, receive_code="", timeout=4):
    """Best-effort public 115 share file listing preview (zero credentials needed)."""
    if not share_code:
        return None
    params = {"share_code": share_code, "offset": "0", "limit": "50"}
    if receive_code:
        params["receive_code"] = receive_code
    url = "https://webapi.115.com/share/snap?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0.0.0 Safari/537.36",
            "Referer": f"https://115.com/s/{share_code}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if not isinstance(data, dict) or not data.get("state"):
            return {"ok": False, "error": data.get("error") or "无法公开预览文件列表"}
        items = (data.get("data") or {}).get("list") or []
        files = []
        for it in items:
            files.append(
                {
                    "name": it.get("n") or "",
                    "size": int(it.get("s") or 0),
                    "sha1": (it.get("sha") or "").upper(),
                    "is_dir": not bool(it.get("fid")),
                }
            )
        shareinfo = (data.get("data") or {}).get("shareinfo") or {}
        return {
            "ok": True,
            "title": shareinfo.get("share_title") or "",
            "count": int((data.get("data") or {}).get("count") or len(files)),
            "files": files,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


class MediaLibraryIndex:
    def __init__(self, cms_db_path, media_dir):
        self.cms_db_path = cms_db_path
        self.media_dir = media_dir
        self._lock = threading.RLock()
        self.last_refresh = 0.0
        self.stats = {"cloud_videos": 0, "local_strms": 0, "share_history": 0, "indexed_codes": 0}
        self.by_code = {}
        self.by_sha1 = {}
        self.by_pickcode = {}
        self.by_norm_title = {}
        self.all_videos = []
        self.share_by_btih = {}
        self.share_by_ed2k_hash = {}
        self.share_by_115_code = {}
        self.share_by_code = {}
        self.all_shares = []

    def ensure_fresh(self, max_age=120):
        if time.time() - self.last_refresh > max_age:
            self.refresh()

    def refresh(self):
        t0 = time.monotonic()
        by_code = {}
        by_sha1 = {}
        by_pickcode = {}
        by_norm_title = {}
        all_videos = []
        seen_paths = set()

        share_by_btih = {}
        share_by_ed2k_hash = {}
        share_by_115_code = {}
        share_by_code = {}
        all_shares = []

        def add_video_rec(rec):
            all_videos.append(rec)
            for c in rec["codes"]:
                by_code.setdefault(c, []).append(rec)
            if rec.get("sha1"):
                by_sha1.setdefault(rec["sha1"], []).append(rec)
            if rec.get("pick_code"):
                by_pickcode[rec["pick_code"]] = {
                    "name": rec["name"],
                    "path": rec["path"],
                    "size": rec["size"],
                    "codes": rec["codes"],
                }
            nt = rec.get("norm_title")
            if nt and len(nt) >= 4:
                by_norm_title.setdefault(nt, []).append(rec)

        cloud_count = 0
        share_count = 0
        if self.cms_db_path and os.path.exists(self.cms_db_path):
            conn = None
            try:
                uri = f"file:{self.cms_db_path}?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=5)
                cur = conn.cursor()
                # Load cloud_data (STRM + video files + pickcode mapping)
                cur.execute(
                    "SELECT name, full_y_path, local_path, local_name, pick_code, sha1, size, action, suffix "
                    "FROM cloud_data WHERE is_dir=0"
                )
                for name, ypath, lpath, lname, pick_code, sha1, size, action, suffix in cur.fetchall():
                    if pick_code:
                        by_pickcode[pick_code] = {
                            "name": name or lname or "",
                            "path": ypath or lpath or "",
                            "size": int(size or 0),
                            "codes": extract_codes(f"{name or ''} {ypath or ''}"),
                        }
                    ext = ("." + (suffix or "").lower().lstrip(".")) if suffix else os.path.splitext(name or "")[1].lower()
                    if action == "STRM" or ext in VIDEO_EXTS:
                        cloud_count += 1
                        full_path = ypath or os.path.join(lpath or "", lname or name or "")
                        # Also extract codes from parent folder name in case filename is generic
                        parent = os.path.basename(os.path.dirname(full_path)) if full_path else ""
                        codes = extract_codes(f"{name or ''} {parent}")
                        rec = {
                            "source": "cms_cloud",
                            "name": name or lname or "",
                            "path": full_path,
                            "local_path": os.path.join(lpath or "", lname or "") if lpath else "",
                            "size": int(size or 0),
                            "pick_code": pick_code or "",
                            "sha1": (sha1 or "").upper(),
                            "codes": codes,
                            "tags": detect_tags(f"{name or ''} {parent}"),
                            "norm_title": normalize_title(name or parent),
                        }
                        add_video_rec(rec)
                        if rec["local_path"]:
                            seen_paths.add(rec["local_path"])

                # Load share_down history
                cur.execute(
                    "SELECT id, type, share_id, share_pwd, share_name, status, remark, create_time "
                    "FROM share_down ORDER BY id DESC"
                )
                for sid, stype, share_id, share_pwd, share_name, st, remark, ctime in cur.fetchall():
                    share_count += 1
                    raw_id = share_id or ""
                    decoded_name = urllib.parse.unquote(share_name or "")
                    code_src = decoded_name
                    if not code_src:
                        if raw_id.lower().startswith("ed2k://"):
                            ep = raw_id.split("|")
                            if len(ep) >= 3:
                                code_src = urllib.parse.unquote(ep[2])
                        elif raw_id.lower().startswith("magnet:"):
                            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw_id).query)
                            if qs.get("dn"):
                                code_src = urllib.parse.unquote(qs["dn"][0])
                    codes = extract_codes(code_src)
                    srec = {
                        "id": sid,
                        "type": stype or "",
                        "share_id": raw_id,
                        "share_pwd": share_pwd or "",
                        "share_name": decoded_name,
                        "status": st,
                        "remark": remark or "",
                        "create_time": str(ctime or "")[:19],
                        "codes": codes,
                    }
                    all_shares.append(srec)
                    for c in codes:
                        share_by_code.setdefault(c, []).append(srec)
                    if stype == "magnet" or raw_id.lower().startswith("magnet:"):
                        m = BTIH_RE.search(raw_id)
                        if m:
                            h = btih_to_hex(m.group(1))
                            share_by_btih.setdefault(h, []).append(srec)
                    elif stype == "ed2k" or raw_id.lower().startswith("ed2k://"):
                        parts = raw_id.split("|")
                        if len(parts) >= 5 and len(parts[4]) == 32:
                            share_by_ed2k_hash.setdefault(parts[4].upper(), []).append(srec)
                    else:
                        m115 = SHARE115_RE.search(raw_id)
                        if m115:
                            share_by_115_code.setdefault(m115.group(1), []).append(srec)
                        elif stype == "share_115" and raw_id:
                            share_by_115_code.setdefault(raw_id.strip(), []).append(srec)
            except Exception as e:
                print(f"[dedup] sqlite index warn: {e}", flush=True)
            finally:
                if conn:
                    conn.close()

        # Walk local /media for any .strm or local video files not in CMS DB
        local_strm_count = 0
        if self.media_dir and os.path.isdir(self.media_dir):
            try:
                for root, dirs, files in os.walk(self.media_dir):
                    # Skip CMS config dir if mounted inside /media
                    dirs[:] = [d for d in dirs if d not in ("cms", "@eaDir", ".Trash")]
                    for fn in files:
                        ext = os.path.splitext(fn)[1].lower()
                        if ext not in VIDEO_EXTS:
                            continue
                        if ext == ".strm":
                            local_strm_count += 1
                        rel_path = "/" + os.path.relpath(os.path.join(root, fn), self.media_dir).replace("\\", "/")
                        cms_style_local = "/media" + rel_path
                        if cms_style_local in seen_paths:
                            continue
                        parent = os.path.basename(root)
                        codes = extract_codes(f"{fn} {parent}")
                        rec = {
                            "source": "local_media",
                            "name": fn,
                            "path": rel_path,
                            "local_path": cms_style_local,
                            "size": 0,
                            "pick_code": "",
                            "sha1": "",
                            "codes": codes,
                            "tags": detect_tags(f"{fn} {parent}"),
                            "norm_title": normalize_title(fn),
                        }
                        add_video_rec(rec)
            except Exception as e:
                print(f"[dedup] local walk warn: {e}", flush=True)

        with self._lock:
            self.by_code = by_code
            self.by_sha1 = by_sha1
            self.by_pickcode = by_pickcode
            self.by_norm_title = by_norm_title
            self.all_videos = all_videos
            self.share_by_btih = share_by_btih
            self.share_by_ed2k_hash = share_by_ed2k_hash
            self.share_by_115_code = share_by_115_code
            self.share_by_code = share_by_code
            self.all_shares = all_shares
            self.last_refresh = time.time()
            self.stats = {
                "cloud_videos": cloud_count,
                "local_strms": local_strm_count,
                "total_indexed_videos": len(all_videos),
                "share_history": share_count,
                "indexed_codes": len(by_code),
                "pickcode_map": len(by_pickcode),
                "refresh_ms": round((time.monotonic() - t0) * 1000, 1),
                "last_refresh": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.last_refresh)),
            }
        return self.stats

    def lookup_pickcode(self, code):
        if not code:
            return None
        with self._lock:
            return self.by_pickcode.get(code)

    def check_code_status(self, text):
        """Fast lookup of whether a media code (e.g. from Tissue ranking/search) already exists."""
        self.ensure_fresh()
        codes = extract_codes(text)
        lib = []
        hist = []
        seen_l = set()
        seen_h = set()
        with self._lock:
            for c in codes:
                for rec in self.by_code.get(c, []):
                    k = (rec["path"], rec["name"])
                    if k not in seen_l:
                        seen_l.add(k)
                        lib.append({"name": rec["name"], "path": rec["path"], "size": rec["size"], "tags": rec["tags"]})
                for sr in self.share_by_code.get(c, []):
                    if sr["id"] not in seen_h:
                        seen_h.add(sr["id"])
                        hist.append({"id": sr["id"], "type": sr["type"], "create_time": sr["create_time"], "status": sr["status"]})
        return {
            "codes": codes,
            "in_library": len(lib) > 0,
            "in_history": len(hist) > 0,
            "lib_matches": lib[:3],
            "hist_matches": hist[:2],
        }

    def parse_input(self, raw_text, global_hint=""):
        """Parse pasted multi-line links with intelligent title/code pairing."""
        lines = [ln.strip() for ln in (raw_text or "").splitlines()]
        items = []
        pending_hint = ""

        for ln in lines:
            if not ln:
                pending_hint = ""
                continue

            found_links = []
            # Find all links in this line
            for pat, ltype in (
                (MAGNET_RE, "magnet"),
                (ED2K_RE, "ed2k"),
                (SHARE115_RE, "share_115"),
                (ALIYUN_RE, "share_aliyun"),
            ):
                for m in pat.finditer(ln):
                    found_links.append((m.start(), m.end(), ltype, m.group(0), m))

            if not found_links:
                # Non-link line: hold as hint for the next link line (unless it's a bare 4-char password for previous 115 link)
                if items and items[-1]["type"] == "share_115" and not items[-1].get("password"):
                    mp = PWD_INLINE_RE.search(ln)
                    if mp:
                        items[-1]["password"] = mp.group(1)
                        if "password=" not in items[-1]["url"] and "#" not in items[-1]["url"]:
                            sep = "&" if "?" in items[-1]["url"] else "?"
                            items[-1]["url"] = f"{items[-1]['url']}{sep}password={mp.group(1)}"
                        continue
                pending_hint = (pending_hint + " " + ln).strip()[:200]
                continue

            found_links.sort(key=lambda x: x[0])
            # Extract non-link text on the same line as inline hint
            inline_text = ln
            for _, _, _, raw_u, _ in found_links:
                inline_text = inline_text.replace(raw_u, " ")
            inline_text = inline_text.strip()

            for _s, _e, ltype, raw_url, match_obj in found_links:
                hint = " ".join(x for x in (pending_hint, inline_text, global_hint) if x).strip()
                item = {
                    "type": ltype,
                    "url": raw_url,
                    "hint": hint,
                    "display_name": "",
                    "size": 0,
                    "hash": "",
                    "share_code": "",
                    "password": "",
                }
                if ltype == "magnet":
                    mb = BTIH_RE.search(raw_url)
                    if mb:
                        item["hash"] = btih_to_hex(mb.group(1))
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw_url).query)
                    if qs.get("dn"):
                        item["display_name"] = urllib.parse.unquote(qs["dn"][0])
                    if qs.get("xl") and qs["xl"][0].isdigit():
                        item["size"] = int(qs["xl"][0])
                elif ltype == "ed2k":
                    parts = raw_url.split("|")
                    if len(parts) >= 5:
                        item["display_name"] = urllib.parse.unquote(parts[2])
                        if parts[3].isdigit():
                            item["size"] = int(parts[3])
                        item["hash"] = parts[4].upper()
                elif ltype == "share_115":
                    item["share_code"] = match_obj.group(1)
                    rest = match_obj.group(2) or ""
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw_url).query)
                    pwd = (qs.get("password") or [""])[0]
                    if not pwd and "#" in rest:
                        frag = rest.split("#", 1)[1]
                        if re.fullmatch(r"[A-Za-z0-9]{4}", frag):
                            pwd = frag
                    if not pwd:
                        mp = PWD_INLINE_RE.search(inline_text)
                        if mp:
                            pwd = mp.group(1)
                            if "password=" not in item["url"] and "#" not in item["url"]:
                                sep = "&" if "?" in item["url"] else "?"
                                item["url"] = f"{item['url']}{sep}password={pwd}"
                    item["password"] = pwd
                elif ltype == "share_aliyun":
                    item["share_code"] = match_obj.group(1)

                items.append(item)
            pending_hint = ""

        return items

    def check_items(self, items, preview_115=True):
        """Run full duplicate checks for a list of parsed link items."""
        self.ensure_fresh()
        results = []
        seen_in_batch_hash = set()
        seen_in_batch_code = set()

        # Pre-fetch 115 share snap info outside index lock so HTTP latency never blocks other endpoints
        prefetched_snaps = {}
        if preview_115:
            for idx, it in enumerate(items):
                if it.get("type") == "share_115" and it.get("share_code"):
                    prefetched_snaps[idx] = fetch_115_share_snap(it["share_code"], it.get("password") or "")

        with self._lock:
            for idx, it in enumerate(items):
                ltype = it["type"]
                display = it.get("display_name") or ""
                hint = it.get("hint") or ""
                hash_val = (it.get("hash") or "").upper()
                share_code = it.get("share_code") or ""

                lib_matches = []
                lib_seen = set()
                hist_matches = []
                hist_seen = set()
                snap_info = None

                def add_lib(rec, reason):
                    key = (rec["path"], rec["name"])
                    if key in lib_seen:
                        return
                    lib_seen.add(key)
                    lib_matches.append(
                        {
                            "reason": reason,
                            "name": rec["name"],
                            "path": rec["path"],
                            "size": rec["size"],
                            "tags": rec["tags"],
                            "source": rec["source"],
                        }
                    )

                def add_hist(srec, reason):
                    if srec["id"] in hist_seen:
                        return
                    hist_seen.add(srec["id"])
                    hist_matches.append(
                        {
                            "reason": reason,
                            "id": srec["id"],
                            "type": srec["type"],
                            "share_name": srec["share_name"] or srec["share_id"][:60],
                            "status": srec["status"],
                            "create_time": srec["create_time"],
                        }
                    )

                # 1. Exact hash / share_code check against share_down history
                if ltype == "magnet" and hash_val:
                    for sr in self.share_by_btih.get(hash_val, []):
                        add_hist(sr, "相同磁力 Hash (BTIH)")
                elif ltype == "ed2k" and hash_val:
                    for sr in self.share_by_ed2k_hash.get(hash_val, []):
                        add_hist(sr, "相同 ED2K Hash")
                elif ltype == "share_115" and share_code:
                    for sr in self.share_by_115_code.get(share_code, []):
                        add_hist(sr, "相同 115 分享码")

                # 2. Optional 115 share snap preview (pre-fetched outside lock)
                snap_files = []
                if idx in prefetched_snaps:
                    snap_info = prefetched_snaps[idx]
                    if snap_info and snap_info.get("ok"):
                        if not display and snap_info.get("title"):
                            display = snap_info["title"]
                        snap_files = snap_info.get("files") or []
                        for sf in snap_files:
                            if sf.get("sha1"):
                                for rec in self.by_sha1.get(sf["sha1"], []):
                                    add_lib(rec, f"115 文件 SHA1 完全一致 ({sf['name']})")
                            for c in extract_codes(sf.get("name") or ""):
                                for rec in self.by_code.get(c, []):
                                    add_lib(rec, f"分享内文件番号命中 [{c}]")
                                for sr in self.share_by_code.get(c, []):
                                    add_hist(sr, f"历史记录番号命中 [{c}]")

                # 3. Extract codes from display_name + hint
                codes = extract_codes(f"{display} {hint}")
                for c in codes:
                    for rec in self.by_code.get(c, []):
                        add_lib(rec, f"媒体库番号命中 [{c}]")
                    for sr in self.share_by_code.get(c, []):
                        add_hist(sr, f"历史转存番号命中 [{c}]")

                # 4. Normalized title match (for movies / anime without standard JAV codes)
                if not codes:
                    cand_title = normalize_title(display or hint)
                    if cand_title and len(cand_title) >= 4:
                        for rec in self.by_norm_title.get(cand_title, []):
                            add_lib(rec, "片名/文件名完全匹配")

                # 5. Intra-batch duplicate check
                batch_dup = False
                if hash_val and hash_val in seen_in_batch_hash:
                    batch_dup = True
                if hash_val:
                    seen_in_batch_hash.add(hash_val)
                for c in codes:
                    if c in seen_in_batch_code:
                        batch_dup = True
                    seen_in_batch_code.add(c)

                # Determine verdict
                has_lib_dup = len(lib_matches) > 0
                has_hist_dup = len(hist_matches) > 0
                needs_hint = (
                    not has_lib_dup
                    and not has_hist_dup
                    and not codes
                    and not display
                    and not hint
                    and not snap_files
                )

                if has_lib_dup:
                    verdict = "duplicate_library"
                elif has_hist_dup:
                    verdict = "duplicate_history"
                elif batch_dup:
                    verdict = "duplicate_batch"
                elif needs_hint:
                    verdict = "clean_hash_only"
                else:
                    verdict = "clean"

                results.append(
                    {
                        "index": idx,
                        "type": ltype,
                        "url": it["url"],
                        "display_name": display,
                        "hint": hint,
                        "size": it.get("size") or 0,
                        "hash": hash_val,
                        "share_code": share_code,
                        "password": it.get("password") or "",
                        "codes": codes,
                        "verdict": verdict,
                        "is_duplicate": has_lib_dup or has_hist_dup or batch_dup,
                        "lib_matches": lib_matches[:8],
                        "hist_matches": hist_matches[:5],
                        "snap_info": snap_info,
                    }
                )
        return results

    def search(self, query, limit=60):
        self.ensure_fresh()
        q = (query or "").strip()
        if not q:
            return {"videos": [], "shares": [], "codes": []}
        q_lower = q.lower()
        q_codes = extract_codes(q)
        q_compact = re.sub(r"[\s\-_]+", "", q_lower)

        videos = []
        v_seen = set()
        shares = []
        s_seen = set()

        with self._lock:
            # 1. Exact code hits first
            for c in q_codes:
                for rec in self.by_code.get(c, []):
                    key = (rec["path"], rec["name"])
                    if key not in v_seen:
                        v_seen.add(key)
                        videos.append(rec)
                for sr in self.share_by_code.get(c, []):
                    if sr["id"] not in s_seen:
                        s_seen.add(sr["id"])
                        shares.append(sr)

            # 2. Substring scan across videos
            if len(videos) < limit:
                for rec in self.all_videos:
                    if len(videos) >= limit:
                        break
                    key = (rec["path"], rec["name"])
                    if key in v_seen:
                        continue
                    hay = f"{rec['name']} {rec['path']}".lower()
                    if q_lower in hay or (len(q_compact) >= 4 and q_compact in re.sub(r"[\s\-_]+", "", hay)):
                        v_seen.add(key)
                        videos.append(rec)

            # 3. Substring scan across share_down history
            if len(shares) < limit:
                for sr in self.all_shares:
                    if len(shares) >= limit:
                        break
                    if sr["id"] in s_seen:
                        continue
                    hay = f"{sr['share_name']} {sr['share_id']}".lower()
                    if q_lower in hay:
                        s_seen.add(sr["id"])
                        shares.append(sr)

        return {
            "query": q,
            "codes": q_codes,
            "videos": [
                {
                    "name": v["name"],
                    "path": v["path"],
                    "size": v["size"],
                    "codes": v["codes"],
                    "tags": v["tags"],
                    "source": v["source"],
                    "pick_code": v["pick_code"],
                }
                for v in videos[:limit]
            ],
            "shares": shares[:limit],
        }
