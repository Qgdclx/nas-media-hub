#!/usr/bin/env python3
"""MoviePilot v2 client for NAS Hub (Recommendations, Media/Torrent Search, SSE Streaming, Subscribes, Image Proxy)."""
import collections
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

RECOMMEND_FEEDS = [
    {"id": "douban_movie_hot", "label": "豆瓣热门电影", "group": "豆瓣"},
    {"id": "douban_tv_hot", "label": "豆瓣热门剧集", "group": "豆瓣"},
    {"id": "douban_showing", "label": "豆瓣正在热映", "group": "豆瓣"},
    {"id": "douban_movie_top250", "label": "豆瓣电影 TOP250", "group": "豆瓣"},
    {"id": "douban_tv_weekly_chinese", "label": "国产剧周榜", "group": "豆瓣"},
    {"id": "douban_tv_weekly_global", "label": "海外剧周榜", "group": "豆瓣"},
    {"id": "douban_tv_animation", "label": "热门动画", "group": "豆瓣"},
    {"id": "bangumi_calendar", "label": "Bangumi 每日放送", "group": "番剧"},
    {"id": "tmdb_trending", "label": "TMDB 流行趋势", "group": "TMDB"},
    {"id": "tmdb_movies", "label": "TMDB 热门电影", "group": "TMDB"},
    {"id": "tmdb_tvs", "label": "TMDB 热门剧集", "group": "TMDB"},
]
VALID_FEED_IDS = {f["id"] for f in RECOMMEND_FEEDS}


class MPClient:
    def __init__(self, base_url="http://127.0.0.1:23001", mp_dir="/mp-dir", proxy_url="http://127.0.0.1:7890", trim_db=""):
        self.base_url = (base_url or "http://127.0.0.1:23001").rstrip("/")
        self.mp_dir = mp_dir
        self.proxy_url = proxy_url
        self.trim_db = trim_db or ""
        self.api_token = ""
        self.username = "admin"
        self.password = ""
        self._jwt = ""
        self._resource_cookie = ""
        self._jwt_ts = 0.0
        self._lock = threading.RLock()
        self._rec_cache = {}  # (feed, page) -> (ts, items)
        self._sites_cache = (0.0, [])
        self._lib_cache = (0.0, None)  # (ts, dict)
        self._img_cache = collections.OrderedDict()  # url -> (ctype, bytes)
        self._load_credentials()

    def _load_credentials(self):
        # 1. Read API_TOKEN from /mp-dir/config/app.env
        env_path = os.path.join(self.mp_dir, "config", "app.env")
        if os.path.exists(env_path):
            try:
                for ln in open(env_path, "r", encoding="utf-8", errors="replace"):
                    s = ln.strip()
                    if s.startswith("API_TOKEN="):
                        self.api_token = s.split("=", 1)[1].strip().strip("'\"")
                        break
            except Exception:
                pass
        # 2. Read SUPERUSER & SUPERUSER_PASSWORD from /mp-dir/docker-compose.yml
        dc_path = os.path.join(self.mp_dir, "docker-compose.yml")
        if os.path.exists(dc_path):
            try:
                for ln in open(dc_path, "r", encoding="utf-8", errors="replace"):
                    m_u = re.search(r"SUPERUSER\s*[=:]\s*['\"]?([^'\"\r\n#]+)", ln)
                    if m_u and "PASSWORD" not in ln:
                        self.username = m_u.group(1).strip()
                    m_p = re.search(r"SUPERUSER_PASSWORD\s*[=:]\s*['\"]?([^'\"\r\n#]+)", ln)
                    if m_p:
                        self.password = m_p.group(1).strip()
            except Exception:
                pass

    def _ensure_auth(self, force=False):
        """Ensure both JWT access_token and MoviePilot resource_token cookie are available."""
        with self._lock:
            if not force and self._jwt and self._resource_cookie and (time.time() - self._jwt_ts) < 3600 * 5:
                return self._jwt, self._resource_cookie
            if not self.password:
                return self._jwt, self._resource_cookie
            data = urllib.parse.urlencode({"username": self.username, "password": self.password}).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}/api/v1/login/access-token",
                data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                cookies = r.headers.get_all("Set-Cookie") or []
                cookie_pairs = [c.split(";", 1)[0].strip() for c in cookies if "=" in c]
                if cookie_pairs:
                    self._resource_cookie = "; ".join(cookie_pairs)
                res = json.loads(r.read().decode("utf-8", "replace"))
                tok = res.get("access_token") or ""
                if tok:
                    self._jwt = tok
                    self._jwt_ts = time.time()
                return self._jwt, self._resource_cookie

    def _ensure_jwt(self, force=False):
        jwt, _ = self._ensure_auth(force=force)
        return jwt

    def _req(self, method, path, params=None, body=None, need_jwt=False, timeout=20, _retry=True):
        url = f"{self.base_url}{path}"
        if params:
            q = {k: v for k, v in params.items() if v is not None and v != ""}
            if q:
                url += "?" + urllib.parse.urlencode(q)
        headers = {"Accept": "application/json"}
        if need_jwt or not self.api_token:
            jwt = self._ensure_jwt()
            if jwt:
                headers["Authorization"] = f"Bearer {jwt}"
            elif self.api_token:
                headers["X-API-KEY"] = self.api_token
        else:
            headers["X-API-KEY"] = self.api_token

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
            if e.code in (401, 403) and _retry and self.password:
                self._ensure_auth(force=True)
                return self._req(method, path, params=params, body=body, need_jwt=True, timeout=timeout, _retry=False)
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", "replace").strip()
            except Exception:
                pass
            raise RuntimeError(f"MP HTTP {e.code}: {err_body[:160] or e.reason}")

    @staticmethod
    def _build_media_key(it):
        prefix = (it.get("mediaid_prefix") or "").strip()
        mid = str(it.get("media_id") or "").strip()
        if prefix and mid:
            return f"{prefix}:{mid}"
        if it.get("tmdb_id"):
            return f"themoviedb:{it['tmdb_id']}"
        if it.get("douban_id"):
            return f"douban:{it['douban_id']}"
        if it.get("bangumi_id"):
            return f"bangumi:{it['bangumi_id']}"
        return ""

    def _normalize_media(self, it):
        if not isinstance(it, dict):
            return None
        title = (it.get("title") or it.get("name") or "").strip()
        if not title:
            return None
        poster = (it.get("poster_path") or it.get("backdrop_path") or "").strip()
        if poster.startswith("/"):
            poster = "https://image.tmdb.org/t/p/w500" + poster
        mtype = it.get("type") or "电影"
        if mtype == "movie":
            mtype = "电影"
        elif mtype == "tv":
            mtype = "电视剧"
        vote = it.get("vote_average")
        try:
            vote = round(float(vote), 1) if vote else 0.0
        except Exception:
            vote = 0.0
        src = it.get("source") or it.get("mediaid_prefix") or ""
        return {
            "media_key": self._build_media_key(it),
            "source": src,
            "sources": [src] if src else [],
            "type": mtype,
            "title": title,
            "en_title": it.get("en_title") or "",
            "year": str(it.get("year") or ""),
            "season": it.get("season"),
            "vote": vote,
            "poster": poster,
            "overview": (it.get("overview") or "").strip(),
            "tmdb_id": it.get("tmdb_id"),
            "douban_id": str(it.get("douban_id") or "") or None,
            "bangumi_id": it.get("bangumi_id"),
            "imdb_id": it.get("imdb_id") or "",
            "detail_link": it.get("detail_link") or "",
            "raw": it,
        }

    @staticmethod
    def _clean_torrent_desc(desc):
        """Extract clean, high-signal Chinese summary from noisy PT subtitle strings."""
        raw = (desc or "").strip()
        if not raw:
            return ""
        # Collect bracket tags like [国语/中字], [简繁英软字幕], [4K版] before stripping cast/director boilerplate
        bracket_tags = []
        for m in re.finditer(r"[\[\【]([^\]\】]{1,28})[\]\】]", raw):
            tag = m.group(1).strip()
            if tag and tag not in bracket_tags:
                bracket_tags.append(tag)
        # Remove bracket tags from inline parsing to avoid duplication
        body = re.sub(r"[\[\【][^\]\】]{1,28}[\]\】]", " ", raw)
        parts = [p.strip() for p in re.split(r"\s*[|｜]\s*", body) if p.strip()]
        kept = []
        noise_re = re.compile(r"^(?:导演|主演|演员|编剧|类型|制片|地区|国家|语言|上映|首播|片长|豆瓣|IMDb|评分|简介)\s*[:：]", re.IGNORECASE)
        for idx, seg in enumerate(parts):
            if noise_re.match(seg):
                continue
            # Strip inline trailing cast/director clauses without pipe separator
            seg = re.sub(r"\s+(?:导演|主演|类型)\s*[:：].*$", "", seg).strip()
            if not seg:
                continue
            # For the first title/alias segment like "余红旧事/余红/野火春风/于洪", keep only the primary title (and any episode info)
            if idx == 0 and "/" in seg:
                sub = [x.strip() for x in seg.split("/") if x.strip()]
                if sub:
                    seg = sub[0]
            # Drop segments that look purely like actor name lists (e.g. "马伊琍 / 王佳佳 / 张哲华")
            if idx > 0 and seg.count("/") >= 2 and not re.search(r"(集|4K|HDR|1080|2160|音轨|字幕|国语|粤语|中字|杜比|全景|原盘|版)", seg, re.IGNORECASE):
                continue
            if seg and seg not in kept:
                kept.append(seg)
        for t in bracket_tags:
            # Skip redundant alias brackets if already present in kept
            if "/" in t and kept and t.split("/")[0].strip() in kept[0]:
                continue
            if not any(t in k for k in kept):
                kept.append(t)
        summary = " · ".join(kept[:5]).strip()
        return summary[:140] + ("…" if len(summary) > 140 else "")

    @classmethod
    def _normalize_torrent(cls, ctx):
        if not isinstance(ctx, dict):
            return None
        ti = ctx.get("torrent_info") or {}
        mi = ctx.get("meta_info") or {}
        mdi = ctx.get("media_info") or {}
        title = (ti.get("title") or "").strip()
        if not title:
            return None
        desc = (ti.get("description") or "").strip()
        pix = str(mi.get("resource_pix") or "").strip()
        res_type = str(mi.get("resource_type") or "").strip()
        effect = str(mi.get("resource_effect") or "").strip()
        team = str(mi.get("resource_team") or "").strip()
        vcodec = str(mi.get("video_encode") or "").strip()
        acodec = str(mi.get("audio_encode") or "").strip()
        edition = str(mi.get("edition") or "").strip()

        # Labels from MoviePilot site parser (e.g., 中字, 中配, 4k, hdr10)
        raw_labels = ti.get("labels") or []
        labels = []
        for lb in (raw_labels if isinstance(raw_labels, list) else []):
            s = str(lb or "").strip()
            if s and s.lower() not in ("4k", "2160p", "1080p") and s not in labels:
                labels.append(s)
        hay_cn = f"{title} {desc} {' '.join(labels)}"
        has_zh_sub = bool(re.search(r"(中字|中文字幕|简繁|双语字幕|特效字幕|内封中|硬字幕|软字幕|CHS|CHT|Sub)", hay_cn, re.IGNORECASE))
        has_zh_audio = bool(re.search(r"(中配|国语|国粤|粤语|Mandarin|Cantonese)", hay_cn, re.IGNORECASE))
        if has_zh_sub and not any("中字" in x for x in labels):
            labels.insert(0, "中字")
        if has_zh_audio and not any(k in x for x in labels for k in ("国语", "中配", "粤语")):
            labels.append("国语")

        # Season / Episode scope detection
        se_str = str(mi.get("season_episode") or "").strip()
        b_season = mi.get("begin_season")
        b_ep = mi.get("begin_episode")
        e_ep = mi.get("end_episode")
        full_ep_m = re.search(r"(全\s*\d+\s*集|全集|全季|完结)", desc)
        partial_ep_m = re.search(r"(第\s*\d+\s*[-~至到]\s*\d+\s*集|第\s*\d+\s*集)", desc)
        is_season_pack = False
        is_episode_item = False
        ep_label = ""
        if b_season is not None or se_str or full_ep_m or partial_ep_m:
            s_prefix = f"S{int(b_season):02d}" if b_season is not None else ""
            if b_ep is not None:
                is_episode_item = True
                if e_ep is not None and e_ep != b_ep:
                    ep_label = f"{s_prefix} E{int(b_ep):02d}-E{int(e_ep):02d}".strip()
                else:
                    ep_label = f"{s_prefix} E{int(b_ep):02d}".strip()
            elif partial_ep_m and not full_ep_m:
                is_episode_item = True
                ep_label = f"{s_prefix} {partial_ep_m.group(1).replace(' ', '')}".strip()
            else:
                is_season_pack = True
                if full_ep_m:
                    ep_label = f"{s_prefix} {full_ep_m.group(1).replace(' ', '')}".strip()
                else:
                    ep_label = f"{s_prefix} 整季".strip() if s_prefix else "整季合集"

        tags = []
        for val in (pix, res_type, effect, vcodec, acodec):
            if val and val not in tags:
                tags.append(val)
        vf = str(ti.get("volume_factor") or "").strip()
        dlf = ti.get("downloadvolumefactor")
        is_free = (dlf == 0 or dlf == 0.0) or ("free" in vf.lower()) or ("免费" in vf)
        return {
            "site_id": ti.get("site"),
            "site_name": ti.get("site_name") or "",
            "title": title,
            "description": desc,
            "short_desc": cls._clean_torrent_desc(desc),
            "size": int(ti.get("size") or 0),
            "seeders": int(ti.get("seeders") or 0),
            "peers": int(ti.get("peers") or 0),
            "volume_factor": vf,
            "is_free": is_free,
            "pubdate": ti.get("pubdate") or "",
            "page_url": ti.get("page_url") or "",
            "pix": pix,
            "res_type": res_type,
            "effect": effect,
            "team": team,
            "vcodec": vcodec,
            "acodec": acodec,
            "edition": edition,
            "labels": labels[:4],
            "has_zh_sub": has_zh_sub,
            "season_episode": se_str,
            "ep_label": ep_label,
            "is_season_pack": is_season_pack,
            "is_episode_item": is_episode_item,
            "tags": tags,
            "media_info": mdi,
            "torrent_info": ti,
        }

    @staticmethod
    def _dedup_media_items(items):
        """Merge duplicate entries returned by multi-source search while preserving all source IDs."""
        by_key = {}
        ordered = []
        for it in items:
            norm_t = re.sub(r"[\s《》「」\[\]（）()：:·•\-_—!！?？,，.。]+", "", (it.get("title") or "").lower())
            k = (norm_t, str(it.get("year") or ""), it.get("type") or "")
            existing = by_key.get(k)
            if not existing:
                by_key[k] = it
                ordered.append(it)
            else:
                # Merge missing IDs & metadata into existing primary entry
                for fld in ("tmdb_id", "douban_id", "bangumi_id", "imdb_id", "en_title", "poster", "overview", "detail_link"):
                    if not existing.get(fld) and it.get(fld):
                        existing[fld] = it[fld]
                if (it.get("vote") or 0) > (existing.get("vote") or 0):
                    existing["vote"] = it["vote"]
                for s in it.get("sources") or []:
                    if s and s not in existing["sources"]:
                        existing["sources"].append(s)
                # Prefer themoviedb media_key when present for fastest exact site matching
                if existing.get("tmdb_id") and not str(existing.get("media_key") or "").startswith(("themoviedb:", "tmdb:")):
                    existing["media_key"] = f"themoviedb:{existing['tmdb_id']}"
                existing["source"] = "+".join(existing["sources"])
        return ordered

    def get_brief(self):
        t0 = time.monotonic()
        try:
            _, subs = self._req("GET", "/api/v1/subscribe/", timeout=5)
            cnt = len(subs) if isinstance(subs, list) else 0
            return {
                "ok": True,
                "ms": round((time.monotonic() - t0) * 1000, 1),
                "subscribes": cnt,
            }
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    def list_sites(self, refresh=False):
        now = time.time()
        with self._lock:
            if not refresh and self._sites_cache[1] and (now - self._sites_cache[0]) < 60:
                return {"ok": True, "sites": self._sites_cache[1]}
        try:
            _, data = self._req("GET", "/api/v1/site/", timeout=10)
            sites = []
            for s in (data if isinstance(data, list) else []):
                if not isinstance(s, dict):
                    continue
                if not s.get("is_active", True):
                    continue
                sites.append(
                    {
                        "id": int(s.get("id")),
                        "name": (s.get("name") or "").strip(),
                        "domain": (s.get("domain") or "").strip(),
                        "pri": int(s.get("pri") if s.get("pri") is not None else 99),
                        "is_active": bool(s.get("is_active", True)),
                    }
                )
            sites.sort(key=lambda x: (x["pri"], x["id"]))
            with self._lock:
                self._sites_cache = (time.time(), sites)
            return {"ok": True, "sites": sites}
        except Exception as e:
            return {"ok": False, "sites": [], "msg": f"获取站点列表失败：{e}"}

    @staticmethod
    def _norm_title_key(s):
        return re.sub(r"[\s·•:：\-—_（）()《》「」\[\],，.。!！?？'\"‘’“”/\\]+", "", (s or "").lower())

    @staticmethod
    def _extract_quality_from_path(path_str):
        p = (path_str or "").lower()
        if not p:
            return ""
        if "remux" in p:
            return "REMUX"
        if "2160p" in p or "4k" in p or "uhd" in p:
            return "4K"
        if "1080p" in p or "1080i" in p:
            return "1080p"
        if "720p" in p:
            return "720p"
        return ""

    def _get_library_index(self, refresh=False):
        """Read Movie/TV inventory from fnOS trimmedia.db (read-only immutable, ~35ms, cached 60s)."""
        now = time.time()
        with self._lock:
            if not refresh and self._lib_cache[1] is not None and (now - self._lib_cache[0]) < 60:
                return self._lib_cache[1]

        idx = {"by_tmdb": {}, "by_imdb": {}, "by_title": {}, "movies": 0, "tvs": 0}
        if not self.trim_db or not os.path.isfile(self.trim_db):
            with self._lock:
                self._lib_cache = (time.time(), idx)
            return idx

        con = None
        try:
            con = sqlite3.connect(f"file:{self.trim_db}?mode=ro&immutable=1", uri=True, timeout=3)
            cur = con.cursor()
            # Map Movie guid -> first media path (for quality/folder alias)
            movie_paths = {}
            for iguid, mpath in cur.execute("SELECT item_guid, path FROM item_media WHERE path IS NOT NULL AND path != ''"):
                if iguid not in movie_paths:
                    movie_paths[iguid] = mpath
            # Map TV guid -> local episode count
            tv_eps = {}
            for tv_guid, ep_cnt in cur.execute(
                """
                SELECT s.parent_guid, COUNT(e.guid)
                FROM item s
                JOIN item e ON e.parent_guid = s.guid AND e.type = 'Episode'
                WHERE s.type = 'Season'
                GROUP BY s.parent_guid
                """
            ):
                tv_eps[tv_guid] = int(ep_cnt or 0)

            rows = cur.execute(
                """
                SELECT guid, type, tmdb_id, imdb_id, title, original_title, alternative_titles,
                       COALESCE(NULLIF(air_date,''), NULLIF(first_air_date,''), NULLIF(release_date,'')) AS dt,
                       number_of_seasons, number_of_episodes, adult
                FROM item
                WHERE type IN ('Movie', 'TV')
                """
            ).fetchall()

            for guid, tp, tmdb_id, imdb_id, title, orig, alt_json, dt, ns, ne, adult in rows:
                mpath = movie_paths.get(guid) or ""
                if adult or "/R18/" in mpath or "/kame/" in mpath:
                    continue
                mtype = "电影" if tp == "Movie" else "电视剧"
                if mtype == "电影":
                    idx["movies"] += 1
                else:
                    idx["tvs"] += 1
                yr = str(dt or "")[:4]
                if not yr.isdigit():
                    m_yr = re.search(r"\((\d{4})\)", mpath)
                    yr = m_yr.group(1) if m_yr else ""
                qual = self._extract_quality_from_path(mpath)
                path_hint = ""
                if mpath:
                    # Show clean trailing 2-3 path segments without exposing host mount prefix
                    segs = [s for s in mpath.replace("\\", "/").split("/") if s]
                    path_hint = "/".join(segs[-3:]) if len(segs) >= 3 else "/".join(segs)
                rec = {
                    "type": mtype,
                    "tmdb_id": int(tmdb_id or 0),
                    "imdb_id": (imdb_id or "").strip(),
                    "title": (title or "").strip(),
                    "year": yr,
                    "quality": qual,
                    "seasons": int(ns or 0),
                    "episodes": tv_eps.get(guid, int(ne or 0)) if mtype == "电视剧" else 0,
                    "path_hint": path_hint,
                }
                if rec["tmdb_id"] > 0:
                    idx["by_tmdb"][(mtype, rec["tmdb_id"])] = rec
                if rec["imdb_id"]:
                    idx["by_imdb"][rec["imdb_id"].lower()] = rec

                names = [title, orig]
                if alt_json:
                    try:
                        aj = json.loads(alt_json)
                        for t in (aj.get("titles") or []):
                            if isinstance(t, dict) and t.get("title"):
                                names.append(t["title"])
                    except Exception:
                        pass
                # Also index folder name (e.g. "加勒比海盗2：聚魂棺 (2006)" -> "加勒比海盗2：聚魂棺")
                if mpath:
                    folder = os.path.basename(os.path.dirname(mpath))
                    folder_clean = re.sub(r"\s*\(\d{4}\).*$", "", folder).strip()
                    if folder_clean:
                        names.append(folder_clean)
                for n in names:
                    k = self._norm_title_key(n)
                    if len(k) >= 2:
                        idx["by_title"].setdefault(k, []).append(rec)
        except Exception:
            pass
        finally:
            if con:
                try:
                    con.close()
                except Exception:
                    pass

        with self._lock:
            self._lib_cache = (time.time(), idx)
        return idx

    def _match_in_library(self, item, lib_idx):
        if not lib_idx or (lib_idx["movies"] == 0 and lib_idx["tvs"] == 0):
            return None
        tp = "电视剧" if item.get("type") in ("电视剧", "tv") else "电影"
        # 1. Exact TMDB ID match
        tmdb_id = item.get("tmdb_id")
        if tmdb_id:
            try:
                hit = lib_idx["by_tmdb"].get((tp, int(tmdb_id)))
                if hit:
                    return {**hit, "match_by": "tmdb"}
            except Exception:
                pass
        # 2. Exact IMDB ID match
        imdb_id = (item.get("imdb_id") or "").strip().lower()
        if imdb_id and imdb_id in lib_idx["by_imdb"]:
            return {**lib_idx["by_imdb"][imdb_id], "match_by": "imdb"}
        # 3. Normalized title / English title match (with year tolerance ±1)
        yr_str = str(item.get("year") or "")[:4]
        yr_int = int(yr_str) if yr_str.isdigit() else None
        for cand in (item.get("title"), item.get("en_title")):
            k = self._norm_title_key(cand)
            if len(k) < 2:
                continue
            for rec in lib_idx["by_title"].get(k, []):
                if rec["type"] != tp:
                    continue
                ryr = int(rec["year"]) if str(rec.get("year") or "").isdigit() else None
                if yr_int is None or ryr is None or abs(yr_int - ryr) <= 1:
                    return {**rec, "match_by": "title"}
        return None

    def _annotate_library(self, items, refresh=False):
        lib_idx = self._get_library_index(refresh=refresh)
        out = []
        in_lib_cnt = 0
        for it in (items or []):
            hit = self._match_in_library(it, lib_idx)
            copy_it = dict(it)
            copy_it["in_library"] = bool(hit)
            copy_it["lib_info"] = hit
            if hit:
                in_lib_cnt += 1
            out.append(copy_it)
        return out, in_lib_cnt, {"movies": lib_idx["movies"], "tvs": lib_idx["tvs"]}

    def get_recommend(self, feed="douban_movie_hot", page=1, refresh=False):
        if feed not in VALID_FEED_IDS:
            feed = "douban_movie_hot"
        page = max(1, int(page or 1))
        ck = (feed, page)
        now = time.time()
        if not refresh:
            with self._lock:
                cached = self._rec_cache.get(ck)
                if cached and (now - cached[0]) < 300:
                    annotated, in_cnt, lib_sum = self._annotate_library(cached[1], refresh=False)
                    return {
                        "ok": True,
                        "feed": feed,
                        "page": page,
                        "items": annotated,
                        "in_library_count": in_cnt,
                        "lib_summary": lib_sum,
                        "feeds": RECOMMEND_FEEDS,
                        "cached": True,
                    }
        try:
            _, data = self._req("GET", f"/api/v1/recommend/{feed}", params={"page": page}, timeout=22)
            items = [x for x in (self._normalize_media(m) for m in (data if isinstance(data, list) else [])) if x]
            with self._lock:
                self._rec_cache[ck] = (time.time(), items)
                if len(self._rec_cache) > 64:
                    self._rec_cache.pop(next(iter(self._rec_cache)))
            annotated, in_cnt, lib_sum = self._annotate_library(items, refresh=refresh)
            return {
                "ok": True,
                "feed": feed,
                "page": page,
                "items": annotated,
                "in_library_count": in_cnt,
                "lib_summary": lib_sum,
                "feeds": RECOMMEND_FEEDS,
                "cached": False,
            }
        except Exception as e:
            return {"ok": False, "feed": feed, "page": page, "items": [], "feeds": RECOMMEND_FEEDS, "msg": f"获取推荐失败：{e}"}

    def search_media(self, title, source="all", page=1, count=24):
        title = (title or "").strip()
        if not title:
            return {"ok": False, "msg": "请输入搜索关键词", "items": []}
        params = {"title": title, "type": "media", "page": max(1, int(page or 1)), "count": min(50, max(8, int(count or 24)))}
        if source and source != "all":
            params["source"] = source
        try:
            _, data = self._req("GET", "/api/v1/media/search", params=params, timeout=25)
            items = [x for x in (self._normalize_media(m) for m in (data if isinstance(data, list) else [])) if x]
            if not source or source == "all":
                items = self._dedup_media_items(items)
            annotated, in_cnt, lib_sum = self._annotate_library(items, refresh=False)
            return {
                "ok": True,
                "query": title,
                "source": source or "all",
                "items": annotated,
                "in_library_count": in_cnt,
                "lib_summary": lib_sum,
            }
        except Exception as e:
            return {"ok": False, "query": title, "source": source or "all", "items": [], "msg": f"搜索失败：{e}"}

    def get_last_search(self):
        try:
            _, raw = self._req("GET", "/api/v1/search/last", timeout=12)
            items = [x for x in (self._normalize_torrent(c) for c in (raw if isinstance(raw, list) else [])) if x]
            items.sort(key=lambda x: (-x["seeders"], -x["size"]))
            ctx = {}
            try:
                _, c_res = self._req("GET", "/api/v1/search/last/context", timeout=6)
                if isinstance(c_res, dict):
                    ctx = c_res.get("data") or {}
            except Exception:
                pass
            return {"ok": True, "items": items, "total": len(items), "context": ctx}
        except Exception as e:
            return {"ok": False, "items": [], "total": 0, "msg": f"读取缓存失败：{e}"}

    def search_torrents(
        self,
        keyword="",
        mediaid="",
        mtype="",
        title="",
        year="",
        season="",
        area="title",
        sites="",
        auto_fallback=True,
    ):
        t0 = time.monotonic()
        sites_str = ",".join(s.strip() for s in str(sites or "").split(",") if s.strip().isdigit())
        mode_used = "media" if mediaid else "title"
        fallback_used = False
        fallback_reason = ""
        try:
            raw_list = []
            msg = ""
            if mediaid:
                enc = urllib.parse.quote(mediaid, safe=":")
                params = {
                    "mtype": mtype or None,
                    "area": area or "title",
                    "title": title or None,
                    "year": year or None,
                    "season": season or None,
                    "sites": sites_str or None,
                }
                _, res = self._req("GET", f"/api/v1/search/media/{enc}", params=params, timeout=75)
                if isinstance(res, dict):
                    if res.get("success", True):
                        raw_list = res.get("data") or []
                    else:
                        msg = res.get("message") or "精确匹配未搜索到站点资源"
                elif isinstance(res, list):
                    raw_list = res

                # Auto-fallback to title fuzzy search when exact mediaid search returns empty
                fb_kw = (keyword or title or "").strip()
                if not raw_list and auto_fallback and fb_kw:
                    fallback_used = True
                    fallback_reason = msg or "精确匹配无结果"
                    mode_used = "title_fallback"
                    _, res2 = self._req(
                        "GET",
                        "/api/v1/search/title",
                        params={"keyword": fb_kw, "sites": sites_str or None},
                        timeout=75,
                    )
                    if isinstance(res2, dict) and res2.get("success", True):
                        raw_list = res2.get("data") or []
                        msg = ""
                    elif isinstance(res2, dict):
                        msg = res2.get("message") or msg
            else:
                kw = (keyword or title or "").strip()
                if not kw:
                    return {"ok": False, "msg": "请输入搜索关键词", "items": []}
                _, res = self._req(
                    "GET",
                    "/api/v1/search/title",
                    params={"keyword": kw, "sites": sites_str or None},
                    timeout=75,
                )
                if isinstance(res, dict):
                    if res.get("success", True):
                        raw_list = res.get("data") or []
                    else:
                        msg = res.get("message") or "未搜索到站点资源"
                elif isinstance(res, list):
                    raw_list = res

            out = [x for x in (self._normalize_torrent(ctx) for ctx in (raw_list or [])) if x]
            out.sort(key=lambda x: (-x["seeders"], -x["size"]))
            elapsed_ms = round((time.monotonic() - t0) * 1000)
            if not out:
                return {
                    "ok": False,
                    "msg": msg or "未搜索到站点资源",
                    "items": [],
                    "total": 0,
                    "mode": mode_used,
                    "fallback_used": fallback_used,
                    "elapsed_ms": elapsed_ms,
                }
            return {
                "ok": True,
                "items": out,
                "total": len(out),
                "mode": mode_used,
                "fallback_used": fallback_used,
                "fallback_reason": fallback_reason,
                "elapsed_ms": elapsed_ms,
            }
        except Exception as e:
            return {"ok": False, "msg": f"站点搜索失败：{e}", "items": [], "elapsed_ms": round((time.monotonic() - t0) * 1000)}

    def _open_sse_stream(self, path, params, _retry=True):
        _, cookie = self._ensure_auth()
        url = f"{self.base_url}{path}"
        q = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        if q:
            url += "?" + urllib.parse.urlencode(q)
        headers = {"Accept": "text/event-stream"}
        if cookie:
            headers["Cookie"] = cookie
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            return urllib.request.urlopen(req, timeout=75)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and _retry and self.password:
                self._ensure_auth(force=True)
                return self._open_sse_stream(path, params, _retry=False)
            raise

    def _iter_mp_sse(self, path, params):
        resp = self._open_sse_stream(path, params)
        try:
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload:
                    continue
                try:
                    ev = json.loads(payload)
                except Exception:
                    continue
                yield ev
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def stream_torrents(
        self,
        keyword="",
        mediaid="",
        mtype="",
        title="",
        year="",
        season="",
        area="title",
        sites="",
        auto_fallback=True,
    ):
        """Yield progressive normalized SSE event dicts using MoviePilot's native /stream endpoints."""
        t0 = time.monotonic()
        sites_str = ",".join(s.strip() for s in str(sites or "").split(",") if s.strip().isdigit())
        fb_kw = (keyword or title or "").strip()

        def _run_one(ep_path, ep_params):
            count = 0
            err_msg = ""
            for ev in self._iter_mp_sse(ep_path, ep_params):
                etype = ev.get("type") or ""
                if etype == "error":
                    err_msg = ev.get("message") or ev.get("text") or "检索失败"
                    break
                if etype == "done":
                    if ev.get("total_items") is not None:
                        count = max(count, int(ev.get("total_items") or 0))
                    break
                raw_items = ev.get("items") or []
                norm_items = [x for x in (self._normalize_torrent(c) for c in raw_items) if x] if raw_items else []
                if etype == "replace":
                    count = len(norm_items)
                elif etype == "append":
                    count += len(norm_items)
                out_ev = {
                    "type": etype or "progress",
                    "stage": ev.get("stage") or "",
                    "value": ev.get("value"),
                    "text": ev.get("text") or ev.get("message") or "",
                    "finished": ev.get("finished"),
                    "total": ev.get("total"),
                    "total_items": ev.get("total_items"),
                    "replace_batch": ev.get("replace_batch"),
                }
                if norm_items:
                    out_ev["items"] = norm_items
                yield out_ev
            return count, err_msg

        try:
            mode_used = "media" if mediaid else "title"
            fallback_used = False
            if mediaid:
                enc = urllib.parse.quote(mediaid, safe=":")
                params = {
                    "mtype": mtype or None,
                    "area": area or "title",
                    "title": title or None,
                    "year": year or None,
                    "season": season or None,
                    "sites": sites_str or None,
                }
                gen = _run_one(f"/api/v1/search/media/{enc}/stream", params)
                cnt = 0
                err = ""
                try:
                    while True:
                        yield next(gen)
                except StopIteration as stop:
                    cnt, err = stop.value

                if cnt == 0 and auto_fallback and fb_kw:
                    fallback_used = True
                    mode_used = "title_fallback"
                    yield {
                        "type": "fallback",
                        "text": f"{err or '精确匹配未命中资源'}，自动切换为按片名「{fb_kw}」模糊搜索...",
                    }
                    gen2 = _run_one("/api/v1/search/title/stream", {"keyword": fb_kw, "sites": sites_str or None})
                    try:
                        while True:
                            yield next(gen2)
                    except StopIteration as stop2:
                        cnt, err = stop2.value
                elif cnt == 0 and err:
                    yield {"type": "error", "msg": err}
                    return
            else:
                if not fb_kw:
                    yield {"type": "error", "msg": "请输入搜索关键词"}
                    return
                gen = _run_one("/api/v1/search/title/stream", {"keyword": fb_kw, "sites": sites_str or None})
                cnt = 0
                err = ""
                try:
                    while True:
                        yield next(gen)
                except StopIteration as stop:
                    cnt, err = stop.value
                if cnt == 0 and err:
                    yield {"type": "error", "msg": err}
                    return

            elapsed_ms = round((time.monotonic() - t0) * 1000)
            yield {
                "type": "done",
                "total": cnt,
                "mode": mode_used,
                "fallback_used": fallback_used,
                "elapsed_ms": elapsed_ms,
                "text": f"搜索完成，共 {cnt} 条资源（耗时 {(elapsed_ms / 1000):.1f}s）",
            }
        except Exception as e:
            yield {"type": "error", "msg": f"站点流式搜索失败：{e}"}

    def list_subscribes(self):
        try:
            _, data = self._req("GET", "/api/v1/subscribe/", timeout=10)
            items = []
            for s in (data if isinstance(data, list) else []):
                poster = (s.get("poster") or "").strip()
                if poster.startswith("/"):
                    poster = "https://image.tmdb.org/t/p/w500" + poster
                items.append(
                    {
                        "id": s.get("id"),
                        "name": s.get("name") or "",
                        "year": str(s.get("year") or ""),
                        "type": s.get("type") or "",
                        "season": s.get("season"),
                        "total_episode": int(s.get("total_episode") or 0),
                        "lack_episode": int(s.get("lack_episode") or 0) if s.get("lack_episode") is not None else 0,
                        "state": s.get("state") or "",
                        "poster": poster,
                        "tmdbid": s.get("tmdbid"),
                        "doubanid": s.get("doubanid"),
                        "bangumiid": s.get("bangumiid"),
                        "vote": s.get("vote") or 0,
                        "description": s.get("description") or "",
                    }
                )
            return {"ok": True, "items": items}
        except Exception as e:
            return {"ok": False, "msg": f"获取订阅失败：{e}", "items": []}

    def add_subscribe(self, payload):
        name = (payload.get("name") or payload.get("title") or "").strip()
        if not name:
            return {"ok": False, "msg": "缺少影片名称"}
        mtype = payload.get("type") or "电影"
        sub = {
            "name": name,
            "year": str(payload.get("year") or ""),
            "type": mtype,
            "poster": payload.get("poster") or "",
            "description": payload.get("overview") or payload.get("description") or "",
            "vote": payload.get("vote") or 0,
        }
        if payload.get("tmdb_id") or payload.get("tmdbid"):
            sub["tmdbid"] = int(payload.get("tmdb_id") or payload.get("tmdbid"))
        if payload.get("douban_id") or payload.get("doubanid"):
            sub["doubanid"] = str(payload.get("douban_id") or payload.get("doubanid"))
        if payload.get("bangumi_id") or payload.get("bangumiid"):
            sub["bangumiid"] = int(payload.get("bangumi_id") or payload.get("bangumiid"))
        if mtype == "电视剧" and payload.get("season") not in (None, ""):
            sub["season"] = int(payload.get("season"))
        try:
            _, res = self._req("POST", "/api/v1/subscribe/", body=sub, need_jwt=True, timeout=20)
            ok = bool(res.get("success", True)) if isinstance(res, dict) else True
            msg = res.get("message") if isinstance(res, dict) else ""
            return {"ok": ok, "msg": msg or (f"已加入 MoviePilot 订阅：{name}" if ok else "添加订阅失败"), "data": res}
        except Exception as e:
            return {"ok": False, "msg": f"添加订阅失败：{e}"}

    def delete_subscribe(self, sub_id):
        try:
            _, res = self._req("DELETE", f"/api/v1/subscribe/{int(sub_id)}", need_jwt=True, timeout=10)
            ok = bool(res.get("success", True)) if isinstance(res, dict) else True
            return {"ok": ok, "msg": (res.get("message") if isinstance(res, dict) else "") or "已取消订阅"}
        except Exception as e:
            return {"ok": False, "msg": f"取消订阅失败：{e}"}

    def search_subscribe_now(self, sub_id):
        try:
            _, res = self._req("GET", f"/api/v1/subscribe/search/{int(sub_id)}", need_jwt=True, timeout=20)
            ok = bool(res.get("success", True)) if isinstance(res, dict) else True
            return {"ok": ok, "msg": (res.get("message") if isinstance(res, dict) else "") or "已触发订阅搜索"}
        except Exception as e:
            return {"ok": False, "msg": f"触发搜索失败：{e}"}

    def download_torrent(self, media_in, torrent_in):
        if not torrent_in:
            return {"ok": False, "msg": "缺少种子信息"}
        body = {"media_in": media_in or {}, "torrent_in": torrent_in}
        try:
            _, res = self._req("POST", "/api/v1/download/", body=body, need_jwt=True, timeout=20)
            ok = bool(res.get("success", True)) if isinstance(res, dict) else True
            return {"ok": ok, "msg": (res.get("message") if isinstance(res, dict) else "") or ("已推送至 MoviePilot 下载" if ok else "推送下载失败")}
        except Exception as e:
            return {"ok": False, "msg": f"推送下载失败：{e}"}

    def fetch_image(self, img_url):
        img_url = (img_url or "").strip()
        if not img_url.startswith(("http://", "https://")):
            raise ValueError("invalid image url")
        with self._lock:
            hit = self._img_cache.get(img_url)
            if hit:
                self._img_cache.move_to_end(img_url)
                return 200, hit[0], hit[1]

        host = (urllib.parse.urlsplit(img_url).hostname or "").lower()
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        use_proxy = False
        if "doubanio.com" in host or "douban.com" in host:
            headers["Referer"] = "https://movie.douban.com/"
        elif "tmdb.org" in host or "bgm.tv" in host or "thetvdb.com" in host:
            use_proxy = True

        def _get(via_proxy):
            if via_proxy and self.proxy_url:
                op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url}))
            else:
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(img_url, headers=headers)
            with op.open(req, timeout=10) as r:
                return r.status, (r.headers.get("Content-Type") or "image/jpeg"), r.read(4 * 1024 * 1024)

        try:
            st, ctype, raw = _get(use_proxy)
        except Exception:
            st, ctype, raw = _get(not use_proxy)

        if st == 200 and raw:
            with self._lock:
                self._img_cache[img_url] = (ctype, raw)
                self._img_cache.move_to_end(img_url)
                while len(self._img_cache) > 200:
                    self._img_cache.popitem(last=False)
        return st, ctype, raw
