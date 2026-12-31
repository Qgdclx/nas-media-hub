(() => {
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const state = {
    view: "home",
    checkedItems: [],
    selectedCheckIdx: new Set(),
    histPage: 1,
    histTotal: 0,
    histPageSize: 20,
    histSelectedIds: new Set(),
    shareConfig: null,
    sysTimer: null,
    proxyTimer: null,
    proxyPollMs: 5000,
    proxyStats: null,
    eventFilter: "all",
    // Tissue
    tissueLoaded: false,
    tissueMode: "ranking",
    tissueItems: [],
    tissueSites: [],
    tissueCurrentDetail: null,
    tissueDetailContext: null,
    siteLoginCtx: null,
    siteCookieTarget: null,
    // MDC
    mdcLoaded: false,
    mdcPage: 1,
    mdcPageSize: 20,
    mdcTotal: 0,
    mdcSelectedIds: new Set(),
    mdcConfig: null,
    // VPN
    vpnStatus: null,
    vpnSelectedGroup: "",
    vpnPinnedNodes: new Set(),
    vpnTestingNodes: new Set(),
    vpnBindNode: "",
    vpnEditProbeId: "",
    vpnSpeedTimer: null,
    vpnSpeedJob: null,
    vpnWasSpeedRunning: false,
    // qBittorrent
    qbStatus: null,
    qbStateFilter: "all",
    qbCatFilter: "",
    qbSort: "speed",
    qbSearch: "",
    qbSelectedHashes: new Set(),
    // MoviePilot
    mpLoaded: false,
    mpFeed: "douban_movie_hot",
    mpRecPage: 1,
    mpRecItems: [],
    mpSearchItems: [],
    mpSearchTorrents: [],
    mpSubs: [],
    mpSites: [],
    mpSelectedSiteIds: new Set(),
    mpSearchStream: null,
    mpDetailStream: null,
    mpDetailItem: null,
    mpDetailTorrents: [],
    mpSearchScope: "all",
    mpDetailScope: "all",
    mpSearchLimit: 30,
    mpDetailLimit: 30,
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtBytes(n, decimals = 2) {
    n = Number(n || 0);
    if (n <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i++;
    }
    return `${n.toFixed(i >= 2 ? decimals : i === 1 ? 1 : 0)} ${units[i]}`;
  }

  function fmtSpeed(bps) {
    bps = Number(bps || 0);
    if (bps < 1024) return `${Math.round(bps)} B/s`;
    if (bps < 1024 * 1024) return `${(bps / 1024).toFixed(1)} KB/s`;
    return `${(bps / 1024 / 1024).toFixed(2)} MB/s`;
  }

  function fmtMbps(bps) {
    const mbps = (Number(bps || 0) * 8) / 1e6;
    if (mbps < 10) return `${mbps.toFixed(2)} Mbps`;
    return `${mbps.toFixed(1)} Mbps`;
  }

  function fmtDuration(sec) {
    sec = Number(sec || 0);
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = Math.floor(sec % 60);
    if (d > 0) return `${d}天 ${h}小时`;
    if (h > 0) return `${h}小时 ${m}分`;
    if (m > 0) return `${m}分 ${s}秒`;
    return `${s}秒`;
  }

  function toast(msg, type = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("#toast-container").appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  function setNativeLinks() {
    const host = location.hostname || "127.0.0.1";
    const tissueUrl = `http://${host}:9193`;
    const mdcUrl = `http://${host}:29208`;
    const qbUrl = `http://${host}:18080`;
    const mpUrl = `http://${host}:23000`;
    ["#link-native-tissue", "#link-tissue-top"].forEach((s) => { const a = $(s); if (a) a.href = tissueUrl; });
    ["#link-native-mdc", "#link-mdc-top"].forEach((s) => { const a = $(s); if (a) a.href = mdcUrl; });
    const qbA = $("#link-qb-top");
    if (qbA) qbA.href = qbUrl;
    const mpA = $("#link-mp-top");
    if (mpA) mpA.href = mpUrl;
  }

  // ================= THEME =================
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("nas_hub_theme", theme);
    const icon = $("#icon-theme");
    if (icon) {
      icon.innerHTML =
        theme === "dark"
          ? `<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>`
          : `<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>`;
    }
  }
  applyTheme(localStorage.getItem("nas_hub_theme") || "light");
  $("#btn-theme-toggle").addEventListener("click", () => {
    applyTheme((document.documentElement.dataset.theme || "light") === "dark" ? "light" : "dark");
  });

  async function api(url, opts = {}) {
    const cfg = { credentials: "same-origin", ...opts };
    if (cfg.body && typeof cfg.body === "object") {
      cfg.headers = { "Content-Type": "application/json", ...(cfg.headers || {}) };
      cfg.body = JSON.stringify(cfg.body);
    }
    const resp = await fetch(url, cfg);
    const data = await resp.json().catch(() => ({ ok: false, msg: `HTTP ${resp.status}` }));
    if (resp.status === 401 && url !== "/api/auth/login") {
      showLogin();
      throw new Error("登录已失效，请重新登录");
    }
    return data;
  }

  function showLogin() {
    $("#app-shell").classList.add("hidden");
    $("#login-overlay").classList.remove("hidden");
    setTimeout(() => $("#login-password").focus(), 50);
  }

  function showApp(authEnabled) {
    $("#login-overlay").classList.add("hidden");
    $("#app-shell").classList.remove("hidden");
    if (authEnabled) $("#btn-logout").classList.remove("hidden");
    setNativeLinks();
    loadOverview();
    loadTransferConfig();
    loadHistory();
    loadProxyStats();
    startTimers();
  }

  // ================= AUTH =================
  async function init() {
    const st = await api("/api/auth/status");
    if (st.authenticated) showApp(st.auth_enabled);
    else showLogin();
  }

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#login-error");
    errEl.classList.add("hidden");
    try {
      const res = await api("/api/auth/login", { method: "POST", body: { password: $("#login-password").value } });
      if (res.ok) {
        $("#login-password").value = "";
        showApp(true);
      } else {
        errEl.textContent = res.msg || "密码错误";
        errEl.classList.remove("hidden");
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  $("#btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    showLogin();
  });

  // ================= VIEW NAVIGATION =================
  function switchView(view) {
    if (state.view === "mp" && view !== "mp") {
      stopMpSearchStream(false);
      stopMpDetailStream(false);
    }
    state.view = view;
    $$(".top-nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view-panel").forEach((p) => p.classList.toggle("active", p.id === `view-${view}`));
    window.scrollTo({ top: 0, behavior: "instant" });
    if (view === "home") loadOverview();
    if (view === "proxy") loadProxyStats();
    if (view === "transfer") loadHistory();
    if (view === "tissue" && !state.tissueLoaded) initTissueView();
    if (view === "mdc") {
      loadMdcStatus();
      loadMdcTasks();
      if (!state.mdcLoaded) {
        state.mdcLoaded = true;
        loadMdcManualJobs();
      }
    }
    if (view === "pipeline") loadPipelineStatus();
    if (view === "vpn") loadVpnStatus();
    if (view === "qb") loadQbStatus();
    if (view === "mp") initMpView();
  }

  $("#btn-go-home").addEventListener("click", () => switchView("home"));
  $$(".top-nav-btn").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $$(".tile-stop-prop").forEach((el) => el.addEventListener("click", (e) => e.stopPropagation()));
  $$("[data-open-view]").forEach((el) => {
    el.addEventListener("click", () => switchView(el.dataset.openView));
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        switchView(el.dataset.openView);
      }
    });
  });

  // ================= TIMERS =================
  function startTimers() {
    if (state.sysTimer) clearInterval(state.sysTimer);
    state.sysTimer = setInterval(() => {
      if (state.view === "home") loadSystemMetrics();
    }, 2000);
    restartProxyTimer();
  }

  function restartProxyTimer() {
    if (state.proxyTimer) clearInterval(state.proxyTimer);
    state.proxyTimer = null;
    if (state.proxyPollMs > 0) {
      state.proxyTimer = setInterval(() => {
        if (state.view === "proxy") loadProxyStats();
        else if (state.view === "home") loadOverview();
        else if (state.view === "pipeline") loadPipelineStatus();
        else if (state.view === "vpn" && !state.vpnSpeedJob?.running) loadVpnStatus();
        else if (state.view === "qb") loadQbStatus();
      }, state.proxyPollMs);
    }
  }

  // ================= HOME HERO & OVERVIEW =================
  async function loadSystemMetrics() {
    try {
      const res = await api("/api/system/metrics");
      if (res.ok && res.system) renderSystemHero(res.system);
    } catch (_) {}
  }

  async function loadOverview() {
    try {
      const res = await api("/api/overview");
      if (!res.ok) return;
      const svcs = res.services || {};
      const cmsOk = svcs.cms?.ok;
      const p = svcs.proxy || {};
      const t = svcs.tissue || {};
      const m = svcs.mdc || {};
      const v = svcs.vpn || {};
      const q = svcs.qb || {};
      const mpSvc = svcs.mp || {};

      $("#pill-cms").className = `svc-dot-pill ${cmsOk ? "ok" : "err"}`;
      $("#pill-proxy").className = `svc-dot-pill ${p.ok ? "ok" : "err"}`;
      $("#pill-tissue").className = `svc-dot-pill ${t.ok ? "ok" : "err"}`;
      $("#pill-mdc").className = `svc-dot-pill ${m.ok ? "ok" : "err"}`;
      if ($("#pill-vpn")) $("#pill-vpn").className = `svc-dot-pill ${v.ok ? "ok" : "err"}`;
      if ($("#pill-qb")) $("#pill-qb").className = `svc-dot-pill ${q.ok ? "ok" : "err"}`;
      if ($("#pill-mp")) $("#pill-mp").className = `svc-dot-pill ${mpSvc.ok ? "ok" : "err"}`;

      if (res.system) renderSystemHero(res.system);

      const idx = res.index || {};
      $("#tile-transfer-count").textContent = `${idx.share_history || 0} 条历史`;
      $("#tile-lib-videos").textContent = `${(idx.total_indexed_videos || 0).toLocaleString()} 部影片`;
      $("#tile-lib-codes").textContent = `${(idx.indexed_codes || 0).toLocaleString()} 番号索引`;

      // Proxy tile
      const pBadge = $("#tile-proxy-badge");
      if (p.ok) {
        pBadge.textContent = `运行中 v${p.version || "2.1"}`;
        pBadge.className = "tile-status-badge ok";
        $("#tile-proxy-counts").textContent = `本机 ${p.local_total || 0} · 外网302 ${p.remote_302 || 0}`;
        $("#tile-proxy-err").textContent = `403: ${p.err_403 || 0}`;
        $("#perf-proxy-brief").textContent = `strm-proxy 缓存 ${p.cached_blocks || 0} / ${p.max_cache_blocks || 48} 块 · 403: ${p.err_403 || 0}`;
      } else {
        pBadge.textContent = "离线";
        pBadge.className = "tile-status-badge err";
        $("#perf-proxy-brief").textContent = "strm-proxy 离线";
      }

      // Tissue tile
      const tBadge = $("#tile-tissue-badge");
      if (t.ok) {
        tBadge.textContent = `v${t.version || "1.x"}`;
        tBadge.className = "tile-status-badge ok";
        $("#tile-tissue-sites").textContent = `${t.sites_enabled || 0} 个启用站点`;
        $("#tile-tissue-subs").textContent = `${t.subscribes_active || 0} 订阅中 / 共 ${t.subscribes || 0}`;
      } else {
        tBadge.textContent = "离线";
        tBadge.className = "tile-status-badge err";
      }

      // MDC tile
      const mBadge = $("#tile-mdc-badge");
      const mc = m.counts || {};
      if (m.ok) {
        mBadge.textContent = mc.running > 0 ? `刮削中 (${mc.running})` : "运行中";
        mBadge.className = "tile-status-badge ok";
        $("#tile-mdc-counts").textContent = `成功 ${mc.success || 0} · 失败 ${mc.failed || 0}`;
        $("#tile-mdc-watch").textContent = m.config?.watcher_enabled ? "目录监控开启" : "手动模式";
      } else {
        mBadge.textContent = "离线";
        mBadge.className = "tile-status-badge err";
      }

      // Pipeline Guardian tile
      const pp = res.pipeline || {};
      const ppBadge = $("#tile-pipe-badge");
      if (ppBadge) {
        const issues = (pp.missing_meta_count || 0) + (pp.video_downgrades_count || 0);
        if (!pp.enabled) {
          ppBadge.textContent = "已暂停";
          ppBadge.className = "tile-status-badge";
        } else if (pp.phase && pp.phase !== "idle") {
          ppBadge.textContent = "编排执行中";
          ppBadge.className = "tile-status-badge ok";
        } else if (issues > 0) {
          ppBadge.textContent = `待修复 ${issues} 项`;
          ppBadge.className = "tile-status-badge err";
        } else {
          ppBadge.textContent = "守护中 · 正常";
          ppBadge.className = "tile-status-badge ok";
        }
      }

      // VPN tile (#7)
      const vBadge = $("#tile-vpn-badge");
      if (vBadge) {
        if (v.ok) {
          const lampTxt = v.active_ms > 0 ? `${v.active_ms} ms` : "待测速";
          vBadge.textContent = v.active_node ? `${v.active_node} · ${lampTxt}` : lampTxt;
          vBadge.className = `tile-status-badge ${v.active_lamp === "red" ? "err" : "ok"}`;
          $("#tile-vpn-speed").textContent = `↓ ${fmtSpeed(v.rx_bps)} · ↑ ${fmtSpeed(v.tx_bps)}`;
          $("#tile-vpn-count").textContent = `${v.nodes_count || 0} 节点 · ${v.probes_online || 0}/${v.probes_total || 0} 探针`;
        } else {
          vBadge.textContent = "离线";
          vBadge.className = "tile-status-badge err";
        }
      }

      // qBittorrent tile (#8)
      const qBadge = $("#tile-qb-badge");
      if (qBadge) {
        if (q.ok) {
          qBadge.textContent = q.version || "在线";
          qBadge.className = `tile-status-badge ${q.errored > 0 ? "err" : "ok"}`;
          $("#tile-qb-speed").textContent = `↓ ${fmtSpeed(q.dl_speed)} · ↑ ${fmtSpeed(q.up_speed)}`;
          $("#tile-qb-count").textContent = `${q.total || 0} 任务 · ${q.seeding || 0} 做种${q.downloading > 0 ? ` · ${q.downloading} 下载` : ""}`;
        } else {
          qBadge.textContent = "离线";
          qBadge.className = "tile-status-badge err";
        }
      }

      // MoviePilot tile (#9)
      const mpBadge = $("#tile-mp-badge");
      if (mpBadge) {
        if (mpSvc.ok) {
          mpBadge.textContent = "在线";
          mpBadge.className = "tile-status-badge ok";
          $("#tile-mp-subs").textContent = `${mpSvc.subscribes || 0} 条订阅`;
        } else {
          mpBadge.textContent = "离线";
          mpBadge.className = "tile-status-badge err";
        }
      }
    } catch (_) {}
  }

  function renderSparkline(values, colorVar, maxOverride = null) {
    if (!values || values.length < 2) return "";
    const W = 88, H = 28, pad = 2;
    const maxV = maxOverride != null ? maxOverride : Math.max(10, ...values);
    const pts = values
      .map((v, i) => {
        const x = pad + (i / (values.length - 1)) * (W - pad * 2);
        const y = H - pad - (Math.min(v, maxV) / maxV) * (H - pad * 2);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" preserveAspectRatio="none">
      <polyline fill="none" stroke="${colorVar}" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />
    </svg>`;
  }

  function renderDualNetSpark(history) {
    if (!history || history.length < 2) return "";
    const W = 240, H = 26, pad = 2;
    const maxV = Math.max(1024, ...history.map((p) => Math.max(p.rx || 0, p.tx || 0)));
    const mk = (key) =>
      history
        .map((p, i) => {
          const x = pad + (i / (history.length - 1)) * (W - pad * 2);
          const y = H - pad - ((p[key] || 0) / maxV) * (H - pad * 2);
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        })
        .join(" ");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" preserveAspectRatio="none">
      <polyline fill="none" stroke="var(--green)" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${mk("rx")}" />
      <polyline fill="none" stroke="var(--teal)" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="3 2" points="${mk("tx")}" />
    </svg>`;
  }

  function renderSystemHero(sys) {
    const cpu = sys.cpu || {};
    const mem = sys.memory || {};
    const net = sys.network || {};
    const disk = sys.disk || {};
    const hist = sys.history || [];

    $("#perf-host-meta").textContent = `${cpu.model || "NAS"} · ${cpu.cores || 4} 核`;
    $("#perf-uptime").textContent = `已运行 ${fmtDuration(sys.uptime_sec)}`;

    $("#perf-cpu-pct").textContent = `${Number(cpu.percent || 0).toFixed(1)}%`;
    $("#bar-cpu").style.width = `${Math.min(100, cpu.percent || 0)}%`;
    $("#perf-cpu-temp").textContent = cpu.temp_c != null ? `${cpu.temp_c} °C` : "-- °C";
    const ld = cpu.load || [0, 0, 0];
    $("#perf-cpu-load").textContent = `负载 ${ld[0].toFixed(2)} / ${ld[1].toFixed(2)} / ${ld[2].toFixed(2)}`;
    $("#spark-cpu").innerHTML = renderSparkline(hist.map((p) => p.cpu || 0), "var(--ink)", 100);

    $("#perf-mem-pct").textContent = `${Number(mem.percent || 0).toFixed(1)}%`;
    $("#bar-mem").style.width = `${Math.min(100, mem.percent || 0)}%`;
    $("#perf-mem-avail").textContent = `可用 ${fmtBytes(mem.avail_bytes, 1)}`;
    $("#perf-mem-ratio").textContent = `${fmtBytes(mem.used_bytes, 1)} / ${fmtBytes(mem.total_bytes, 1)}`;
    $("#perf-mem-cache").textContent = `页缓存 ${fmtBytes(mem.cached_bytes, 1)}`;

    $("#perf-net-iface").textContent = (net.ifaces || []).join(", ") || "物理网卡";
    $("#perf-net-rx").textContent = fmtSpeed(net.rx_bps);
    $("#perf-net-tx").textContent = fmtSpeed(net.tx_bps);
    $("#spark-net").innerHTML = renderDualNetSpark(hist);

    $("#perf-disk-pct").textContent = `${Number(disk.percent || 0).toFixed(1)}%`;
    $("#perf-disk-used").textContent = fmtBytes(disk.used_bytes, 1);
    $("#perf-disk-total").textContent = `/ ${fmtBytes(disk.total_bytes, 1)}`;
    $("#bar-disk").style.width = `${Math.min(100, disk.percent || 0)}%`;
  }

  // ================= HOME QUICK ACTIONS =================
  async function doRefreshIndex(btn) {
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/library/refresh", { method: "POST" });
      if (res.ok) {
        toast(`本地查重索引已刷新：${res.stats.total_indexed_videos} 部影片 (${res.stats.refresh_ms}ms)`);
        loadOverview();
      }
    } catch (e) {
      toast(e.message, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function doSyncLift(btn) {
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/transfer/sync", { method: "POST" });
      toast(res.msg || (res.ok ? "CMS 增量同步已触发" : "触发失败"), res.ok ? "ok" : "err");
    } catch (e) {
      toast(e.message, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function openConfigModal() {
    const c = state.shareConfig || {};
    $("#cfg-dir-cid").value = c.SHARE_DOWN_DIR_CID || "";
    $("#cfg-dir-path").value = c.SHARE_DOWN_DIR_PATH || "";
    $("#cfg-auto-tidy").value = c.AUTO_TIDY_AFTER_SAVE || "NO";
    $("#config-modal").classList.remove("hidden");
  }

  $("#home-btn-sync").addEventListener("click", (e) => doSyncLift(e.currentTarget));
  $("#home-btn-reindex").addEventListener("click", (e) => doRefreshIndex(e.currentTarget));
  $("#home-btn-diagnose").addEventListener("click", (e) => runDiagnose(e.currentTarget, true));
  $("#btn-close-diag-modal").addEventListener("click", () => $("#diagnose-modal").classList.add("hidden"));
  $("#btn-refresh-index").addEventListener("click", (e) => doRefreshIndex(e.currentTarget));

  // ================= MODULE A: TISSUE DISCOVER & SUBSCRIBE =================
  function bindSubtabs(containerSel, panePrefix, onSwitch) {
    $$(`${containerSel} .subtab-btn`).forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.subtab;
        $$(`${containerSel} .subtab-btn`).forEach((b) => b.classList.toggle("active", b === btn));
        $$(`[id^="${panePrefix}"]`).forEach((p) => p.classList.toggle("active", p.id === `${panePrefix}${key}`));
        if (onSwitch) onSwitch(key);
      });
    });
  }

  bindSubtabs("#tissue-subtabs", "tissue-pane-", (key) => {
    if (key === "subscribes") loadTissueSubscribes();
    if (key === "schedules") loadTissueSchedules();
    if (key === "sites") loadTissueSites();
  });

  async function initTissueView() {
    state.tissueLoaded = true;
    try {
      const sRes = await api("/api/tissue/sites");
      if (sRes.ok && sRes.data.length) {
        state.tissueSites = sRes.data;
        const rankSites = sRes.data.filter((s) => s.supports_ranking && s.status === 1);
        if (rankSites.length) {
          $("#tissue-site-select").innerHTML = rankSites
            .map((s) => `<option value="${s.id}">${esc(s.name || s.spider_key)}</option>`)
            .join("");
        }
      }
    } catch (_) {}
    loadTissueRanking(false);
  }

  function hubStatusBadge(hs) {
    if (!hs) return "";
    if (hs.in_library) return `<span class="badge badge-green">库中已有</span>`;
    if (hs.in_history) return `<span class="badge badge-amber">历史已转存</span>`;
    return `<span class="badge badge-neutral">未入库</span>`;
  }

  function tissueCoverSrc(url) {
    if (!url) return "";
    return `/api/tissue/image?url=${encodeURIComponent(url)}&type=cover`;
  }

  async function loadTissueRanking(refresh = false) {
    state.tissueMode = "ranking";
    $("#btn-tissue-back-rank").classList.add("hidden");
    const siteId = $("#tissue-site-select").value;
    const vtype = $("#tissue-type-select").value;
    const cycle = $("#tissue-cycle-select").value;
    $("#tissue-discover-meta").textContent = "正在从 Tissue 拉取榜单并比对 NAS 媒体库...";
    $("#tissue-poster-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">加载中...</div>`;
    try {
      const res = await api(
        `/api/tissue/ranking?site_id=${siteId}&video_type=${encodeURIComponent(vtype)}&cycle=${encodeURIComponent(cycle)}&refresh=${refresh ? 1 : 0}`
      );
      if (!res.ok) {
        $("#tissue-discover-meta").textContent = `加载失败：${res.msg || "未知错误"}`;
        $("#tissue-poster-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">${esc(res.msg || "加载失败")}</div>`;
        return;
      }
      state.tissueItems = res.data || [];
      renderTissueGrid();
    } catch (e) {
      $("#tissue-discover-meta").textContent = `加载异常：${e.message}`;
    }
  }

  async function searchTissueVideos() {
    const q = $("#tissue-search-input").value.trim();
    if (!q) return toast("请输入番号搜索", "warn");
    state.tissueMode = "search";
    $("#btn-tissue-back-rank").classList.remove("hidden");
    $("#tissue-discover-meta").textContent = `正在全站搜索「${q}」...`;
    $("#tissue-poster-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">搜索中（需请求站点，请稍候）...</div>`;
    try {
      const res = await api(`/api/tissue/search?num=${encodeURIComponent(q)}`);
      if (!res.ok) {
        $("#tissue-discover-meta").textContent = `搜索失败：${res.msg || "未找到"}`;
        $("#tissue-poster-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">${esc(res.msg || "无结果")}</div>`;
        return;
      }
      state.tissueItems = res.data || [];
      renderTissueGrid(q);
    } catch (e) {
      $("#tissue-discover-meta").textContent = `搜索异常：${e.message}`;
    }
  }

  function renderTissueGrid(searchQuery = "") {
    const hideOwned = $("#chk-tissue-hide-owned").checked;
    const all = state.tissueItems || [];
    const ownedCount = all.filter((x) => x.hub_status?.in_library || x.hub_status?.in_history).length;
    const shown = hideOwned ? all.filter((x) => !x.hub_status?.in_library && !x.hub_status?.in_history) : all;

    $("#tissue-discover-meta").innerHTML =
      (state.tissueMode === "search" ? `搜索「<strong>${esc(searchQuery)}</strong>」` : "当前榜单") +
      ` · 共 <strong>${all.length}</strong> 部 · 库中/历史已有 <strong>${ownedCount}</strong> 部 · 显示 <strong>${shown.length}</strong> 部`;

    if (!shown.length) {
      $("#tissue-poster-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">暂无符合条件的影片</div>`;
      return;
    }

    $("#tissue-poster-grid").innerHTML = shown
      .map((it, idx) => {
        const hs = it.hub_status || {};
        const siteId = it.source?.site_id || Number($("#tissue-site-select").value) || 2;
        const siteName = it.source?.site_name || "";
        return `<article class="poster-card" data-tissue-idx="${idx}" data-site="${siteId}" data-num="${esc(it.num)}" data-url="${esc(it.url)}">
          <div class="poster-cover-wrap">
            ${it.cover ? `<img loading="lazy" src="${tissueCoverSrc(it.cover)}" alt="${esc(it.num)}" />` : ""}
            <div class="poster-badge-tl">
              ${hubStatusBadge(hs)}
              ${it.isZh ? `<span class="badge badge-teal">中字</span>` : ""}
            </div>
            ${siteName ? `<div class="poster-badge-tr"><span class="badge badge-ink">${esc(siteName)}</span></div>` : ""}
          </div>
          <div class="poster-info">
            <div class="poster-num-row">
              <span class="poster-num">${esc(it.num || "未知番号")}</span>
              ${it.rank ? `<span class="poster-rank">★ ${Number(it.rank).toFixed(2)}</span>` : ""}
            </div>
            <div class="poster-title" title="${esc(it.title)}">${esc(it.title || "")}</div>
            <div class="poster-foot">
              <span>${esc(it.publish_date || "")}</span>
              <span>点击查看磁力 →</span>
            </div>
          </div>
        </article>`;
      })
      .join("");

    $$(".poster-card").forEach((card) => {
      card.addEventListener("click", () => {
        openTissueDetail(Number(card.dataset.site), card.dataset.num, card.dataset.url);
      });
    });
  }

  async function openTissueDetail(siteId, num, url) {
    state.tissueDetailContext = { siteId, num, url };
    $("#tissue-detail-title").textContent = `${num} · 详情与磁力`;
    $("#tissue-detail-body").innerHTML = `<div class="empty-cell">正在抓取 ${esc(num)} 详情、磁力与 JavDB 评论...</div>`;
    $("#tissue-detail-modal").classList.remove("hidden");
    try {
      const q = new URLSearchParams({ site_id: String(siteId), num, url });
      const res = await api(`/api/tissue/detail?${q.toString()}`);
      if (!res.ok || !res.data) {
        $("#tissue-detail-body").innerHTML = `<div class="empty-cell">加载详情失败：${esc(res.msg || "请稍后重试")}</div>`;
        return;
      }
      state.tissueCurrentDetail = res.data;
      renderTissueDetailModal(res.data);

      // If opened from non-JavDB site and no comments present, auto-fetch JavDB comments in background
      const srcKey = res.data.source?.spider_key || "";
      const existingComments = flattenComments(res.data.comments);
      if (srcKey !== "javdb" && existingComments.length === 0) {
        loadFallbackJavdbComments(res.data.num || num, res.data);
      }
    } catch (e) {
      $("#tissue-detail-body").innerHTML = `<div class="empty-cell">加载异常：${esc(e.message)}</div>`;
    }
  }

  function flattenComments(commentGroups) {
    const out = [];
    for (const grp of commentGroups || []) {
      if (grp && Array.isArray(grp.items)) {
        for (const it of grp.items) {
          out.push({ ...it, _source: grp.source?.site_name || "JavDB" });
        }
      }
    }
    return out;
  }

  function renderStars(score) {
    const n = Math.max(0, Math.min(5, Math.round(Number(score || 0))));
    if (!n) return "";
    return "★".repeat(n) + "☆".repeat(5 - n);
  }

  function buildCommentsHtml(comments, javdbLoggedIn, javdbSiteId, loadingFallback = false) {
    if (loadingFallback) {
      return `<div class="comment-empty-box">正在从 JavDB 同步评论...</div>`;
    }
    if (!comments.length) {
      return `<div class="comment-empty-box">
        <div>${javdbLoggedIn ? "JavDB 暂无该片评论" : "暂无评论（部分影片评论与磁力需登录 JavDB 后可见）"}</div>
        ${!javdbLoggedIn ? `<button class="btn btn-secondary btn-sm btn-open-javdb-login" data-site-id="${javdbSiteId}">登录 JavDB</button>` : ""}
      </div>`;
    }
    return `<div class="comment-list">${comments
      .map(
        (c) => `<div class="comment-card">
          <div class="comment-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <span class="comment-author">${esc(c.name || "匿名用户")}</span>
              ${c.score ? `<span class="comment-stars" title="${c.score} 分">${renderStars(c.score)}</span>` : ""}
            </div>
            <div class="comment-meta">
              ${c.publish_date ? `<span>${esc(c.publish_date)}</span>` : ""}
              ${c.likes != null ? `<span>赞 ${c.likes}</span>` : ""}
            </div>
          </div>
          <div class="comment-body">${esc(c.content || "")}</div>
        </div>`
      )
      .join("")}</div>`;
  }

  async function loadFallbackJavdbComments(num, detailObj) {
    const box = $("#detail-comments-wrap");
    if (box) box.innerHTML = buildCommentsHtml([], detailObj.javdb_logged_in, detailObj.javdb_site_id || 2, true);
    try {
      const res = await api(`/api/tissue/javdb-comments?num=${encodeURIComponent(num)}`);
      if (state.tissueCurrentDetail !== detailObj) return;
      const items = res.ok && Array.isArray(res.items) ? res.items : [];
      detailObj._javdbComments = items;
      const cntEl = $("#detail-comments-count");
      if (cntEl) cntEl.textContent = String(items.length);
      if (box) {
        box.innerHTML = buildCommentsHtml(items, detailObj.javdb_logged_in, detailObj.javdb_site_id || 2, false);
        bindDetailLoginTriggers();
      }
    } catch (_) {
      if (box) {
        box.innerHTML = buildCommentsHtml([], detailObj.javdb_logged_in, detailObj.javdb_site_id || 2, false);
        bindDetailLoginTriggers();
      }
    }
  }

  function bindDetailLoginTriggers() {
    $$(".btn-open-javdb-login").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sid = Number(btn.dataset.siteId || 2);
        openSiteLoginModal(sid, () => {
          if (state.tissueDetailContext) {
            const c = state.tissueDetailContext;
            openTissueDetail(c.siteId, c.num, c.url);
          }
        });
      });
    });
  }

  function renderTissueDetailModal(d) {
    const hs = d.hub_status || {};
    const actors = (d.actors || []).map((a) => (typeof a === "string" ? a : a.name)).filter(Boolean);
    const tags = (d.tags || []).slice(0, 12);
    const downloads = d.downloads || [];
    const comments = d._javdbComments || flattenComments(d.comments);
    const javdbSiteId = d.javdb_site_id || 2;
    const javdbLoggedIn = !!d.javdb_logged_in;

    let dedupBanner = "";
    if (hs.in_library) {
      dedupBanner = `<div class="match-box" style="margin-bottom:14px">
        <strong style="color:var(--red)">媒体库中已存在此番号</strong>
        ${(hs.lib_matches || []).map((m) => `<div class="match-row"><span class="badge badge-neutral">${fmtBytes(m.size)}</span><span class="match-path">${esc(m.path)}</span></div>`).join("")}
      </div>`;
    } else if (hs.in_history) {
      dedupBanner = `<div class="match-box hist" style="margin-bottom:14px">
        <strong style="color:var(--amber)">CMS 转存历史中已存在此番号</strong>
        ${(hs.hist_matches || []).map((h) => `<div class="match-row">#${h.id} · ${esc(h.create_time)}</div>`).join("")}
      </div>`;
    }

    const dlHtml = downloads.length
      ? downloads
          .map((dl, i) => {
            const canPush = !!dl.valid_link;
            return `<div class="magnet-row">
              <div class="magnet-info">
                <div class="magnet-name">${esc(dl.name || d.num)}</div>
                <div class="magnet-meta">
                  ${dl.size ? `<span class="badge badge-neutral">${esc(dl.size)}</span>` : ""}
                  ${dl.is_hd ? `<span class="badge badge-teal">HD</span>` : ""}
                  ${dl.is_zh ? `<span class="badge badge-green">中字</span>` : ""}
                  ${dl.is_uncensored ? `<span class="badge badge-amber">无码</span>` : ""}
                  ${dl.in_history_hash ? `<span class="badge badge-red">历史已有此磁力</span>` : ""}
                  <span>${esc(dl.publish_date || "")}</span>
                  <span>${esc(dl.source?.site_name || "")}</span>
                </div>
              </div>
              <div>
                ${
                  canPush
                    ? `<button class="btn btn-primary btn-sm btn-push-cms" data-dl-idx="${i}">转存到 CMS</button>`
                    : `<button class="btn btn-ghost btn-sm btn-open-javdb-login" data-site-id="${dl.source?.site_id || javdbSiteId}" title="点击登录站点解锁此磁力">需站点登录 →</button>`
                }
              </div>
            </div>`;
          })
          .join("")
      : `<div class="empty-cell">当前站点未返回可用磁力，可点击上方「跨站再搜磁力」</div>`;

    $("#tissue-detail-body").innerHTML = `
      ${dedupBanner}
      <div class="detail-hero">
        ${d.cover ? `<img class="detail-cover" src="${tissueCoverSrc(d.cover)}" alt="${esc(d.num)}" />` : ""}
        <div class="detail-meta-list">
          <div style="font-size:15px;font-weight:650;line-height:1.4">${esc(d.title || d.num)}</div>
          <div class="detail-meta-row"><strong>番号：</strong>${esc(d.num)} ${hubStatusBadge(hs)}</div>
          ${actors.length ? `<div class="detail-meta-row"><strong>演员：</strong>${esc(actors.join(" / "))}</div>` : ""}
          <div class="detail-meta-row"><strong>发行：</strong>${esc(d.premiered || "-")} · <strong>时长：</strong>${esc(d.runtime ? d.runtime + " 分钟" : "-")} · <strong>评分：</strong>${esc(d.rating || "-")}</div>
          ${d.studio ? `<div class="detail-meta-row"><strong>片商：</strong>${esc(d.studio)}</div>` : ""}
          ${tags.length ? `<div class="tag-wrap">${tags.map((t) => `<span class="badge badge-neutral">${esc(t)}</span>`).join("")}</div>` : ""}
          <div class="btn-row" style="margin-top:10px">
            <button class="btn btn-secondary btn-sm" id="btn-detail-subscribe">加入 Tissue 订阅</button>
            <button class="btn btn-ghost btn-sm" id="btn-detail-more-magnets">跨站再搜磁力</button>
            ${!javdbLoggedIn ? `<button class="btn btn-ghost btn-sm btn-open-javdb-login" data-site-id="${javdbSiteId}">登录 JavDB</button>` : ""}
          </div>
        </div>
      </div>
      <div class="detail-tabs-bar">
        <div class="detail-tabs" id="detail-tabs">
          <button type="button" class="detail-tab-btn active" data-dtab="magnets">可用磁力列表 (${downloads.length})</button>
          <button type="button" class="detail-tab-btn" data-dtab="comments">JavDB 评论 (<span id="detail-comments-count">${comments.length}</span>)</button>
        </div>
        ${javdbLoggedIn ? `<span class="badge badge-green">JavDB 已登录</span>` : `<span class="hint-text">未登录 JavDB</span>`}
      </div>
      <div id="detail-pane-magnets" class="detail-tab-pane active">
        <div class="magnet-list" id="detail-magnet-list">${dlHtml}</div>
      </div>
      <div id="detail-pane-comments" class="detail-tab-pane">
        <div id="detail-comments-wrap">${buildCommentsHtml(comments, javdbLoggedIn, javdbSiteId, false)}</div>
      </div>
    `;

    bindDetailLoginTriggers();
    $$("#detail-tabs .detail-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.dtab;
        $$("#detail-tabs .detail-tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        $("#detail-pane-magnets").classList.toggle("active", key === "magnets");
        $("#detail-pane-comments").classList.toggle("active", key === "comments");
      });
    });

    $("#btn-detail-subscribe").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      const res = await api("/api/tissue/subscribes", {
        method: "POST",
        body: {
          num: d.num,
          title: d.title || d.num,
          cover: d.cover || "",
          actors: actors.join(", "),
          premiered: d.premiered || null,
          is_hd: true,
          is_zh: false,
          is_uncensored: false,
        },
      });
      toast(res.msg || (res.ok ? "已加入订阅" : "订阅失败"), res.ok ? "ok" : "err");
      if (res.ok) btn.textContent = "已加入订阅";
      else btn.disabled = false;
    });

    $("#btn-detail-more-magnets").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "跨站检索中...";
      try {
        const res = await api(`/api/tissue/magnets?num=${encodeURIComponent(d.num)}`);
        if (res.ok && res.data && Array.isArray(res.data.downloads) && res.data.downloads.length) {
          const merged = [...downloads];
          const seen = new Set(merged.map((x) => x.magnet));
          for (const item of res.data.downloads) {
            if (!seen.has(item.magnet)) {
              seen.add(item.magnet);
              merged.push(item);
            }
          }
          d.downloads = merged;
          renderTissueDetailModal(d);
          toast(`跨站补充完成，共 ${merged.length} 条源`);
        } else {
          toast("未发现更多磁力源", "warn");
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "跨站再搜磁力";
      }
    });

    $$(".btn-push-cms").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dl = downloads[Number(btn.dataset.dlIdx)];
        if (!dl || !dl.magnet) return;
        const already = hs.in_library || hs.in_history || dl.in_history_hash;
        if (already && !confirm(`检测到 ${d.num} 已在媒体库或历史队列中，确定仍要强制推送到 CMS 转存吗？`)) return;
        btn.disabled = true;
        btn.textContent = "提交中...";
        try {
          const res = await api("/api/transfer/submit", {
            method: "POST",
            body: { items: [{ url: dl.magnet, hint: d.num, force: Boolean(already) }] },
          });
          const r0 = (res.results || [])[0];
          if (r0 && r0.status === "ok") {
            btn.textContent = "已提交 CMS";
            toast(`已推送 ${d.num} 到 CMS 转存：${r0.msg}`);
            loadOverview();
          } else {
            btn.disabled = false;
            btn.textContent = "转存到 CMS";
            toast((r0 && r0.msg) || res.msg || "提交失败", "err");
          }
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "转存到 CMS";
          toast(err.message, "err");
        }
      });
    });
  }

  $("#btn-close-tissue-detail").addEventListener("click", () => $("#tissue-detail-modal").classList.add("hidden"));
  $("#btn-tissue-refresh").addEventListener("click", () => loadTissueRanking(true));
  $("#tissue-site-select").addEventListener("change", () => loadTissueRanking(false));
  $("#tissue-type-select").addEventListener("change", () => loadTissueRanking(false));
  $("#tissue-cycle-select").addEventListener("change", () => loadTissueRanking(false));
  $("#chk-tissue-hide-owned").addEventListener("change", () => renderTissueGrid($("#tissue-search-input").value.trim()));
  $("#btn-tissue-search").addEventListener("click", searchTissueVideos);
  $("#tissue-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") searchTissueVideos(); });
  $("#btn-tissue-back-rank").addEventListener("click", () => loadTissueRanking(false));

  async function loadTissueSubscribes() {
    try {
      const res = await api("/api/tissue/subscribes");
      const active = res.active || [];
      const hist = res.history || [];
      $("#sub-active-count").textContent = String(active.length);
      $("#sub-hist-count").textContent = String(hist.length);

      $("#sub-active-tbody").innerHTML = active.length
        ? active
            .map(
              (s) => `<tr>
                <td class="mono"><strong>${esc(s.num)}</strong></td>
                <td><div class="truncate" title="${esc(s.title)}">${esc(s.title || s.num)}</div></td>
                <td>
                  ${s.is_hd ? `<span class="badge badge-teal">HD</span>` : ""}
                  ${s.is_zh ? `<span class="badge badge-green">中字</span>` : ""}
                  ${s.is_uncensored ? `<span class="badge badge-amber">无码</span>` : ""}
                </td>
                <td>${hubStatusBadge(s.hub_status)}</td>
                <td><button class="btn btn-danger btn-sm btn-sub-del" data-id="${s.id}">删除</button></td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="5" class="empty-cell">暂无进行中的订阅</td></tr>`;

      $("#sub-hist-tbody").innerHTML = hist.length
        ? hist
            .map(
              (s) => `<tr>
                <td class="mono"><strong>${esc(s.num)}</strong></td>
                <td><div class="truncate" title="${esc(s.title)}">${esc(s.title || s.num)}</div></td>
                <td>${hubStatusBadge(s.hub_status)}</td>
                <td>
                  <button class="btn btn-secondary btn-sm btn-sub-resub" data-id="${s.id}">重新订阅</button>
                  <button class="btn btn-ghost btn-sm btn-sub-del" data-id="${s.id}">删除</button>
                </td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="4" class="empty-cell">暂无历史订阅</td></tr>`;

      $$(".btn-sub-del").forEach((b) =>
        b.addEventListener("click", async () => {
          if (!confirm("确定删除此订阅记录吗？")) return;
          const r = await api("/api/tissue/subscribes/delete", { method: "POST", body: { id: Number(b.dataset.id) } });
          toast(r.msg || "已删除", r.ok ? "ok" : "err");
          loadTissueSubscribes();
        })
      );
      $$(".btn-sub-resub").forEach((b) =>
        b.addEventListener("click", async () => {
          const r = await api("/api/tissue/subscribes/resubscribe", { method: "POST", body: { id: Number(b.dataset.id) } });
          toast(r.msg || "已重新订阅", r.ok ? "ok" : "err");
          loadTissueSubscribes();
        })
      );
    } catch (e) {
      toast(e.message, "err");
    }
  }

  $("#btn-sub-add").addEventListener("click", async () => {
    const num = $("#sub-add-num").value.trim();
    if (!num) return toast("请输入要订阅的番号", "warn");
    const res = await api("/api/tissue/subscribes", {
      method: "POST",
      body: {
        num,
        is_hd: $("#sub-add-hd").checked,
        is_zh: $("#sub-add-zh").checked,
        is_uncensored: $("#sub-add-uncensored").checked,
      },
    });
    toast(res.msg || (res.ok ? "订阅添加成功" : "添加失败"), res.ok ? "ok" : "err");
    if (res.ok) {
      $("#sub-add-num").value = "";
      loadTissueSubscribes();
      loadOverview();
    }
  });
  $("#btn-sub-refresh").addEventListener("click", loadTissueSubscribes);

  async function loadTissueSchedules() {
    const res = await api("/api/tissue/schedules");
    const rows = res.data || [];
    $("#tissue-sched-tbody").innerHTML = rows.length
      ? rows
          .map(
            (s) => `<tr>
              <td><strong>${esc(s.name)}</strong></td>
              <td class="mono">${esc(s.key)}</td>
              <td>${s.status ? `<span class="badge badge-teal">运行中</span>` : `<span class="badge badge-neutral">空闲</span>`}</td>
              <td class="mono">${esc(String(s.next_run_time || "-").replace("T", " ").slice(0, 19))}</td>
              <td><button class="btn btn-secondary btn-sm btn-fire-sched" data-key="${esc(s.key)}">立即执行</button></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="empty-cell">暂无任务</td></tr>`;

    $$(".btn-fire-sched").forEach((b) =>
      b.addEventListener("click", async () => {
        b.disabled = true;
        const r = await api("/api/tissue/schedules/fire", { method: "POST", body: { key: b.dataset.key } });
        toast(r.msg || "已触发", r.ok ? "ok" : "err");
        setTimeout(() => { b.disabled = false; loadTissueSchedules(); }, 1500);
      })
    );
  }
  $("#btn-sched-refresh").addEventListener("click", loadTissueSchedules);

  // ================= TISSUE SITE LOGIN & COOKIE MANAGEMENT =================
  async function loadTissueSites() {
    try {
      const res = await api("/api/tissue/sites");
      const rows = res.data || [];
      state.tissueSites = rows;
      $("#tissue-sites-tbody").innerHTML = rows.length
        ? rows
            .map((s) => {
              const caps = [];
              if (s.supports_ranking) caps.push(`<span class="badge badge-neutral">榜单</span>`);
              if (s.supports_login) caps.push(`<span class="badge badge-teal">支持登录</span>`);
              if (s.supports_comments) caps.push(`<span class="badge badge-neutral">评论</span>`);
              return `<tr>
                <td class="mono">#${s.priority ?? "-"}</td>
                <td><strong>${esc(s.name || s.spider_key)}</strong><div class="sub-path">${esc(s.spider_key)}</div></td>
                <td>${s.status ? `<span class="badge badge-green">已启用</span>` : `<span class="badge badge-neutral">已停用</span>`}</td>
                <td>${s.has_cookie ? `<span class="badge badge-green">已登录 / 有 Cookie</span>` : `<span class="badge badge-amber">未登录</span>`}</td>
                <td>
                  <div style="display:flex;gap:4px;flex-wrap:wrap">${caps.join("")}</div>
                  ${s.alternate_host ? `<div class="sub-path">备用：${esc(s.alternate_host)}</div>` : ""}
                </td>
                <td>
                  <div class="filter-bar">
                    ${s.supports_login ? `<button class="btn btn-primary btn-sm btn-site-login" data-id="${s.id}">账号登录</button>` : ""}
                    <button class="btn btn-secondary btn-sm btn-site-cookie" data-id="${s.id}">Cookie / 设置</button>
                  </div>
                </td>
              </tr>`;
            })
            .join("")
        : `<tr><td colspan="6" class="empty-cell">暂无站点数据</td></tr>`;

      $$(".btn-site-login").forEach((b) =>
        b.addEventListener("click", () => openSiteLoginModal(Number(b.dataset.id), loadTissueSites))
      );
      $$(".btn-site-cookie").forEach((b) =>
        b.addEventListener("click", () => {
          const siteObj = state.tissueSites.find((x) => x.id === Number(b.dataset.id));
          if (siteObj) openSiteCookieModal(siteObj, loadTissueSites);
        })
      );
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function fetchSiteLoginCaptcha(siteId) {
    $("#sl-status").textContent = "正在从站点获取登录页与验证码...";
    $("#sl-captcha-img").removeAttribute("src");
    $("#sl-captcha").value = "";
    try {
      const res = await api(`/api/tissue/site/login-page?site_id=${siteId}`);
      if (!res.ok || !res.data) {
        $("#sl-status").textContent = `获取验证码失败：${res.msg || "请检查代理或稍后重试"}`;
        return;
      }
      state.siteLoginCtx.cookies = res.data.cookies || "";
      state.siteLoginCtx.authenticity_token = res.data.authenticity_token || "";
      const mime = res.data.captcha_mime || "image/gif";
      if (res.data.captcha) {
        $("#sl-captcha-img").src = `data:${mime};base64,${res.data.captcha}`;
      }
      $("#sl-status").textContent = "请输入账号、密码与上方图形验证码";
    } catch (e) {
      $("#sl-status").textContent = `获取验证码失败：${e.message}`;
    }
  }

  function openSiteLoginModal(siteId, onSuccess) {
    const siteObj = state.tissueSites.find((x) => x.id === siteId);
    $("#site-login-title").textContent = `${siteObj?.name || "JavDB"} 站点登录`;
    state.siteLoginCtx = { siteId, cookies: "", authenticity_token: "", onSuccess };
    $("#sl-password").value = "";
    $("#sl-captcha").value = "";
    $("#site-login-modal").classList.remove("hidden");
    fetchSiteLoginCaptcha(siteId);
  }

  function openSiteCookieModal(siteObj, onSuccess) {
    state.siteCookieTarget = { ...siteObj, onSuccess };
    $("#site-cookie-title").textContent = `${siteObj.name || siteObj.spider_key} · Cookie 与站点配置`;
    $("#sc-cookies").value = "";
    $("#sc-alt-host").value = siteObj.alternate_host || "";
    $("#sc-status").checked = !!siteObj.status;
    $("#site-cookie-modal").classList.remove("hidden");
  }

  $("#btn-close-site-login").addEventListener("click", () => $("#site-login-modal").classList.add("hidden"));
  $("#sl-captcha-img").addEventListener("click", () => { if (state.siteLoginCtx) fetchSiteLoginCaptcha(state.siteLoginCtx.siteId); });
  $("#btn-sl-refresh-captcha").addEventListener("click", () => { if (state.siteLoginCtx) fetchSiteLoginCaptcha(state.siteLoginCtx.siteId); });
  $("#btn-sl-switch-cookie").addEventListener("click", async () => {
    const ctx = state.siteLoginCtx;
    $("#site-login-modal").classList.add("hidden");
    if (!state.tissueSites.length) await loadTissueSites();
    const siteObj = state.tissueSites.find((x) => x.id === (ctx?.siteId || 2)) || { id: ctx?.siteId || 2, name: "JavDB", priority: 2, status: true };
    openSiteCookieModal(siteObj, ctx?.onSuccess);
  });

  $("#site-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ctx = state.siteLoginCtx;
    if (!ctx) return;
    const btn = $("#btn-sl-submit");
    btn.disabled = true;
    $("#sl-status").textContent = "正在提交登录验证...";
    try {
      const res = await api("/api/tissue/site/login-submit", {
        method: "POST",
        body: {
          site_id: ctx.siteId,
          cookies: ctx.cookies,
          authenticity_token: ctx.authenticity_token,
          username: $("#sl-username").value.trim(),
          password: $("#sl-password").value,
          captcha: $("#sl-captcha").value.trim(),
        },
      });
      if (res.ok) {
        toast("站点登录成功，Cookie 已保存！");
        $("#site-login-modal").classList.add("hidden");
        loadTissueSites();
        if (ctx.onSuccess) ctx.onSuccess();
      } else {
        $("#sl-status").textContent = `登录失败：${res.msg || "账号密码或验证码有误"}`;
        toast(res.msg || "登录失败", "err");
        fetchSiteLoginCaptcha(ctx.siteId);
      }
    } catch (err) {
      $("#sl-status").textContent = err.message;
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-close-site-cookie").addEventListener("click", () => $("#site-cookie-modal").classList.add("hidden"));
  $("#btn-cancel-site-cookie").addEventListener("click", () => $("#site-cookie-modal").classList.add("hidden"));
  $("#btn-save-site-cookie").addEventListener("click", async () => {
    const t = state.siteCookieTarget;
    if (!t) return;
    const btn = $("#btn-save-site-cookie");
    btn.disabled = true;
    try {
      const res = await api("/api/tissue/site/update", {
        method: "POST",
        body: {
          id: t.id,
          priority: t.priority ?? 1,
          alternate_host: $("#sc-alt-host").value.trim(),
          status: $("#sc-status").checked,
          cookies: $("#sc-cookies").value.trim(),
          language: t.language || null,
        },
      });
      toast(res.msg || (res.ok ? "保存成功" : "保存失败"), res.ok ? "ok" : "err");
      if (res.ok) {
        $("#site-cookie-modal").classList.add("hidden");
        loadTissueSites();
        if (t.onSuccess) t.onSuccess();
      }
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-sites-refresh").addEventListener("click", loadTissueSites);
  $("#btn-sites-test").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    const res = await api("/api/tissue/site/testing", { method: "POST", body: {} });
    toast(res.msg || "已触发连通性检测", res.ok ? "ok" : "err");
    setTimeout(() => { btn.disabled = false; loadTissueSites(); }, 2000);
  });

  // ================= MODULE B: MDC SCRAPE & ORGANIZE =================
  bindSubtabs("#mdc-subtabs", "mdc-pane-", (key) => {
    if (key === "jobs") loadMdcManualJobs();
    if (key === "tasks") loadMdcTasks();
  });

  async function loadMdcStatus() {
    try {
      const res = await api("/api/mdc/status");
      if (!res.ok) return;
      const c = res.counts || {};
      const cfg = res.config || {};
      state.mdcConfig = cfg;
      $("#mdc-kpi-total").textContent = String(c.total || 0);
      $("#mdc-kpi-success").textContent = String(c.success || 0);
      $("#mdc-kpi-failed").textContent = String(c.failed || 0);
      $("#mdc-kpi-active").textContent = `${c.running || 0} / ${c.waiting || 0}`;
      $("#mdc-kpi-watcher").textContent = cfg.watcher_enabled ? "自动监控：已开启" : "自动监控：未开启";
      const wdirs = (cfg.watch_dirs || []).join(", ") || "/media/未整理/日本";
      $("#mdc-watch-subtitle").textContent = `监控目录：${wdirs}  →  归档目标：${cfg.target_folder || "/media/已整理/日本"}`;
      if (!$("#mdc-job-target").value && cfg.target_folder) $("#mdc-job-target").value = cfg.target_folder;
      if (cfg.watch_dirs && cfg.watch_dirs.length && $("#mdc-job-paths").value.trim() === "/media/未整理/日本") {
        $("#mdc-job-paths").value = cfg.watch_dirs.join("\n");
      }
    } catch (_) {}
  }

  $$(".clickable-kpi").forEach((el) => {
    el.addEventListener("click", () => {
      $("#mdc-status-filter").value = el.dataset.mdcFilter;
      state.mdcPage = 1;
      loadMdcTasks();
    });
  });

  function mdcStatusBadge(st, label) {
    if (st === 2) return `<span class="badge badge-green">${esc(label || "成功")}</span>`;
    if (st === -1) return `<span class="badge badge-red">${esc(label || "失败")}</span>`;
    if (st === 1) return `<span class="badge badge-teal">${esc(label || "刮削中")}</span>`;
    if (st === 0) return `<span class="badge badge-amber">${esc(label || "等待中")}</span>`;
    return `<span class="badge badge-neutral">${esc(label || st)}</span>`;
  }

  async function loadMdcTasks() {
    const q = $("#mdc-search").value.trim();
    const st = $("#mdc-status-filter").value;
    const params = new URLSearchParams({ page: String(state.mdcPage), page_size: String(state.mdcPageSize) });
    if (q) params.set("q", q);
    if (st !== "") params.set("status", st);

    try {
      const res = await api(`/api/mdc/tasks?${params.toString()}`);
      state.mdcSelectedIds.clear();
      $("#mdc-select-all").checked = false;
      updateMdcBatchButtons();
      if (!res.ok) {
        $("#mdc-tasks-tbody").innerHTML = `<tr><td colspan="7" class="empty-cell">${esc(res.msg || "加载失败")}</td></tr>`;
        return;
      }
      state.mdcTotal = res.total || 0;
      const rows = res.data || [];
      if (!rows.length) {
        $("#mdc-tasks-tbody").innerHTML = `<tr><td colspan="7" class="empty-cell">暂无匹配任务</td></tr>`;
      } else {
        $("#mdc-tasks-tbody").innerHTML = rows
          .map((t) => {
            const isActive = t.status === 0 || t.status === 1;
            return `<tr>
              <td><input type="checkbox" class="mdc-chk" data-id="${t.id}" /></td>
              <td class="mono">#${t.id}</td>
              <td>${mdcStatusBadge(t.status, t.status_label)}</td>
              <td>
                <div class="mono"><strong>${esc(t.number || "-")}</strong></div>
                ${t.actors ? `<div class="sub-path" style="max-width:115px">${esc(t.actors)}</div>` : ""}
              </td>
              <td>
                <div class="truncate" style="max-width:410px" title="${esc(t.source_path)}">${esc(t.source_path)}</div>
                ${t.target_path ? `<div class="sub-path" style="max-width:410px" title="${esc(t.target_path)}">→ ${esc(t.target_path)}</div>` : ""}
                ${t.error_message ? `<div class="sub-path" style="max-width:410px;color:var(--red)" title="${esc(t.error_message)}">${esc(t.error_message)}</div>` : ""}
              </td>
              <td class="mono">${esc(t.created_at)}</td>
              <td>
                <div class="filter-bar">
                  <button class="btn btn-ghost btn-sm btn-mdc-logs" data-id="${t.id}">日志</button>
                  <button class="btn btn-secondary btn-sm btn-mdc-retry" data-id="${t.id}">重试</button>
                  ${
                    isActive
                      ? `<button class="btn btn-danger btn-sm btn-mdc-stop" data-id="${t.id}">停止</button>`
                      : `<button class="btn btn-ghost btn-sm btn-mdc-reorg" data-id="${t.id}">重整</button>`
                  }
                </div>
              </td>
            </tr>`;
          })
          .join("");

        $$(".mdc-chk").forEach((cb) => {
          cb.addEventListener("change", () => {
            const id = Number(cb.dataset.id);
            if (cb.checked) state.mdcSelectedIds.add(id);
            else state.mdcSelectedIds.delete(id);
            updateMdcBatchButtons();
          });
        });
        $$(".btn-mdc-logs").forEach((b) => b.addEventListener("click", () => openMdcLogs(Number(b.dataset.id))));
        $$(".btn-mdc-retry").forEach((b) =>
          b.addEventListener("click", async () => {
            b.disabled = true;
            const r = await api("/api/mdc/tasks/restart", { method: "POST", body: { id: Number(b.dataset.id) } });
            toast(r.msg || "已重试", r.ok ? "ok" : "err");
            setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
          })
        );
        $$(".btn-mdc-stop").forEach((b) =>
          b.addEventListener("click", async () => {
            const r = await api("/api/mdc/tasks/stop", { method: "POST", body: { id: Number(b.dataset.id) } });
            toast(r.msg || "已停止", r.ok ? "ok" : "err");
            setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
          })
        );
        $$(".btn-mdc-reorg").forEach((b) =>
          b.addEventListener("click", async () => {
            if (!confirm(`确定重新整理任务 #${b.dataset.id} 吗？`)) return;
            const r = await api("/api/mdc/tasks/reorganize", { method: "POST", body: { ids: [Number(b.dataset.id)] } });
            toast(r.msg || "已提交重整", r.ok ? "ok" : "err");
            setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
          })
        );
      }

      const maxPage = Math.max(1, Math.ceil(state.mdcTotal / state.mdcPageSize));
      $("#mdc-page-info").textContent = `第 ${state.mdcPage} / ${maxPage} 页 · 共 ${state.mdcTotal} 条`;
      $("#btn-mdc-prev").disabled = state.mdcPage <= 1;
      $("#btn-mdc-next").disabled = state.mdcPage >= maxPage;
    } catch (e) {
      $("#mdc-tasks-tbody").innerHTML = `<tr><td colspan="7" class="empty-cell">${esc(e.message)}</td></tr>`;
    }
  }

  function updateMdcBatchButtons() {
    const n = state.mdcSelectedIds.size;
    $("#btn-mdc-batch-restart").classList.toggle("hidden", n === 0);
    $("#btn-mdc-batch-reorg").classList.toggle("hidden", n === 0);
    $("#btn-mdc-batch-restart").textContent = `批量重试 (${n})`;
    $("#btn-mdc-batch-reorg").textContent = `批量重整 (${n})`;
  }

  async function openMdcLogs(taskId) {
    $("#mdc-log-title").textContent = `任务 #${taskId} 详情与日志`;
    $("#mdc-log-body").innerHTML = `<div class="empty-cell">加载日志中...</div>`;
    $("#mdc-log-modal").classList.remove("hidden");
    const res = await api(`/api/mdc/tasks/logs?id=${taskId}`);
    if (!res.ok) {
      $("#mdc-log-body").innerHTML = `<div class="empty-cell">${esc(res.msg || "加载失败")}</div>`;
      return;
    }
    const t = res.task || {};
    const logs = res.logs || [];
    const logLines = logs.length
      ? logs
          .map((l) => {
            const cls = l.level >= 40 || /error|fail|失败/i.test(l.message) ? "log-line-err" : l.level >= 30 || /warn/i.test(l.message) ? "log-line-warn" : "";
            return `<div class="${cls}">[${esc(l.stage)}] ${esc(l.message)}</div>`;
          })
          .join("")
      : "暂无日志记录";

    $("#mdc-log-body").innerHTML = `
      <div class="detail-meta-list" style="margin-bottom:12px">
        <div class="detail-meta-row"><strong>状态：</strong>${mdcStatusBadge(t.status, t.status_label)} · <strong>识别番号：</strong>${esc(t.number || "-")} · <strong>演员：</strong>${esc(t.actors || "-")}</div>
        <div class="detail-meta-row"><strong>源文件：</strong><span class="mono">${esc(t.source_path)}</span></div>
        ${t.target_path ? `<div class="detail-meta-row"><strong>归档至：</strong><span class="mono">${esc(t.target_path)}</span></div>` : ""}
        ${t.error_message ? `<div class="detail-meta-row" style="color:var(--red)"><strong>错误信息：</strong>${esc(t.error_message)}</div>` : ""}
      </div>
      <div class="filter-bar" style="margin-bottom:12px">
        <input id="mdc-retry-override-id" type="text" class="input-sm" placeholder="可选：手动指定番号重试（如 MIMK-105）" style="flex:1;min-width:200px" value="${esc(t.number || "")}" />
        <button class="btn btn-primary btn-sm" id="btn-mdc-modal-retry">指定番号重试</button>
      </div>
      <div class="log-viewer">${logLines}</div>
    `;

    $("#btn-mdc-modal-retry").addEventListener("click", async () => {
      const ov = $("#mdc-retry-override-id").value.trim();
      const r = await api("/api/mdc/tasks/restart", { method: "POST", body: { id: taskId, overwrite_id: ov || null } });
      toast(r.msg || "已提交重试", r.ok ? "ok" : "err");
      if (r.ok) {
        $("#mdc-log-modal").classList.add("hidden");
        setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
      }
    });
  }

  $("#btn-close-mdc-log").addEventListener("click", () => $("#mdc-log-modal").classList.add("hidden"));
  $("#btn-mdc-refresh").addEventListener("click", () => { loadMdcStatus(); loadMdcTasks(); });
  $("#mdc-status-filter").addEventListener("change", () => { state.mdcPage = 1; loadMdcTasks(); });
  $("#mdc-search").addEventListener("keydown", (e) => { if (e.key === "Enter") { state.mdcPage = 1; loadMdcTasks(); } });
  $("#btn-mdc-prev").addEventListener("click", () => { if (state.mdcPage > 1) { state.mdcPage--; loadMdcTasks(); } });
  $("#btn-mdc-next").addEventListener("click", () => { state.mdcPage++; loadMdcTasks(); });
  $("#mdc-select-all").addEventListener("change", (e) => {
    $$(".mdc-chk").forEach((cb) => {
      cb.checked = e.target.checked;
      const id = Number(cb.dataset.id);
      if (cb.checked) state.mdcSelectedIds.add(id);
      else state.mdcSelectedIds.delete(id);
    });
    updateMdcBatchButtons();
  });
  $("#btn-mdc-batch-restart").addEventListener("click", async () => {
    const ids = Array.from(state.mdcSelectedIds);
    if (!ids.length) return;
    const r = await api("/api/mdc/tasks/restart", { method: "POST", body: { ids } });
    toast(r.msg || "批量重试已提交", r.ok ? "ok" : "err");
    setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
  });
  $("#btn-mdc-batch-reorg").addEventListener("click", async () => {
    const ids = Array.from(state.mdcSelectedIds);
    if (!ids.length || !confirm(`确定重新整理选中的 ${ids.length} 条任务吗？`)) return;
    const r = await api("/api/mdc/tasks/reorganize", { method: "POST", body: { ids } });
    toast(r.msg || "批量重整已提交", r.ok ? "ok" : "err");
    setTimeout(() => { loadMdcStatus(); loadMdcTasks(); }, 800);
  });

  $("#btn-mdc-new-job").addEventListener("click", async () => {
    const watchDir = (state.mdcConfig?.watch_dirs || ["/media/未整理/日本"])[0];
    if (!confirm(`确定立即创建手动刮削任务，扫描「${watchDir}」并整理到「${state.mdcConfig?.target_folder || "/media/已整理/日本"}」吗？`)) return;
    const r = await api("/api/mdc/manual-jobs/create", { method: "POST", body: {} });
    toast(r.msg || (r.ok ? "已触发刮削" : "创建失败"), r.ok ? "ok" : "err");
    if (r.ok) {
      setTimeout(() => { loadMdcStatus(); loadMdcTasks(); loadMdcManualJobs(); }, 1000);
    }
  });

  $("#btn-mdc-create-job").addEventListener("click", async () => {
    const paths = $("#mdc-job-paths").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!paths.length) return toast("请输入至少一个目录或文件路径", "warn");
    const r = await api("/api/mdc/manual-jobs/create", {
      method: "POST",
      body: {
        paths,
        target_folder: $("#mdc-job-target").value.trim(),
        link_mode: Number($("#mdc-job-linkmode").value),
        delete_empty_parent: $("#mdc-job-delempty").checked,
      },
    });
    toast(r.msg || (r.ok ? "创建成功" : "创建失败"), r.ok ? "ok" : "err");
    if (r.ok) setTimeout(() => { loadMdcManualJobs(); loadMdcStatus(); }, 1000);
  });

  async function loadMdcManualJobs() {
    const res = await api("/api/mdc/manual-jobs");
    const rows = res.data || [];
    $("#mdc-jobs-tbody").innerHTML = rows.length
      ? rows
          .map(
            (j) => `<tr>
              <td class="mono">#${j.id}</td>
              <td>${mdcStatusBadge(j.status, j.status_label)}</td>
              <td>
                <div class="truncate" style="max-width:380px" title="${esc((j.source_pathes || []).join(', '))}">${esc((j.source_pathes || []).join(", "))}</div>
                <div class="sub-path">→ ${esc(j.target_dir)}</div>
              </td>
              <td class="mono">完成 ${j.finish_count}/${j.total_count} · 跳过 ${j.skip_count} · 失败 ${j.error_count}</td>
              <td class="mono">${esc(j.created_at)}</td>
              <td>
                <button class="btn btn-secondary btn-sm btn-job-restart" data-id="${j.id}">重启</button>
                ${j.status === 0 || j.status === 1 ? `<button class="btn btn-danger btn-sm btn-job-stop" data-id="${j.id}">停止</button>` : ""}
              </td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty-cell">暂无手动任务</td></tr>`;

    $$(".btn-job-restart").forEach((b) =>
      b.addEventListener("click", async () => {
        const r = await api("/api/mdc/manual-jobs/restart", { method: "POST", body: { ids: [Number(b.dataset.id)] } });
        toast(r.msg || "已重启", r.ok ? "ok" : "err");
        setTimeout(loadMdcManualJobs, 800);
      })
    );
    $$(".btn-job-stop").forEach((b) =>
      b.addEventListener("click", async () => {
        const r = await api("/api/mdc/manual-jobs/stop", { method: "POST", body: { ids: [Number(b.dataset.id)] } });
        toast(r.msg || "已停止", r.ok ? "ok" : "err");
        setTimeout(loadMdcManualJobs, 800);
      })
    );
  }
  $("#btn-mdc-jobs-refresh").addEventListener("click", loadMdcManualJobs);

  // ================= MODULE C: CMS TRANSFER & DEDUP =================
  async function loadTransferConfig() {
    try {
      const res = await api("/api/transfer/config");
      if (res.ok && res.data) {
        state.shareConfig = res.data;
        const dirPath = res.data.SHARE_DOWN_DIR_PATH || "(未设置)";
        $("#save-path-text").textContent = dirPath;
        $("#tile-transfer-dir").textContent = `目录：${dirPath}`;
      }
    } catch (_) {}
  }

  $("#save-path-badge").addEventListener("click", openConfigModal);
  $("#btn-close-config").addEventListener("click", () => $("#config-modal").classList.add("hidden"));
  $("#btn-cancel-config").addEventListener("click", () => $("#config-modal").classList.add("hidden"));
  $("#btn-save-config").addEventListener("click", async () => {
    const payload = {
      ...(state.shareConfig || {}),
      SHARE_DOWN_DIR_CID: $("#cfg-dir-cid").value.trim(),
      SHARE_DOWN_DIR_PATH: $("#cfg-dir-path").value.trim(),
      AUTO_TIDY_AFTER_SAVE: $("#cfg-auto-tidy").value,
    };
    try {
      const res = await api("/api/transfer/config", { method: "POST", body: payload });
      if (res.ok) {
        toast("CMS 保存目录配置已更新");
        $("#config-modal").classList.add("hidden");
        loadTransferConfig();
      } else {
        toast(res.msg || "保存失败", "err");
      }
    } catch (e) {
      toast(e.message, "err");
    }
  });
  $("#btn-sync-lift").addEventListener("click", (e) => doSyncLift(e.currentTarget));

  async function runCheck(autoSubmitClean = false) {
    const text = $("#transfer-input").value.trim();
    const hint = $("#transfer-hint").value.trim();
    if (!text) return toast("请先粘贴至少一条转存链接", "warn");
    const btn = autoSubmitClean ? $("#btn-check-and-submit") : $("#btn-check");
    btn.disabled = true;
    try {
      const res = await api("/api/transfer/check", {
        method: "POST",
        body: { text, hint, preview_115: $("#chk-preview-115").checked },
      });
      if (!res.ok) return toast(res.msg || "查重失败", "err");
      if (!res.items.length) return toast("未在输入内容中识别到 magnet / ed2k / 115 / 阿里云盘 链接", "warn");
      state.checkedItems = res.items;
      state.selectedCheckIdx = new Set(res.items.filter((x) => !x.is_duplicate).map((x) => x.index));
      renderCheckResults(res.summary);
      if (autoSubmitClean) {
        if (state.selectedCheckIdx.size === 0) toast("全部链接均检测到重复，已拦截未提交", "warn");
        else await submitSelectedItems();
      }
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  function renderCheckResults(summary) {
    $("#check-result-card").classList.remove("hidden");
    $("#check-summary-badges").innerHTML =
      `<span class="badge badge-neutral">共 ${summary.total} 条</span>` +
      `<span class="badge badge-green">无重复 ${summary.clean}</span>` +
      (summary.clean_hash_only ? `<span class="badge badge-teal">仅查哈希 ${summary.clean_hash_only}</span>` : "") +
      (summary.duplicate ? `<span class="badge badge-red">发现重复 ${summary.duplicate}</span>` : "");

    const typeLabel = { magnet: "MAGNET", ed2k: "ED2K", share_115: "115分享", share_aliyun: "阿里云盘" };
    $("#check-items-list").innerHTML = state.checkedItems
      .map((it) => {
        const checked = state.selectedCheckIdx.has(it.index);
        let cls = "clean", verdictBadge = `<span class="badge badge-green">库中无重复</span>`;
        if (it.verdict === "duplicate_library") { cls = "dup"; verdictBadge = `<span class="badge badge-red">媒体库已存在</span>`; }
        else if (it.verdict === "duplicate_history") { cls = "dup"; verdictBadge = `<span class="badge badge-amber">历史已提交</span>`; }
        else if (it.verdict === "duplicate_batch") { cls = "dup"; verdictBadge = `<span class="badge badge-amber">本批次重复</span>`; }
        else if (it.verdict === "clean_hash_only") { cls = "hash-only"; verdictBadge = `<span class="badge badge-teal">历史无重复 · 裸链接未含片名</span>`; }

        const codesHtml = (it.codes || []).map((c) => `<span class="badge badge-ink">${esc(c)}</span>`).join("");
        const sizeHtml = it.size ? `<span class="badge badge-neutral">${fmtBytes(it.size)}</span>` : "";

        let matchesHtml = "";
        if (it.lib_matches?.length) {
          matchesHtml += `<div class="match-box"><div style="font-weight:600;color:var(--red);margin-bottom:4px">媒体库命中 (${it.lib_matches.length})</div>${it.lib_matches
            .map((m) => `<div class="match-row"><span class="badge badge-red">${esc(m.reason)}</span>${(m.tags || []).map((t) => `<span class="badge badge-teal">${esc(t)}</span>`).join("")}${m.size ? `<span class="badge badge-neutral">${fmtBytes(m.size)}</span>` : ""}<span class="match-path">${esc(m.path || m.name)}</span></div>`).join("")}</div>`;
        }
        if (it.hist_matches?.length) {
          matchesHtml += `<div class="match-box hist"><div style="font-weight:600;color:var(--amber);margin-bottom:4px">历史转存命中 (${it.hist_matches.length})</div>${it.hist_matches
            .map((h) => `<div class="match-row"><span class="badge badge-amber">${esc(h.reason)}</span><span class="badge badge-neutral">#${h.id} · ${esc(h.create_time)}</span><span class="match-path">${esc(h.share_name)}</span></div>`).join("")}</div>`;
        }

        let snapHtml = "";
        if (it.snap_info) {
          snapHtml = it.snap_info.ok
            ? `<div style="margin-top:6px;font-size:12px;color:var(--teal)">115 分享内含 ${it.snap_info.count} 项：${esc((it.snap_info.files || []).slice(0, 5).map((f) => f.name).join(" / "))}</div>`
            : `<div style="margin-top:6px;font-size:11px;color:var(--text-muted)">115 公开预览未获取（${esc(it.snap_info.error)}），已按分享码及备注查重</div>`;
        }

        const recheckHtml =
          it.verdict === "clean_hash_only" || (it.type === "share_115" && (!it.snap_info || !it.snap_info.ok))
            ? `<div class="inline-recheck"><input type="text" data-recheck-input="${it.index}" value="${esc(it.hint || "")}" placeholder="补充番号或片名以进一步查库..." /><button class="btn btn-secondary btn-sm" data-recheck-btn="${it.index}">补充查重</button></div>`
            : "";

        return `<div class="check-item ${cls}">
          <div class="check-item-top">
            <input type="checkbox" class="chk-item-box" data-idx="${it.index}" ${checked ? "checked" : ""} style="margin-top:4px" />
            <div class="check-item-main">
              <div class="check-item-title-row">
                <span class="badge badge-neutral">${typeLabel[it.type] || esc(it.type)}</span>
                ${verdictBadge}${codesHtml}${sizeHtml}
                ${it.is_duplicate ? `<span class="hint-text">（勾选即强制转存）</span>` : ""}
              </div>
              <div class="check-item-name">${esc(it.display_name || it.hint || it.share_code || it.hash || it.url)}</div>
              <div class="check-item-url">${esc(it.url)}</div>
              ${snapHtml}${matchesHtml}${recheckHtml}
            </div>
          </div>
        </div>`;
      })
      .join("");

    updateSubmitBtnCount();
    $$(".chk-item-box").forEach((cb) => {
      cb.addEventListener("change", () => {
        const idx = Number(cb.dataset.idx);
        if (cb.checked) state.selectedCheckIdx.add(idx);
        else state.selectedCheckIdx.delete(idx);
        updateSubmitBtnCount();
      });
    });
    $$("[data-recheck-btn]").forEach((btn) => btn.addEventListener("click", () => recheckSingleItem(Number(btn.dataset.recheckBtn))));
    $$("[data-recheck-input]").forEach((inp) => inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); recheckSingleItem(Number(inp.dataset.recheckInput)); } }));
  }

  async function recheckSingleItem(idx) {
    const it = state.checkedItems.find((x) => x.index === idx);
    const inp = $(`[data-recheck-input="${idx}"]`);
    if (!it || !inp) return;
    const res = await api("/api/transfer/check", { method: "POST", body: { text: it.url, hint: inp.value.trim(), preview_115: false } });
    if (res.ok && res.items?.length) {
      const updated = { ...res.items[0], index: idx, snap_info: it.snap_info };
      state.checkedItems[state.checkedItems.findIndex((x) => x.index === idx)] = updated;
      if (updated.is_duplicate) state.selectedCheckIdx.delete(idx);
      else state.selectedCheckIdx.add(idx);
      renderCheckResults({
        total: state.checkedItems.length,
        clean: state.checkedItems.filter((x) => x.verdict === "clean").length,
        clean_hash_only: state.checkedItems.filter((x) => x.verdict === "clean_hash_only").length,
        duplicate: state.checkedItems.filter((x) => x.is_duplicate).length,
      });
      toast(updated.is_duplicate ? "补充查重：发现重复，已取消勾选" : "补充查重：未发现重复", updated.is_duplicate ? "warn" : "ok");
    }
  }

  function updateSubmitBtnCount() {
    const n = state.selectedCheckIdx.size;
    $("#btn-submit-selected").textContent = `提交已勾选 (${n})`;
    $("#btn-submit-selected").disabled = n === 0;
  }

  async function submitSelectedItems() {
    const selected = state.checkedItems.filter((x) => state.selectedCheckIdx.has(x.index));
    if (!selected.length) return;
    const forcedCount = selected.filter((x) => x.is_duplicate).length;
    if (forcedCount > 0 && !confirm(`已勾选项目中包含 ${forcedCount} 条重复项，确定强制提交到 CMS 转存吗？`)) return;

    const btn = $("#btn-submit-selected");
    btn.disabled = true;
    try {
      const res = await api("/api/transfer/submit", {
        method: "POST",
        body: { items: selected.map((x) => ({ url: x.url, hint: x.hint || "", force: x.is_duplicate })) },
      });
      if (!res.ok) return toast(res.msg || "提交失败", "err");
      const s = res.summary || {};
      toast(`提交完成：成功 ${s.submitted || 0} · 跳过 ${s.skipped || 0} · 失败 ${s.failed || 0}`, s.failed ? "warn" : "ok");
      $("#submit-result-card").classList.remove("hidden");
      $("#submit-result-body").innerHTML = (res.results || [])
        .map((r) => {
          const badge = r.status === "ok" ? `<span class="badge badge-green">成功${r.forced ? " (强制)" : ""}</span>` : r.status === "skipped_duplicate" ? `<span class="badge badge-amber">已跳过</span>` : `<span class="badge badge-red">失败</span>`;
          return `<div class="diag-step"><div style="min-width:0;flex:1">${badge} <strong style="margin-left:6px">${esc(r.msg)}</strong><div class="check-item-url" style="margin-top:4px">${esc(r.url)}</div></div></div>`;
        })
        .join("");
      loadHistory();
      setTimeout(loadOverview, 1200);
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  $("#btn-check").addEventListener("click", () => runCheck(false));
  $("#btn-check-and-submit").addEventListener("click", () => runCheck(true));
  $("#btn-clear-input").addEventListener("click", () => {
    $("#transfer-input").value = "";
    $("#transfer-hint").value = "";
    $("#check-result-card").classList.add("hidden");
    state.checkedItems = [];
    state.selectedCheckIdx.clear();
  });
  $("#btn-select-clean").addEventListener("click", () => {
    state.selectedCheckIdx = new Set(state.checkedItems.filter((x) => !x.is_duplicate).map((x) => x.index));
    $$(".chk-item-box").forEach((cb) => { cb.checked = state.selectedCheckIdx.has(Number(cb.dataset.idx)); });
    updateSubmitBtnCount();
  });
  $("#btn-submit-selected").addEventListener("click", submitSelectedItems);
  $("#btn-close-submit-result").addEventListener("click", () => $("#submit-result-card").classList.add("hidden"));

  // ================= CMS HISTORY =================
  async function loadHistory() {
    const q = $("#hist-search").value.trim();
    const type = $("#hist-type").value;
    const status = $("#hist-status").value;
    const params = new URLSearchParams({ page: String(state.histPage), page_size: String(state.histPageSize) });
    if (q) params.set("q", q);
    if (type) params.set("type", type);
    if (status) params.set("status", status);

    try {
      const res = await api(`/api/transfer/history?${params.toString()}`);
      state.histSelectedIds.clear();
      $("#hist-select-all").checked = false;
      $("#btn-hist-delete").classList.add("hidden");
      if (!res.ok) {
        $("#hist-tbody").innerHTML = `<tr><td colspan="6" class="empty-cell">加载失败：${esc(res.msg)}</td></tr>`;
        return;
      }
      state.histTotal = res.total || 0;
      const rows = res.data || [];
      $("#hist-tbody").innerHTML = rows.length
        ? rows
            .map((r) => {
              let name = r.share_name || r.share_id || "";
              try { name = decodeURIComponent(name); } catch (_) {}
              const stBadge = r.status === 1 ? `<span class="badge badge-green">成功</span>` : `<span class="badge badge-red">失败</span>`;
              return `<tr><td><input type="checkbox" class="hist-chk" data-id="${r.id}" /></td><td class="mono">#${r.id}</td><td><span class="badge badge-neutral">${esc(r.type)}</span></td><td><div class="truncate" title="${esc(name)}">${esc(name)}</div>${r.remark ? `<div class="sub-path">${esc(r.remark)}</div>` : ""}</td><td>${stBadge}</td><td class="mono">${esc(String(r.create_time || "").slice(0, 19))}</td></tr>`;
            })
            .join("")
        : `<tr><td colspan="6" class="empty-cell">暂无记录</td></tr>`;

      $$(".hist-chk").forEach((cb) => {
        cb.addEventListener("change", () => {
          const id = Number(cb.dataset.id);
          if (cb.checked) state.histSelectedIds.add(id);
          else state.histSelectedIds.delete(id);
          $("#btn-hist-delete").classList.toggle("hidden", state.histSelectedIds.size === 0);
          $("#btn-hist-delete").textContent = `删除选中 (${state.histSelectedIds.size})`;
        });
      });
      const maxPage = Math.max(1, Math.ceil(state.histTotal / state.histPageSize));
      $("#hist-page-info").textContent = `第 ${state.histPage} / ${maxPage} 页 · 共 ${state.histTotal} 条`;
      $("#btn-hist-prev").disabled = state.histPage <= 1;
      $("#btn-hist-next").disabled = state.histPage >= maxPage;
    } catch (e) {
      $("#hist-tbody").innerHTML = `<tr><td colspan="6" class="empty-cell">${esc(e.message)}</td></tr>`;
    }
  }

  $("#btn-hist-refresh").addEventListener("click", loadHistory);
  $("#hist-type").addEventListener("change", () => { state.histPage = 1; loadHistory(); });
  $("#hist-status").addEventListener("change", () => { state.histPage = 1; loadHistory(); });
  $("#hist-search").addEventListener("keydown", (e) => { if (e.key === "Enter") { state.histPage = 1; loadHistory(); } });
  $("#btn-hist-prev").addEventListener("click", () => { if (state.histPage > 1) { state.histPage--; loadHistory(); } });
  $("#btn-hist-next").addEventListener("click", () => { state.histPage++; loadHistory(); });
  $("#hist-select-all").addEventListener("change", (e) => {
    $$(".hist-chk").forEach((cb) => {
      cb.checked = e.target.checked;
      const id = Number(cb.dataset.id);
      if (cb.checked) state.histSelectedIds.add(id);
      else state.histSelectedIds.delete(id);
    });
    $("#btn-hist-delete").classList.toggle("hidden", state.histSelectedIds.size === 0);
    $("#btn-hist-delete").textContent = `删除选中 (${state.histSelectedIds.size})`;
  });
  $("#btn-hist-delete").addEventListener("click", async () => {
    const ids = Array.from(state.histSelectedIds);
    if (!ids.length || !confirm(`确定删除选中的 ${ids.length} 条转存历史记录吗？（仅删记录，不删云盘文件）`)) return;
    const res = await api("/api/transfer/delete", { method: "POST", body: { ids } });
    toast(res.msg || (res.ok ? "删除成功" : "删除失败"), res.ok ? "ok" : "err");
    if (res.ok) loadHistory();
  });

  // ================= MODULE D: STRM-PROXY MONITOR =================
  $("#proxy-poll-interval").addEventListener("change", (e) => {
    state.proxyPollMs = Number(e.target.value);
    restartProxyTimer();
  });

  async function loadProxyStats() {
    try {
      const res = await api("/api/proxy/stats");
      if (!res.ok || !res.online) {
        $("#proxy-uptime").textContent = "strm-proxy 离线";
        return;
      }
      state.proxyStats = res.stats;
      renderProxyDashboard(res.stats);
    } catch (_) {}
  }

  function renderProxyDashboard(st) {
    $("#proxy-uptime").textContent = `运行中 v${st.version || "2.1"} · 运行 ${fmtDuration(st.uptime_sec)}`;

    const localTotal = (st.local_get || 0) + (st.local_head || 0);
    $("#kpi-local-total").textContent = localTotal.toLocaleString();
    $("#kpi-local-sub").textContent = `GET ${st.local_get || 0} · HEAD ${st.local_head || 0} · 活跃 ${st.active_local_reqs || 0}`;

    $("#kpi-remote-302").textContent = (st.remote_302 || 0).toLocaleString();
    const r302Hit = st.remote_302_cache_hits || 0;
    const r302Cms = st.cms_resolves_remote || 0;
    $("#kpi-remote-sub").textContent = `缓存命中 ${r302Hit} · 回源CMS ${r302Cms} · 错误 ${st.remote_302_errors || 0}`;

    const hits = st.cache_hit_blocks || 0;
    const ups = st.upstream_blocks || 0;
    const totalB = hits + ups;
    const hitRate = totalB > 0 ? Math.round((hits / totalB) * 100) : 0;
    $("#kpi-hit-rate").textContent = totalB > 0 ? `${hitRate}%` : "--%";
    $("#bar-hit-rate").style.width = `${hitRate}%`;
    $("#kpi-hit-sub").textContent = `命中 ${hits} / 回源 ${ups} · 节省 ${fmtBytes(st.bytes_cache_saved)}`;

    const maxBlocks = st.config?.max_cache_blocks || 48;
    const curBlocks = st.cached_blocks || 0;
    $("#kpi-mem-blocks").textContent = `${curBlocks} / ${maxBlocks}`;
    $("#bar-mem-blocks").style.width = `${Math.min(100, Math.round((curBlocks / maxBlocks) * 100))}%`;
    $("#kpi-mem-sub").textContent = `${fmtBytes(st.cached_bytes)} · 元数据 ${st.cached_meta || 0} · 302缓存 ${st.cached_remote_302 || 0} · 本机签名 ${st.cached_sigs || 0}`;

    const err403 = (st.upstream_403_pmt || 0) + (st.upstream_403_other || 0);
    const errEl = $("#kpi-403-total");
    errEl.textContent = String(err403);
    errEl.className = `kpi-value ${err403 === 0 ? "text-green" : "text-red"}`;
    $("#kpi-403-sub").textContent = `pmt ${st.upstream_403_pmt || 0} · 其它 ${st.upstream_403_other || 0} · 网络 ${st.upstream_errors || 0}`;

    $("#kpi-bytes-served").textContent = fmtBytes(st.bytes_local_served);
    $("#kpi-bytes-sub").textContent = `115 回源 ${fmtBytes(st.bytes_upstream_fetched)} · 上游活跃 ${st.active_upstream_fetches || 0}/${st.config?.global_conc || 6}`;

    const cfg = st.config || {};
    $("#proxy-config-grid").innerHTML = [
      ["单文件上游并发", `≤ ${cfg.per_file_conc || 1}`],
      ["302 直连缓存", `${Math.round((cfg.remote_302_ttl || 1800) / 60)} 分钟`],
      ["CMS 节流 / 熔断拦截", `${cfg.cms_min_interval || 0.6}s · 拦截 ${st.cms_cooldown_skips || 0} 次`],
      ["最大内存缓存", `${cfg.max_cache_blocks || 48} 块 (${(cfg.max_cache_blocks || 48) * (cfg.block_size_mb || 2)} MB)`],
      ["CMS 本地解析", `${st.cms_resolves_local || 0} 次`],
      ["CMS 外网解析", `${st.cms_resolves_remote || 0} 次`],
    ].map(([k, v]) => `<div class="cfg-box"><div class="cfg-k">${k}</div><div class="cfg-v">${v}</div></div>`).join("");

    const ips = st.local_ips || [];
    $("#local-ips-summary").textContent = `已识别 NAS 本机 IP（${ips.length} 个）`;
    $("#local-ips-list").innerHTML = ips.map((ip) => `<span class="ip-chip">${esc(ip)}</span>`).join("");

    renderProxyChart(st.history || []);
    renderCachedFiles(st.cached_files || []);
    renderEvents(st.recent_events || []);
  }

  function renderProxyChart(history) {
    const box = $("#proxy-chart");
    const list = history.slice(-24);
    if (!list.length) {
      box.innerHTML = `<div class="hint-text">暂无趋势数据（有播放或探测请求后自动绘制）</div>`;
      return;
    }
    const W = 560, H = 195, padL = 32, padR = 12, padT = 14, padB = 26;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const maxV = Math.max(4, ...list.map((b) => Math.max(b.local || 0, b.remote_302 || 0, b.cache_hit || 0, b.err_403 || 0)));
    const groupW = innerW / Math.max(list.length, 1);
    const barW = Math.max(3, Math.min(10, (groupW - 6) / 3));

    let grid = "", bars = "";
    for (let i = 0; i <= 4; i++) {
      const y = padT + (innerH * i) / 4;
      grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3"/>`;
      grid += `<text x="${padL - 6}" y="${y + 4}" text-anchor="end" fill="var(--text-muted)" font-size="10">${Math.round(maxV * (1 - i / 4))}</text>`;
    }
    list.forEach((b, i) => {
      const cx = padL + i * groupW + groupW / 2;
      [[b.local || 0, "var(--ink)", -barW * 1.1], [b.remote_302 || 0, "var(--green)", 0], [b.cache_hit || 0, "var(--teal)", barW * 1.1]].forEach(([v, color, dx]) => {
        if (v > 0) {
          const h = Math.max(2, (v / maxV) * innerH);
          bars += `<rect x="${cx + dx - barW / 2}" y="${padT + innerH - h}" width="${barW}" height="${h}" rx="2" fill="${color}"><title>${b.label} | 本机:${b.local} 外网302:${b.remote_302} 缓存命中:${b.cache_hit} 403:${b.err_403}</title></rect>`;
        }
      });
      if ((b.err_403 || 0) > 0) {
        const y403 = padT + innerH - Math.max(4, (b.err_403 / maxV) * innerH);
        bars += `<circle cx="${cx}" cy="${y403}" r="3.5" fill="var(--red)"><title>${b.label} 403:${b.err_403}</title></circle>`;
      }
      if (list.length <= 12 || i % Math.ceil(list.length / 8) === 0 || i === list.length - 1) {
        bars += `<text x="${cx}" y="${H - 8}" text-anchor="middle" fill="var(--text-muted)" font-size="10">${esc(b.label)}</text>`;
      }
    });
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;max-height:210px">${grid}${bars}</svg>`;
  }

  function renderCachedFiles(files) {
    $("#cached-files-count").textContent = `${files.length} 个文件`;
    $("#cached-files-tbody").innerHTML = files.length
      ? files.map((f) => `<tr><td><div class="truncate" title="${esc(f.file_name || f.pickcode)}"><strong>${esc(f.file_name || "(未在库中匹配)")}</strong></div>${f.file_path ? `<div class="sub-path" title="${esc(f.file_path)}">${esc(f.file_path)}</div>` : ""}</td><td class="mono">${esc(f.pickcode)}</td><td class="mono">${f.size ? fmtBytes(f.size) : "-"}</td><td><span class="badge badge-neutral">${f.cached_blocks} 块</span> <span class="hint-text">${fmtBytes(f.cached_bytes)}</span></td><td class="mono">${f.meta_ttl > 0 ? `${f.meta_ttl}s` : "-"}</td><td class="mono">${f.sig_ttl > 0 ? `${f.sig_ttl}s` : "-"}</td></tr>`).join("")
      : `<tr><td colspan="6" class="empty-cell">暂无缓存文件</td></tr>`;
  }

  function renderEvents(events) {
    const f = state.eventFilter;
    const list = events.filter((ev) => (f === "local" ? ev.mode.startsWith("local") : f === "remote" ? ev.mode === "remote_302" : f === "err" ? ev.status >= 400 || ev.cache === "err" : true));
    if (!list.length) {
      $("#events-tbody").innerHTML = `<tr><td colspan="9" class="empty-cell">暂无匹配请求记录</td></tr>`;
      return;
    }
    const modeBadge = { remote_302: `<span class="badge badge-green">外网 302</span>`, local_get: `<span class="badge badge-neutral">本机 GET</span>`, local_head: `<span class="badge badge-teal">本机 HEAD</span>` };
    const cacheBadge = { "302": `<span class="badge badge-green">直连302</span>`, "302_hit": `<span class="badge badge-teal">302缓存</span>`, "302_miss": `<span class="badge badge-green">302回源</span>`, "302_stale": `<span class="badge badge-amber">302兜底</span>`, cooldown: `<span class="badge badge-amber">限流熔断</span>`, hit: `<span class="badge badge-teal">块命中</span>`, miss: `<span class="badge badge-neutral">回源</span>`, mixed: `<span class="badge badge-amber">混合</span>`, meta_hit: `<span class="badge badge-teal">元命中</span>`, meta_miss: `<span class="badge badge-neutral">元回源</span>`, err: `<span class="badge badge-red">异常</span>` };
    $("#events-tbody").innerHTML = list
      .map((ev) => {
        const stCls = ev.status >= 400 ? "badge-red" : ev.status === 302 ? "badge-green" : "badge-neutral";
        return `<tr><td class="mono">${esc(ev.time)}</td><td>${modeBadge[ev.mode] || esc(ev.mode)}</td><td class="mono" title="${esc(ev.ip)}">${esc(ev.ip.length > 22 ? ev.ip.slice(0, 22) + "…" : ev.ip)}</td><td><div class="truncate" style="max-width:240px" title="${esc(ev.file_path || ev.file_name || ev.pickcode)}">${esc(ev.file_name || ev.pickcode)}</div>${ev.detail ? `<div class="sub-path" style="color:var(--red)">${esc(ev.detail)}</div>` : ""}</td><td class="mono">${ev.bytes ? fmtBytes(ev.bytes) : (ev.range || "-")}</td><td>${cacheBadge[ev.cache] || esc(ev.cache || "-")}</td><td><span class="badge ${stCls}">${ev.status}</span></td><td class="mono">${ev.ms} ms</td><td class="truncate" style="max-width:140px" title="${esc(ev.ua)}">${esc(ev.ua || "-")}</td></tr>`;
      })
      .join("");
  }

  $$("#event-filter-bar .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.eventFilter = btn.dataset.filter;
      $$("#event-filter-bar .pill-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.proxyStats) renderEvents(state.proxyStats.recent_events || []);
    });
  });

  async function clearProxyCache() {
    if (!confirm("确定清空 strm-proxy 的内存块缓存、元数据缓存和签名缓存吗？")) return;
    const res = await api("/api/proxy/cache/clear", { method: "POST" });
    if (res.ok) {
      const c = res.cleared || {};
      toast(`缓存已清空：块 ${c.blocks || 0} / 元数据 ${c.meta || 0} / 签名 ${c.sigs || 0}`);
      loadProxyStats();
      loadOverview();
    } else toast(res.msg || "清理失败", "err");
  }

  function formatDiagnoseHtml(rep) {
    return (
      `<div style="margin-bottom:10px;font-size:12px;color:var(--text-muted)">测试样本：<strong>${esc(rep.file_name || rep.pickcode || "无")}</strong></div>` +
      rep.steps.map((s) => `<div class="diag-step"><div><span class="badge ${s.ok ? "badge-green" : "badge-red"}">${s.ok ? "通过" : "异常"}</span><strong style="margin-left:8px">${esc(s.name)}</strong><span style="margin-left:8px;color:var(--text-muted)">${esc(s.detail)}</span></div><span class="mono">${s.ms} ms</span></div>`).join("")
    );
  }

  async function runDiagnose(btn, inModal = false) {
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/proxy/diagnose", { method: "POST", body: {} });
      if (res.ok && res.report) {
        const html = formatDiagnoseHtml(res.report);
        if (inModal) { $("#diag-modal-body").innerHTML = html; $("#diagnose-modal").classList.remove("hidden"); }
        else { $("#diagnose-card").classList.remove("hidden"); $("#diagnose-body").innerHTML = html; }
        toast(res.report.ok ? "全部自检项通过" : "部分自检项异常", res.report.ok ? "ok" : "warn");
        loadProxyStats();
        loadOverview();
      }
    } catch (e) {
      toast(e.message, "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  $("#btn-proxy-clear-cache").addEventListener("click", clearProxyCache);
  $("#btn-proxy-diagnose").addEventListener("click", (e) => runDiagnose(e.currentTarget, false));
  $("#btn-close-diagnose").addEventListener("click", () => $("#diagnose-card").classList.add("hidden"));

  // ================= MODULE F: PIPELINE GUARDIAN =================
  const PIPE_PHASE_LABELS = {
    idle: "空闲守护中",
    waiting_mdc: "等待 MDC 批次空闲",
    waiting_cd2: "CD2 上传防抖缓冲",
    prestaging_meta: "预置 NFO/海报到本地",
    syncing_cms: "CMS 增量同步中",
    verifying_fnos: "校验飞牛影视入库",
  };

  async function loadPipelineStatus() {
    try {
      const res = await api("/api/pipeline/status");
      if (!res.ok) return;
      const phase = res.phase || "idle";
      $("#pipe-phase-badge").textContent = PIPE_PHASE_LABELS[phase] || phase;
      $("#pipe-phase-badge").className = `badge ${phase === "idle" ? "badge-green" : "badge-teal"}`;
      $("#pipe-phase-detail").textContent = res.phase_detail || "";
      $$("#pipe-stages .pipe-stage").forEach((el) => {
        const st = el.dataset.stage;
        const active = st === phase || (st === "syncing_cms" && phase === "verifying_fnos");
        el.classList.toggle("active", active);
      });

      const patrol = res.patrol || {};
      const missCnt = patrol.missing_meta_count || 0;
      const downCnt = patrol.video_downgrades_count || 0;
      $("#pipe-kpi-missing").textContent = String(missCnt);
      $("#pipe-kpi-missing").className = `kpi-value ${missCnt > 0 ? "text-red" : "text-green"}`;
      $("#pipe-kpi-downgrade").textContent = String(downCnt);
      $("#pipe-kpi-downgrade").className = `kpi-value ${downCnt > 0 ? "text-red" : "text-green"}`;
      $("#pipe-kpi-watermark").textContent = `#${res.last_mdc_task_id || 0}`;
      $("#pipe-kpi-checked").textContent = patrol.checked_at ? patrol.checked_at.slice(5) : "未巡检";

      const cfg = res.config || {};
      $("#pipe-cfg-enabled").checked = cfg.enabled !== false;
      $("#pipe-cfg-prestage").checked = cfg.prestage_meta !== false;
      $("#pipe-cfg-autoheal").checked = cfg.auto_heal !== false;
      $("#pipe-cfg-debounce").value = String(cfg.debounce_sec ?? 45);
      $("#pipe-cfg-patrol").value = String(cfg.patrol_sec ?? 300);

      // Merge issues list
      const merged = new Map();
      for (const m of patrol.missing_meta || []) {
        merged.set(m.strm, {
          strm: m.strm,
          name: m.name,
          rel_dir: m.rel_dir,
          badges: [
            m.missing_nfo ? `<span class="badge badge-red">缺 NFO</span>` : "",
            m.missing_img ? `<span class="badge badge-amber">缺图片</span>` : "",
            m.cd2_recoverable ? `<span class="badge badge-teal">CD2 可补回</span>` : "",
          ].filter(Boolean),
        });
      }
      for (const d of patrol.video_downgrades || []) {
        const cur = merged.get(d.strm) || { strm: d.strm, name: d.name, rel_dir: d.rel_dir, badges: [] };
        cur.badges.push(`<span class="badge badge-red">飞牛 ${esc(d.trim_type)} 降级</span>`);
        merged.set(d.strm, cur);
      }

      const issues = Array.from(merged.values());
      $("#pipe-issues-tbody").innerHTML = issues.length
        ? issues
            .map(
              (it) => `<tr>
                <td class="mono"><strong>${esc(it.name)}</strong></td>
                <td><div style="display:flex;gap:4px;flex-wrap:wrap">${it.badges.join("")}</div></td>
                <td class="mono"><div class="truncate" style="max-width:460px" title="${esc(it.rel_dir)}">${esc(it.rel_dir)}</div></td>
                <td><button class="btn btn-primary btn-sm btn-pipe-repair" data-strm="${esc(it.strm)}">一键修复</button></td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="4" class="empty-cell">暂无异常（本地元数据与飞牛影视入库均正常）</td></tr>`;

      $$(".btn-pipe-repair").forEach((btn) => {
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          btn.textContent = "修复中...";
          try {
            const r = await api("/api/pipeline/repair", { method: "POST", body: { strm: btn.dataset.strm } });
            toast(r.msg || (r.ok ? "修复完成" : "修复失败"), r.ok ? "ok" : "warn");
            await loadPipelineStatus();
            loadOverview();
          } catch (e) {
            toast(e.message, "err");
            btn.disabled = false;
            btn.textContent = "一键修复";
          }
        });
      });

      const events = res.events || [];
      const kindMap = { webhook: "Webhook", prestage: "元数据预置", cms_sync: "CMS 同步", restore: "元数据补回", verify: "入库校验", heal: "自动修复" };
      $("#pipe-events-tbody").innerHTML = events.length
        ? events
            .map((ev) => {
              const lvlCls = ev.level === "ok" ? "badge-green" : ev.level === "err" ? "badge-red" : ev.level === "warn" ? "badge-amber" : "badge-neutral";
              return `<tr>
                <td class="mono">${esc(ev.time)}</td>
                <td><span class="badge ${lvlCls}">${esc(kindMap[ev.kind] || ev.kind)}</span></td>
                <td><strong>${esc(ev.title)}</strong></td>
                <td style="color:var(--text-secondary)">${esc(ev.detail)}</td>
              </tr>`;
            })
            .join("")
        : `<tr><td colspan="4" class="empty-cell">暂无流水线事件</td></tr>`;
    } catch (_) {}
  }

  $("#btn-pipe-refresh").addEventListener("click", loadPipelineStatus);
  $("#btn-pipe-save-cfg").addEventListener("click", async () => {
    const res = await api("/api/pipeline/config", {
      method: "POST",
      body: {
        enabled: $("#pipe-cfg-enabled").checked,
        prestage_meta: $("#pipe-cfg-prestage").checked,
        auto_heal: $("#pipe-cfg-autoheal").checked,
        debounce_sec: Number($("#pipe-cfg-debounce").value) || 45,
        patrol_sec: Number($("#pipe-cfg-patrol").value) || 300,
      },
    });
    toast(res.ok ? "流水线守护策略已保存" : "保存失败", res.ok ? "ok" : "err");
    if (res.ok) loadPipelineStatus();
  });

  async function triggerPatrol(autoHeal, btn) {
    btn.disabled = true;
    const orig = btn.textContent;
    btn.textContent = autoHeal ? "巡检修复中..." : "巡检中...";
    try {
      const res = await api("/api/pipeline/patrol", { method: "POST", body: { auto_heal: autoHeal } });
      if (res.ok) {
        const s = res.summary || {};
        toast(`巡检完成：缺元数据 ${s.missing_meta_count || 0} · 飞牛降级 ${s.video_downgrades_count || 0}` + (res.healed?.length ? ` · 已处理 ${res.healed.length} 项` : ""));
        loadPipelineStatus();
        loadOverview();
      }
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }
  $("#btn-pipe-patrol").addEventListener("click", (e) => triggerPatrol(false, e.currentTarget));
  $("#btn-pipe-patrol-heal").addEventListener("click", (e) => triggerPatrol(true, e.currentTarget));

  // ================= MODULE G: VPN MONITOR & VPS PROBES =================
  bindSubtabs("#vpn-bottom-tabs", "vpn-pane-");

  function renderSpeedSvg(samples) {
    const pts = samples || [];
    if (!pts.length) {
      return `<div class="hint-text" style="display:flex;align-items:center;justify-content:center;height:100%">正在建立下载流采样...</div>`;
    }
    const W = 1000, H = 100, padX = 14, padT = 12, padB = 12;
    const innerW = W - padX * 2, innerH = H - padT - padB;
    const vals = pts.map((p) => Number(p.bps || 0));
    const maxBps = Math.max(1024 * 1024, ...vals) * 1.12;
    const yOf = (bps) => padT + innerH - (Math.min(bps, maxBps) / maxBps) * innerH;
    const xOf = (i) => (pts.length === 1 ? W / 2 : padX + (i / (pts.length - 1)) * innerW);

    let guides = "";
    let yLabels = "";
    [0.5, 1.0].forEach((ratio) => {
      const v = maxBps * ratio;
      const y = yOf(v);
      const label = v >= 1024 * 1024 ? `${(v / 1048576).toFixed(0)}M` : `${Math.round(v / 1024)}K`;
      guides += `<line x1="${padX}" y1="${y.toFixed(1)}" x2="${W - padX}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="4 4" stroke-width="1" vector-effect="non-scaling-stroke"/>`;
      yLabels += `<span class="vpn-chart-ylabel" style="top:${y.toFixed(2)}%">${label}</span>`;
    });

    let polySvg = "";
    if (pts.length >= 2) {
      const poly = pts.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p.bps).toFixed(1)}`).join(" ");
      const area = `${xOf(0).toFixed(1)},${(padT + innerH).toFixed(1)} ${poly} ${xOf(pts.length - 1).toFixed(1)},${(padT + innerH).toFixed(1)}`;
      polySvg += `<polygon points="${area}" fill="var(--teal)" fill-opacity="0.11"/>`;
      polySvg += `<polyline fill="none" stroke="var(--teal)" stroke-width="1.8" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${poly}"/>`;
    }
    const dots = pts
      .map((p, i) => {
        const leftPct = (xOf(i) / W) * 100;
        const topPct = yOf(p.bps);
        return `<span class="vpn-pt-dot" style="left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;background:var(--teal)" title="${p.t}s · ${fmtSpeed(p.bps)} (${fmtMbps(p.bps)})"></span>`;
      })
      .join("");
    return `<div class="vpn-chart-shell"><div class="vpn-chart-yaxis">${yLabels}</div><div class="vpn-chart-plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${guides}${polySvg}</svg>${dots}</div></div>`;
  }

  function renderSpeedtestBanner(job) {
    const banner = $("#vpn-speedtest-banner");
    const btnAll = $("#btn-vpn-speed-all");
    if (!job || !job.running) {
      banner.classList.add("hidden");
      if (btnAll) {
        btnAll.disabled = false;
        btnAll.textContent = "全部测下载";
      }
      return;
    }
    banner.classList.remove("hidden");
    if (btnAll) {
      btnAll.disabled = true;
      btnAll.textContent = "下载测速中...";
    }
    const stepText = job.total > 1 ? ` (${Math.min(job.completed + 1, job.total)}/${job.total})` : "";
    $("#vpn-st-title").textContent = `正在测试下载速度 · ${job.current_node || ""}${stepText}`;
    $("#vpn-st-sub").textContent = job.restore_node
      ? `已临时切至「${job.current_node}」测速，完成后自动切回「${job.restore_node}」`
      : `当前主用节点直连代理流式下载测速（上限 ${job.duration_sec || 6} 秒）`;
    $("#vpn-st-src-badge").textContent = job.source_label || "Cloudflare 100MB";
    $("#vpn-st-cur").textContent = fmtSpeed(job.current_bps);
    $("#vpn-st-cur-mbps").textContent = fmtMbps(job.current_bps);
    $("#vpn-st-avg").textContent = fmtSpeed(job.avg_bps);
    $("#vpn-st-avg-mbps").textContent = fmtMbps(job.avg_bps);
    $("#vpn-st-peak").textContent = fmtSpeed(job.peak_bps);
    $("#vpn-st-peak-mbps").textContent = fmtMbps(job.peak_bps);
    $("#vpn-st-bytes").textContent = fmtBytes(job.bytes, 1);
    $("#vpn-st-ttfb").textContent = `TTFB ${job.ttfb_ms || "--"} ms · ${Number(job.elapsed_sec || 0).toFixed(1)}s / ${job.duration_sec || 6}s`;
    $("#vpn-st-bar").style.width = `${Math.min(100, Math.max(0, Number(job.progress_pct || 0)))}%`;
    $("#vpn-st-svg").innerHTML = renderSpeedSvg(job.samples || []);

    // Lightweight inline update on active card without re-rendering full grid
    const activeStrip = document.querySelector(`.vpn-dl-strip[data-dl-node="${CSS.escape(job.current_node || "")}"]`);
    if (activeStrip) {
      const spVal = activeStrip.querySelector(".vpn-dl-live-val");
      const spBar = activeStrip.querySelector(".vpn-dl-live-bar");
      if (spVal) spVal.textContent = `${fmtSpeed(job.current_bps)} (${fmtMbps(job.current_bps)}) · ${job.progress_pct || 0}%`;
      if (spBar) spBar.style.width = `${Math.min(100, Number(job.progress_pct || 0))}%`;
    }
  }

  function stopVpnSpeedPoll() {
    if (state.vpnSpeedTimer) {
      clearInterval(state.vpnSpeedTimer);
      state.vpnSpeedTimer = null;
    }
  }

  function startVpnSpeedPoll() {
    if (state.vpnSpeedTimer) return;
    state.vpnWasSpeedRunning = true;
    state.vpnSpeedTimer = setInterval(async () => {
      try {
        const res = await api("/api/vpn/speedtest/status");
        if (!res.ok) return;
        const prevNode = state.vpnSpeedJob?.current_node;
        const job = res.job;
        state.vpnSpeedJob = job;
        renderSpeedtestBanner(job);
        if (job && job.running && prevNode && prevNode !== job.current_node) {
          // Moved to next node in multi-node queue; refresh node cards to show completed result
          loadVpnStatus();
        }
        if (!job || !job.running) {
          stopVpnSpeedPoll();
          if (state.vpnWasSpeedRunning) {
            state.vpnWasSpeedRunning = false;
            const results = job?.results || [];
            if (job?.cancelled) {
              toast("下载测速已停止并恢复原节点", "warn");
            } else if (results.length === 1) {
              const r = results[0];
              toast(
                r.ok ? `${r.node} 下载均速 ${fmtSpeed(r.avg_bps)} (${fmtMbps(r.avg_bps)})` : `${r.node} 下载测速失败：${r.error || "超时"}`,
                r.ok ? "ok" : "warn"
              );
            } else if (results.length > 1) {
              const okCnt = results.filter((x) => x.ok).length;
              toast(`全部下载测速完成（${okCnt}/${results.length} 成功），已自动恢复原节点`);
            }
            loadVpnStatus();
            loadOverview();
          }
        }
      } catch (_) {}
    }, 380);
  }

  async function triggerVpnSpeedtest(nodeName = null) {
    const src = $("#vpn-speedsrc-select")?.value || "cloudflare";
    const body = { source: src, group: state.vpnSelectedGroup || "", duration_sec: 6 };
    if (nodeName) body.node = nodeName;
    const res = await api("/api/vpn/speedtest/start", { method: "POST", body });
    if (!res.ok) {
      toast(res.msg || "无法启动下载测速", "warn");
      return;
    }
    state.vpnSpeedJob = res.job;
    toast(res.msg || "已开始下载测速");
    renderSpeedtestBanner(res.job);
    if (state.vpnStatus) {
      state.vpnStatus.speedtest = res.job;
      renderVpnView(state.vpnStatus);
    }
    startVpnSpeedPoll();
  }

  function renderLatencySvg(history, greenMs = 200, yellowMs = 450) {
    const pts = history || [];
    if (!pts.length) {
      return `<div class="hint-text" style="display:flex;align-items:center;justify-content:center;height:100%">暂无历史曲线，点击「测延迟」立即采样</div>`;
    }
    const W = 1000, H = 100, padX = 14, padT = 12, padB = 12;
    const innerW = W - padX * 2, innerH = H - padT - padB;
    const validVals = pts.filter((p) => p.ok && p.ms > 0).map((p) => p.ms);
    const maxV = Math.max(yellowMs + 80, ...validVals, 300);

    const yOf = (ms) => padT + innerH - (Math.min(ms, maxV) / maxV) * innerH;
    const xOf = (i) => (pts.length === 1 ? W / 2 : padX + (i / (pts.length - 1)) * innerW);

    let guides = "";
    let yLabels = "";
    [greenMs, yellowMs].forEach((th, idx) => {
      if (th <= maxV) {
        const y = yOf(th);
        const col = idx === 0 ? "var(--green)" : "var(--amber)";
        guides += `<line x1="${padX}" y1="${y.toFixed(1)}" x2="${W - padX}" y2="${y.toFixed(1)}" stroke="${col}" stroke-opacity="0.38" stroke-dasharray="4 4" stroke-width="1" vector-effect="non-scaling-stroke"/>`;
        yLabels += `<span class="vpn-chart-ylabel" style="top:${y.toFixed(2)}%">${th}</span>`;
      }
    });

    // Build contiguous segments of valid points
    let segments = [];
    let cur = [];
    pts.forEach((p, i) => {
      if (p.ok && p.ms > 0) cur.push([xOf(i), yOf(p.ms), p]);
      else {
        if (cur.length) { segments.push(cur); cur = []; }
      }
    });
    if (cur.length) segments.push(cur);

    let lines = "";
    segments.forEach((seg) => {
      if (seg.length >= 2) {
        const poly = seg.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
        const area = `${seg[0][0].toFixed(1)},${(padT + innerH).toFixed(1)} ${poly} ${seg[seg.length - 1][0].toFixed(1)},${(padT + innerH).toFixed(1)}`;
        lines += `<polygon points="${area}" fill="var(--ink)" fill-opacity="0.06"/>`;
        lines += `<polyline fill="none" stroke="var(--ink)" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${poly}"/>`;
      }
    });

    let dots = "";
    pts.forEach((p, i) => {
      const leftPct = (xOf(i) / W) * 100;
      if (p.ok && p.ms > 0) {
        const topPct = yOf(p.ms);
        const col = p.ms <= greenMs ? "var(--green)" : p.ms <= yellowMs ? "var(--amber)" : "var(--red)";
        dots += `<span class="vpn-pt-dot" style="left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;background:${col}" title="${esc(p.t)} · ${p.ms} ms"></span>`;
      } else {
        dots += `<span class="vpn-pt-dot" style="left:${leftPct.toFixed(2)}%;top:${padT}%;background:var(--red)" title="${esc(p.t)} · 超时"></span>`;
      }
    });

    return `<div class="vpn-chart-shell"><div class="vpn-chart-yaxis">${yLabels}</div><div class="vpn-chart-plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${guides}${lines}</svg>${dots}</div></div>`;
  }

  async function loadVpnStatus() {
    try {
      const res = await api("/api/vpn/status");
      if (!res.ok) return;
      state.vpnStatus = res;
      renderVpnView(res);
    } catch (_) {}
  }

  function renderVpnView(d) {
    $("#vpn-core-subtitle").textContent = d.online
      ? `Mihomo ${d.version || ""} · ${d.mode || "Rule"} 模式 · 端口 7890 · 控制接口在线`
      : "本地 Mihomo / CrashCore 控制接口离线";

    // Sync controls
    const groups = d.groups || [];
    const selGrp = state.vpnSelectedGroup && groups.some((g) => g.name === state.vpnSelectedGroup)
      ? state.vpnSelectedGroup
      : (d.active_group || (groups[0]?.name || ""));
    state.vpnSelectedGroup = selGrp;
    const grpSelect = $("#vpn-group-select");
    if (groups.length) {
      grpSelect.innerHTML = groups
        .map((g) => `<option value="${esc(g.name)}" ${g.name === selGrp ? "selected" : ""}>${esc(g.name)} (${esc(g.now || "-")})</option>`)
        .join("");
    }
    if (d.config?.test_url && Array.from($("#vpn-testurl-select").options).some((o) => o.value === d.config.test_url)) {
      $("#vpn-testurl-select").value = d.config.test_url;
    }
    if (d.config?.probe_interval_sec != null) {
      const iv = String(d.config.probe_interval_sec);
      if (Array.from($("#vpn-interval-select").options).some((o) => o.value === iv)) $("#vpn-interval-select").value = iv;
    }

    // Active node KPI
    const an = d.active_node;
    const lampEl = $("#vpn-kpi-lamp");
    if (an) {
      lampEl.className = `signal-lamp lamp-${an.lamp || "unknown"}`;
      $("#vpn-kpi-ms").textContent = an.ok && an.ms > 0 ? `${an.ms} ms` : (an.lamp === "unknown" ? "待测速" : "超时");
      $("#vpn-kpi-active-sub").textContent = `${an.name} · ${an.type} · 均值 ${an.avg_ms || "--"} ms`;
    } else {
      lampEl.className = "signal-lamp lamp-unknown";
      $("#vpn-kpi-ms").textContent = "--";
      $("#vpn-kpi-active-sub").textContent = "未识别节点";
    }

    const tr = d.traffic || {};
    $("#vpn-kpi-speed").textContent = `↓ ${fmtSpeed(tr.rx_bps)} · ↑ ${fmtSpeed(tr.tx_bps)}`;
    $("#vpn-kpi-total-bytes").textContent = `累计 ↓ ${fmtBytes(tr.download_total, 1)} · ↑ ${fmtBytes(tr.upload_total, 1)}`;
    $("#vpn-kpi-conns").textContent = `${tr.active_conns || 0} 连接`;
    const pr = d.proc || {};
    $("#vpn-kpi-proc").textContent = `${pr.name || "CrashCore"} CPU ${Number(pr.cpu_pct || 0).toFixed(1)}% · 内存 ${fmtBytes(pr.rss_bytes, 1)}`;

    $("#vpn-kpi-probes").textContent = `${d.probes_online || 0} / ${d.probes_total || 0} 在线`;
    $("#vpn-kpi-probes-sub").textContent = d.probes_total > 0 ? "已绑定探针的节点自动显示 VPS 硬件与月流量" : "点击右上角「部署 VPS 探针」接入远端服务器";

    // Filter nodes for current selected group (show all real nodes, highlight active in selected group)
    const curGroupObj = groups.find((g) => g.name === selGrp);
    const curGroupNow = curGroupObj?.now || "";
    const curGroupCanSelect = curGroupObj?.type === "Selector";
    const greenMs = d.config?.green_ms || 200;
    const yellowMs = d.config?.yellow_ms || 450;
    const stJob = d.speedtest || state.vpnSpeedJob;
    state.vpnSpeedJob = stJob;
    const anySpeedRunning = Boolean(stJob && stJob.running);
    renderSpeedtestBanner(stJob);
    if (anySpeedRunning) startVpnSpeedPoll();

    const nodes = d.nodes || [];
    if (!nodes.length) {
      $("#vpn-node-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">未读取到可用代理节点</div>`;
    } else {
      $("#vpn-node-grid").innerHTML = nodes
        .map((n) => {
          const isPinned = state.vpnPinnedNodes.has(n.name);
          const isTesting = state.vpnTestingNodes.has(n.name);
          const isSpeedThis = anySpeedRunning && stJob.current_node === n.name;
          const isSelected = n.name === curGroupNow;
          const msText = isTesting ? "测速中..." : (n.ok && n.ms > 0 ? `${n.ms} ms` : (n.lamp === "unknown" ? "待测" : "超时"));
          const msCls = isTesting ? "ms-unknown" : `ms-${n.lamp || "unknown"}`;

          let dlStripHtml = "";
          if (isSpeedThis) {
            dlStripHtml = `<div class="vpn-dl-strip is-running" data-dl-node="${esc(n.name)}">
              <div class="vpn-dl-strip-main">
                <strong class="text-teal">正在下载测速...</strong>
                <span class="vpn-dl-live-val">${fmtSpeed(stJob.current_bps)} (${fmtMbps(stJob.current_bps)}) · ${stJob.progress_pct || 0}%</span>
              </div>
              <div class="meter-track" style="margin-top:6px"><div class="meter-fill fill-teal vpn-dl-live-bar" style="width:${stJob.progress_pct || 0}%"></div></div>
            </div>`;
          } else if (n.speedtest) {
            const sp = n.speedtest;
            dlStripHtml = sp.ok
              ? `<div class="vpn-dl-strip" data-dl-node="${esc(n.name)}">
                  <div class="vpn-dl-strip-main">
                    <span>下载均速 <strong class="text-teal">${fmtSpeed(sp.avg_bps)}</strong> <span class="hint-text">(${fmtMbps(sp.avg_bps)})</span></span>
                    <span class="hint-text">峰值 ${fmtSpeed(sp.peak_bps)}</span>
                  </div>
                  <div class="vpn-dl-strip-sub">
                    <span>${esc(sp.source_label || sp.source || "")} · ${fmtBytes(sp.bytes, 1)} · TTFB ${sp.ttfb_ms || "--"}ms</span>
                    <span>${esc(sp.tested_at || "")}</span>
                  </div>
                </div>`
              : `<div class="vpn-dl-strip" data-dl-node="${esc(n.name)}">
                  <div class="vpn-dl-strip-main">
                    <span class="text-red">下载测速失败</span>
                    <span class="hint-text">${esc(sp.tested_at || "")}</span>
                  </div>
                  <div class="vpn-dl-strip-sub"><span class="truncate">${esc(sp.error || "连接超时")}</span></div>
                </div>`;
          }

          let vpsHtml = "";
          if (n.probe) {
            const vp = n.probe;
            const qPct = vp.quota_gb > 0 ? vp.quota_pct : 0;
            vpsHtml = `<div class="vpn-vps-strip">
              <div class="vpn-vps-strip-head">
                <strong>VPS · ${esc(vp.label)}</strong>
                <span class="badge ${vp.online ? "badge-green" : "badge-red"}">${vp.online ? "在线" : "离线"}</span>
              </div>
              <div class="vpn-vps-strip-metrics">
                <span>CPU ${Number(vp.cpu_pct || 0).toFixed(1)}%</span>
                <span>内存 ${Number(vp.mem_pct || 0).toFixed(1)}%</span>
                <span>月流量 ${fmtBytes(vp.month_total_bytes, 1)}${vp.quota_gb > 0 ? ` / ${vp.quota_gb} GB` : ""}</span>
              </div>
              ${vp.quota_gb > 0 ? `<div class="meter-track" style="margin-top:6px"><div class="meter-fill ${qPct > 85 ? "fill-ink" : "fill-teal"}" style="width:${qPct}%"></div></div>` : ""}
            </div>`;
          }

          return `<article class="vpn-node-card ${isSelected ? "is-active" : ""} ${isPinned ? "pinned" : ""}" data-node="${esc(n.name)}">
            <div class="vpn-node-top">
              <div style="min-width:0;flex:1">
                <div class="vpn-node-ident">
                  <i class="signal-lamp lamp-${n.lamp || "unknown"}" title="状态灯"></i>
                  <span class="vpn-node-name" title="${esc(n.name)}">${esc(n.name)}</span>
                </div>
                <div class="vpn-node-tags">
                  <span class="badge badge-neutral">${esc(n.type)}</span>
                  ${n.udp ? `<span class="badge badge-neutral">UDP</span>` : ""}
                  ${isSelected ? `<span class="badge badge-ink">使用中</span>` : ""}
                </div>
              </div>
              <div class="vpn-node-ms ${msCls}">${msText}</div>
            </div>

            <div class="vpn-node-stats">
              <span>连接 ${n.conns || 0}</span>
              <span>↓ ${fmtSpeed(n.rx_bps)} · ↑ ${fmtSpeed(n.tx_bps)}</span>
            </div>

            ${dlStripHtml}
            ${vpsHtml}

            <div class="vpn-node-actions">
              <div class="filter-bar">
                <button class="btn btn-secondary btn-sm vpn-stop-prop btn-vpn-test-one" data-node="${esc(n.name)}" ${isTesting ? "disabled" : ""}>${isTesting ? "测延迟..." : "测延迟"}</button>
                <button class="btn btn-secondary btn-sm vpn-stop-prop btn-vpn-speed-one" data-node="${esc(n.name)}" ${anySpeedRunning ? "disabled" : ""}>${isSpeedThis ? "测速中..." : "测下载"}</button>
                ${
                  curGroupCanSelect
                    ? `<button class="btn ${isSelected ? "btn-ghost" : "btn-primary"} btn-sm vpn-stop-prop btn-vpn-switch" data-node="${esc(n.name)}" ${isSelected || anySpeedRunning ? "disabled" : ""}>${isSelected ? "使用中" : "切换"}</button>`
                    : ""
                }
                <button class="btn btn-ghost btn-sm vpn-stop-prop btn-vpn-bind" data-node="${esc(n.name)}" title="绑定或更换 VPS 探针">${n.probe ? "换探针" : "+探针"}</button>
              </div>
              <span class="vpn-expand-cue">${isPinned ? "收起 ▲" : "曲线 ▼"}</span>
            </div>

            <div class="vpn-chart-drawer">
              <div class="vpn-chart-meta">
                <span>延迟 · 均 ${n.avg_ms || "--"} ms · 最小 ${n.min_ms || "--"} · 最大 ${n.max_ms || "--"}</span>
                <span>可用率 ${n.avail_pct ?? "--"}% (${(n.history || []).length}点)</span>
              </div>
              <div class="vpn-spark-wrap">${renderLatencySvg(n.history, greenMs, yellowMs)}</div>
              ${
                n.speedtest && n.speedtest.ok && (n.speedtest.samples || []).length
                  ? `<div class="vpn-dl-spark-box">
                      <div class="vpn-chart-meta">
                        <span>下载速度曲线 · 均 ${fmtSpeed(n.speedtest.avg_bps)} (${fmtMbps(n.speedtest.avg_bps)})</span>
                        <span>峰值 ${fmtSpeed(n.speedtest.peak_bps)} · ${Number(n.speedtest.duration_sec || 0).toFixed(1)}s</span>
                      </div>
                      <div class="vpn-spark-wrap">${renderSpeedSvg(n.speedtest.samples)}</div>
                    </div>`
                  : ""
              }
              ${
                n.probe
                  ? `<div class="vpn-chart-meta" style="margin-top:8px;margin-bottom:0">
                      <span>VPS 出口 ↓${fmtSpeed(n.probe.net_rx_bps)} ↑${fmtSpeed(n.probe.net_tx_bps)} · 硬盘 ${n.probe.disk_pct}%</span>
                      <span>运行 ${fmtDuration(n.probe.uptime_sec)}</span>
                    </div>`
                  : ""
              }
            </div>
          </article>`;
        })
        .join("");

      $$(".vpn-stop-prop").forEach((el) => el.addEventListener("click", (e) => e.stopPropagation()));
      $$(".vpn-node-card").forEach((card) => {
        card.addEventListener("click", () => {
          const name = card.dataset.node;
          if (state.vpnPinnedNodes.has(name)) state.vpnPinnedNodes.delete(name);
          else state.vpnPinnedNodes.add(name);
          card.classList.toggle("pinned", state.vpnPinnedNodes.has(name));
          const cue = card.querySelector(".vpn-expand-cue");
          if (cue) cue.textContent = state.vpnPinnedNodes.has(name) ? "收起 ▲" : "曲线 ▼";
        });
      });

      $$(".btn-vpn-test-one").forEach((b) =>
        b.addEventListener("click", async () => {
          const name = b.dataset.node;
          state.vpnTestingNodes.add(name);
          renderVpnView(state.vpnStatus);
          try {
            const r = await api("/api/vpn/test", { method: "POST", body: { node: name, url: $("#vpn-testurl-select").value } });
            const it = (r.results || [])[0];
            toast(it && it.ok ? `${name}：${it.ms} ms` : `${name}：测速超时`, it && it.ok ? "ok" : "warn");
          } finally {
            state.vpnTestingNodes.delete(name);
            loadVpnStatus();
          }
        })
      );

      $$(".btn-vpn-speed-one").forEach((b) =>
        b.addEventListener("click", () => triggerVpnSpeedtest(b.dataset.node))
      );

      $$(".btn-vpn-switch").forEach((b) =>
        b.addEventListener("click", async () => {
          const name = b.dataset.node;
          const r = await api("/api/vpn/select", { method: "POST", body: { group: state.vpnSelectedGroup, node: name } });
          toast(r.msg || (r.ok ? "切换成功" : "切换失败"), r.ok ? "ok" : "err");
          loadVpnStatus();
          loadOverview();
        })
      );

      $$(".btn-vpn-bind").forEach((b) =>
        b.addEventListener("click", () => openVpnBindModal(b.dataset.node))
      );
    }

    // Subscriptions table
    const subs = d.subscriptions || [];
    $("#vpn-tab-subs-cnt").textContent = String(subs.length);
    if ($("#vpn-sub-bk-cnt")) $("#vpn-sub-bk-cnt").textContent = String(d.backup_count || 0);
    $("#vpn-subs-tbody").innerHTML = subs.length
      ? subs
          .map((s) => {
            const ui = s.userinfo || {};
            const used = Number(ui.upload || 0) + Number(ui.download || 0);
            const total = Number(ui.total || 0);
            const expTs = Number(ui.expire || 0);
            const expStr = expTs > 0 ? new Date(expTs * 1000).toLocaleDateString("zh-CN") : "";
            const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0;
            const modeBadge = s.mode === "replace"
              ? `<span class="badge badge-ink">主配置</span>`
              : `<span class="badge badge-teal">叠加节点池</span>`;
            const stBadge = s.last_error
              ? `<span class="badge badge-red" title="${esc(s.last_error)}">异常</span>`
              : s.enabled
                ? `<span class="badge badge-green">生效中</span>`
                : `<span class="badge badge-neutral">已停用</span>`;
            const maskedUrl = s.url.length > 56 ? `${s.url.slice(0, 38)}…${s.url.slice(-12)}` : s.url;
            const fetchLbl = { auto: "自动", direct: "直连", proxy: "代理" }[s.fetch_mode || "auto"] || "自动";
            return `<tr>
              <td><strong>${esc(s.name)}</strong><div class="sub-path" style="display:flex;gap:4px;margin-top:3px">${modeBadge} ${stBadge}</div></td>
              <td class="mono"><div class="truncate" style="max-width:300px" title="${esc(s.url)}">${esc(maskedUrl)}</div><div class="sub-path">通道：${fetchLbl}${s.size_bytes ? ` · ${fmtBytes(s.size_bytes, 1)}` : ""}</div></td>
              <td class="mono">
                <strong>${s.node_count || 0} 节点</strong>${expStr ? ` <span class="hint-text">· 至 ${esc(expStr)}</span>` : ""}
                ${
                  total > 0
                    ? `<div class="sub-path">${fmtBytes(used, 1)} / ${fmtBytes(total, 1)} (${pct}%)</div>
                       <div class="meter-track" style="margin-top:3px"><div class="meter-fill ${pct > 85 ? "fill-ink" : "fill-teal"}" style="width:${pct}%"></div></div>`
                    : `<div class="sub-path">未返回流量头</div>`
                }
              </td>
              <td class="mono">${esc(s.updated_at || "未拉取")}${s.last_error ? `<div class="sub-path" style="color:var(--red);max-width:145px" title="${esc(s.last_error)}">${esc(s.last_error.slice(0, 24))}</div>` : ""}</td>
              <td>
                <div class="filter-bar" style="gap:4px">
                  <button class="btn btn-secondary btn-sm btn-sub-upd" data-id="${esc(s.id)}">更新</button>
                  <button class="btn btn-ghost btn-sm btn-sub-tog" data-id="${esc(s.id)}">${s.mode === "replace" ? "设为当前" : (s.enabled ? "停用" : "启用")}</button>
                  ${s.is_builtin_main ? "" : `<button class="btn btn-danger btn-sm btn-sub-del" data-id="${esc(s.id)}">删除</button>`}
                </div>
              </td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="5" class="empty-cell">暂无订阅链接，点击上方「+ 订阅链接」导入 Clash / Base64 订阅</td></tr>`;

    $$(".btn-sub-upd").forEach((b) =>
      b.addEventListener("click", async () => {
        b.disabled = true;
        b.textContent = "更新中...";
        try {
          const r = await api("/api/vpn/subs/update", { method: "POST", body: { id: b.dataset.id } });
          toast(r.msg || (r.ok ? "更新成功" : "更新失败"), r.ok ? "ok" : "err");
          loadVpnStatus();
          loadOverview();
        } finally {
          b.disabled = false;
          b.textContent = "更新";
        }
      })
    );
    $$(".btn-sub-tog").forEach((b) =>
      b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          const r = await api("/api/vpn/subs/toggle", { method: "POST", body: { id: b.dataset.id } });
          toast(r.msg || (r.ok ? "已切换" : "操作失败"), r.ok ? "ok" : "err");
          loadVpnStatus();
          loadOverview();
        } finally {
          b.disabled = false;
        }
      })
    );
    $$(".btn-sub-del").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("确定删除该订阅并热重载配置吗？")) return;
        const r = await api("/api/vpn/subs/delete", { method: "POST", body: { id: b.dataset.id } });
        toast(r.msg || (r.ok ? "已删除" : "删除失败"), r.ok ? "ok" : "err");
        loadVpnStatus();
        loadOverview();
      })
    );

    // VPS Probes table
    const probes = d.probes || [];
    $("#vpn-tab-probes-cnt").textContent = String(probes.length);
    $("#vpn-probes-tbody").innerHTML = probes.length
      ? probes
          .map(
            (p) => `<tr>
              <td><strong>${esc(p.label)}</strong> <span class="badge badge-neutral">${p.mode === "pull" ? "拉取" : "上报"}</span><div class="sub-path">${esc(p.agent_id)}${p.os ? ` · ${esc(p.os)}` : ""}${p.pull_url ? ` · ${esc(p.pull_url)}` : ""}</div></td>
              <td><span class="badge ${p.online ? "badge-green" : "badge-red"}">${p.online ? "在线" : "离线"}</span>${!p.online && p.pull_error ? `<div class="sub-path" style="color:var(--red);max-width:120px" title="${esc(p.pull_error)}">${esc(p.pull_error.slice(0, 26))}</div>` : ""}</td>
              <td class="mono">${Number(p.cpu_pct || 0).toFixed(1)}% <span class="hint-text">(${p.cpu_cores || "-"}核)</span><div class="sub-path">负载 ${(p.load || [0,0,0]).map((x) => Number(x).toFixed(2)).join("/")}</div></td>
              <td class="mono">${Number(p.mem_pct || 0).toFixed(1)}%<div class="sub-path">${fmtBytes(p.mem_used, 1)} / ${fmtBytes(p.mem_total, 1)}</div></td>
              <td class="mono">${Number(p.disk_pct || 0).toFixed(1)}%<div class="sub-path">${fmtBytes(p.disk_used, 1)} / ${fmtBytes(p.disk_total, 1)}</div></td>
              <td class="mono">${fmtBytes(p.month_total_bytes, 1)}${p.quota_gb > 0 ? ` / ${p.quota_gb} GB (${p.quota_pct}%)` : ""}<div class="sub-path">↓${fmtBytes(p.month_rx_bytes, 1)} ↑${fmtBytes(p.month_tx_bytes, 1)}</div></td>
              <td class="mono">↓ ${fmtSpeed(p.net_rx_bps)}<div class="sub-path">↑ ${fmtSpeed(p.net_tx_bps)}</div></td>
              <td>
                <button class="btn btn-secondary btn-sm btn-probe-edit" data-id="${esc(p.agent_id)}">配额</button>
                <button class="btn btn-danger btn-sm btn-probe-del" data-id="${esc(p.agent_id)}">删除</button>
              </td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="8" class="empty-cell">暂未接入 VPS 探针，点击上方「部署 VPS 探针」获取一键安装命令</td></tr>`;

    $$(".btn-probe-edit").forEach((b) =>
      b.addEventListener("click", () => {
        const p = probes.find((x) => x.agent_id === b.dataset.id);
        if (!p) return;
        state.vpnEditProbeId = p.agent_id;
        $("#vpn-pe-title").textContent = `编辑探针 · ${p.agent_id}`;
        $("#vpn-pe-label").value = p.label || p.agent_id;
        $("#vpn-pe-quota").value = String(p.quota_gb ?? 1000);
        $("#vpn-pe-reset").value = String(p.reset_day ?? 1);
        $("#vpn-probe-edit-modal").classList.remove("hidden");
      })
    );
    $$(".btn-probe-del").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm(`确定移除探针 ${b.dataset.id} 的记录吗？（VPS 上如需停用请执行卸载命令）`)) return;
        await api("/api/vpn/probe/delete", { method: "POST", body: { agent_id: b.dataset.id } });
        toast("已删除探针记录");
        loadVpnStatus();
      })
    );

    // Top connections table
    const conns = tr.top_connections || [];
    $("#vpn-tab-conns-cnt").textContent = String(tr.active_conns || 0);
    $("#vpn-conns-tbody").innerHTML = conns.length
      ? conns
          .map(
            (c) => `<tr>
              <td class="mono"><div class="truncate" style="max-width:300px" title="${esc(c.host)}">${esc(c.host)}</div></td>
              <td><span class="badge badge-neutral">${esc((c.network || "").toUpperCase())}</span></td>
              <td class="mono"><div class="truncate" style="max-width:140px">${esc(c.rule || "-")}</div></td>
              <td class="mono"><div class="truncate" style="max-width:165px" title="${esc(c.chains)}">${esc(c.chains)}</div></td>
              <td class="mono">${fmtBytes(c.dl, 1)}</td>
              <td class="mono">${fmtBytes(c.ul, 1)}</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty-cell">暂无活跃连接</td></tr>`;
  }

  function updateVpnInstallCmd() {
    const tok = state.vpnStatus?.probe_token || "";
    const id = ($("#vp-gen-id").value.trim() || "la-vps").replace(/[^a-zA-Z0-9._-]/g, "");
    const label = $("#vp-gen-label").value.trim() || id;
    const hub = $("#vp-gen-hub").value.trim().replace(/\/+$/, "") || `http://${location.hostname}:29529`;
    const url = `${hub}/api/vpn/probe/install.sh?token=${encodeURIComponent(tok)}&id=${encodeURIComponent(id)}&label=${encodeURIComponent(label)}&hub=${encodeURIComponent(hub)}`;
    $("#vp-install-cmd").value = `curl -fsSL "${url}" | sudo bash`;
  }

  function openVpnBindModal(nodeName) {
    state.vpnBindNode = nodeName;
    $("#vpn-bind-title").textContent = `绑定探针 · ${nodeName}`;
    const probes = state.vpnStatus?.probes || [];
    const curNode = (state.vpnStatus?.nodes || []).find((x) => x.name === nodeName);
    const curBound = curNode?.bound_probe_id || "";
    $("#vpn-bind-select").innerHTML =
      `<option value="">（不绑定探针）</option>` +
      probes.map((p) => `<option value="${esc(p.agent_id)}" ${p.agent_id === curBound ? "selected" : ""}>${esc(p.label)} (${esc(p.agent_id)} · ${p.online ? "在线" : "离线"})</option>`).join("");
    $("#vpn-bind-modal").classList.remove("hidden");
  }

  $("#vpn-group-select").addEventListener("change", (e) => {
    state.vpnSelectedGroup = e.target.value;
    if (state.vpnStatus) renderVpnView(state.vpnStatus);
  });
  $("#vpn-testurl-select").addEventListener("change", async (e) => {
    await api("/api/vpn/config", { method: "POST", body: { test_url: e.target.value } });
    toast("测速目标已更新");
  });
  $("#vpn-interval-select").addEventListener("change", async (e) => {
    await api("/api/vpn/config", { method: "POST", body: { probe_interval_sec: Number(e.target.value) } });
    toast("后台延迟采样间隔已更新");
  });
  $("#btn-vpn-refresh").addEventListener("click", loadVpnStatus);
  $("#btn-vpn-test-all").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "全节点测延迟...";
    try {
      const r = await api("/api/vpn/test", { method: "POST", body: { url: $("#vpn-testurl-select").value } });
      const okCnt = (r.results || []).filter((x) => x.ok).length;
      toast(`延迟测速完成：${okCnt}/${(r.results || []).length} 个节点可用`);
      loadVpnStatus();
      loadOverview();
    } finally {
      btn.disabled = false;
      btn.textContent = "全部测延迟";
    }
  });

  $("#btn-vpn-speed-all").addEventListener("click", () => triggerVpnSpeedtest(null));
  $("#btn-vpn-speed-stop").addEventListener("click", async (e) => {
    e.currentTarget.disabled = true;
    try {
      const r = await api("/api/vpn/speedtest/stop", { method: "POST", body: {} });
      toast(r.msg || "正在停止...", "warn");
    } finally {
      setTimeout(() => { $("#btn-vpn-speed-stop").disabled = false; }, 1000);
    }
  });

  $("#btn-vpn-add-sub").addEventListener("click", () => {
    $("#vs-name").value = "";
    $("#vs-url").value = "";
    $("#vs-mode").value = "overlay";
    $("#vs-fetch-mode").value = "auto";
    $("#vpn-sub-modal").classList.remove("hidden");
    setTimeout(() => $("#vs-url").focus(), 50);
  });
  $("#btn-close-vpn-sub").addEventListener("click", () => $("#vpn-sub-modal").classList.add("hidden"));
  $("#btn-cancel-vpn-sub").addEventListener("click", () => $("#vpn-sub-modal").classList.add("hidden"));
  $("#btn-save-vpn-sub").addEventListener("click", async (e) => {
    const url = $("#vs-url").value.trim();
    if (!url) return toast("请输入订阅链接 URL", "warn");
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "拉取校验并重载中...";
    try {
      const r = await api("/api/vpn/subs/add", {
        method: "POST",
        body: {
          name: $("#vs-name").value.trim(),
          url,
          mode: $("#vs-mode").value,
          fetch_mode: $("#vs-fetch-mode").value,
        },
      });
      toast(r.msg || (r.ok ? "订阅导入成功" : "导入失败"), r.ok ? "ok" : "err");
      if (r.ok) {
        $("#vpn-sub-modal").classList.add("hidden");
        loadVpnStatus();
        loadOverview();
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "拉取校验并热重载应用";
    }
  });

  $("#btn-vpn-sub-update-all").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "更新全部中...";
    try {
      const r = await api("/api/vpn/subs/update", { method: "POST", body: {} });
      toast(r.msg || (r.ok ? "已更新" : "更新失败"), r.ok ? "ok" : "err");
      loadVpnStatus();
      loadOverview();
    } finally {
      btn.disabled = false;
      btn.textContent = "全部更新订阅";
    }
  });

  $("#btn-vpn-sub-rollback").addEventListener("click", async (e) => {
    if (!confirm("确定回滚到最近一次修改前的 Clash 配置并热重载吗？")) return;
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const r = await api("/api/vpn/subs/rollback", { method: "POST", body: {} });
      toast(r.msg || (r.ok ? "已回滚" : "回滚失败"), r.ok ? "ok" : "err");
      loadVpnStatus();
      loadOverview();
    } finally {
      btn.disabled = false;
    }
  });

  bindSubtabs("#vp-mode-tabs", "vp-pane-");
  let _vpPullUninstall = "";
  let _vpPullTimer = null;

  async function refreshVpnPullCmd() {
    try {
      const r = await api("/api/vpn/probe/pull/script", {
        method: "POST",
        body: {
          agent_id: $("#vp-pull-id").value.trim() || "de-vps",
          label: $("#vp-pull-label").value.trim() || "德国 VPS",
          port: Number($("#vp-pull-port").value) || 19529,
        },
      });
      if (r.ok) {
        $("#vp-pull-cmd").value = r.cmd || "";
        _vpPullUninstall = r.uninstall_cmd || "";
      }
    } catch (_) {}
  }

  $("#btn-vpn-deploy-probe").addEventListener("click", async () => {
    if (!state.vpnStatus) await loadVpnStatus();
    if (!$("#vp-gen-hub").value.trim()) $("#vp-gen-hub").value = `http://${location.hostname || "your-nas.example.com"}:29529`;
    updateVpnInstallCmd();
    await refreshVpnPullCmd();
    $("#vpn-deploy-modal").classList.remove("hidden");
  });
  ["#vp-gen-id", "#vp-gen-label", "#vp-gen-hub"].forEach((s) => $(s).addEventListener("input", updateVpnInstallCmd));
  ["#vp-pull-id", "#vp-pull-label", "#vp-pull-port"].forEach((s) =>
    $(s).addEventListener("input", () => {
      clearTimeout(_vpPullTimer);
      _vpPullTimer = setTimeout(refreshVpnPullCmd, 180);
    })
  );
  $("#btn-close-vpn-deploy").addEventListener("click", () => $("#vpn-deploy-modal").classList.add("hidden"));
  $("#btn-vp-copy-pull").addEventListener("click", async () => {
    const v = $("#vp-pull-cmd").value;
    if (!v) return;
    try { await navigator.clipboard.writeText(v); toast("已复制自包含安装命令（纯 IPv4 VPS 可直接粘贴）"); }
    catch (_) { $("#vp-pull-cmd").select(); document.execCommand("copy"); toast("已复制安装命令"); }
  });
  $("#btn-vp-copy-pull-un").addEventListener("click", async () => {
    const cmd = _vpPullUninstall || "systemctl disable --now nas-hub-probe-pull && rm -f /etc/systemd/system/nas-hub-probe-pull.service /opt/nas-hub-probe/pull_agent.py && systemctl daemon-reload";
    try { await navigator.clipboard.writeText(cmd); toast("已复制拉取探针卸载命令"); }
    catch (_) { toast(cmd); }
  });
  $("#btn-vp-pull-add").addEventListener("click", async (e) => {
    const host = $("#vp-pull-host").value.trim();
    if (!host) return toast("请先填写 VPS 的公网 IP 或域名", "warn");
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "测试连接中...";
    try {
      const r = await api("/api/vpn/probe/pull/add", {
        method: "POST",
        body: {
          agent_id: $("#vp-pull-id").value.trim() || "de-vps",
          label: $("#vp-pull-label").value.trim() || "德国 VPS",
          host,
          port: Number($("#vp-pull-port").value) || 19529,
          quota_gb: Number($("#vp-pull-quota").value) || 1000,
          use_proxy: $("#vp-pull-proxy").checked,
        },
      });
      toast(r.msg || (r.ok ? "已添加" : "添加失败"), r.connected ? "ok" : r.ok ? "warn" : "err");
      await loadVpnStatus();
      loadOverview();
      if (r.connected) $("#vpn-deploy-modal").classList.add("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "添加并测试连接";
    }
  });
  $("#btn-vp-copy-install").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($("#vp-install-cmd").value); toast("已复制一键安装命令"); }
    catch (_) { $("#vp-install-cmd").select(); document.execCommand("copy"); toast("已复制安装命令"); }
  });
  $("#btn-vp-copy-uninstall").addEventListener("click", async () => {
    const cmd = "sudo systemctl disable --now nas-hub-probe && sudo rm -rf /opt/nas-hub-probe /etc/systemd/system/nas-hub-probe.service && sudo systemctl daemon-reload";
    try { await navigator.clipboard.writeText(cmd); toast("已复制卸载命令"); }
    catch (_) { toast(cmd); }
  });

  $("#btn-close-vpn-bind").addEventListener("click", () => $("#vpn-bind-modal").classList.add("hidden"));
  $("#btn-cancel-vpn-bind").addEventListener("click", () => $("#vpn-bind-modal").classList.add("hidden"));
  $("#btn-save-vpn-bind").addEventListener("click", async () => {
    const r = await api("/api/vpn/probe/bind", { method: "POST", body: { node: state.vpnBindNode, agent_id: $("#vpn-bind-select").value } });
    toast(r.ok ? "节点探针绑定已更新" : "保存失败", r.ok ? "ok" : "err");
    $("#vpn-bind-modal").classList.add("hidden");
    loadVpnStatus();
  });

  $("#btn-close-vpn-pe").addEventListener("click", () => $("#vpn-probe-edit-modal").classList.add("hidden"));
  $("#btn-cancel-vpn-pe").addEventListener("click", () => $("#vpn-probe-edit-modal").classList.add("hidden"));
  $("#btn-save-vpn-pe").addEventListener("click", async () => {
    const r = await api("/api/vpn/probe/update", {
      method: "POST",
      body: {
        agent_id: state.vpnEditProbeId,
        label: $("#vpn-pe-label").value.trim(),
        quota_gb: Number($("#vpn-pe-quota").value) || 0,
        reset_day: Number($("#vpn-pe-reset").value) || 1,
      },
    });
    toast(r.ok ? "探针配置已保存" : "保存失败", r.ok ? "ok" : "err");
    $("#vpn-probe-edit-modal").classList.add("hidden");
    loadVpnStatus();
  });

  // ================= MODULE H: QBITTORRENT DOWNLOADER =================
  function fmtEta(sec) {
    sec = Number(sec);
    if (!Number.isFinite(sec) || sec < 0) return "∞";
    if (sec === 0) return "-";
    if (sec < 60) return `${sec}秒`;
    if (sec < 3600) return `${Math.floor(sec / 60)}分${sec % 60}秒`;
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    if (h < 48) return `${h}时${m}分`;
    return `${Math.floor(h / 24)}天${h % 24}时`;
  }

  function renderQbSpeedChart(history) {
    const pts = history || [];
    if (!pts.length) return `<div class="hint-text" style="font-size:11px;padding-top:14px">等待速率采样...</div>`;
    const W = 1000, H = 100, padX = 8, padT = 10, padB = 10;
    const innerW = W - padX * 2, innerH = H - padT - padB;
    const maxV = Math.max(256 * 1024, ...pts.map((p) => Math.max(p.dl || 0, p.up || 0))) * 1.15;
    const yOf = (v) => padT + innerH - (Math.min(v, maxV) / maxV) * innerH;
    const xOf = (i) => (pts.length === 1 ? W / 2 : padX + (i / (pts.length - 1)) * innerW);
    const mk = (k) => pts.map((p, i) => `${xOf(i).toFixed(1)},${yOf(p[k] || 0).toFixed(1)}`).join(" ");
    const topLbl = maxV >= 1024 * 1024 ? `${(maxV / 1048576).toFixed(1)}M` : `${Math.round(maxV / 1024)}K`;
    return `<div class="vpn-chart-shell">
      <div class="vpn-chart-yaxis" style="width:32px"><span class="vpn-chart-ylabel" style="top:12%">${topLbl}</span><span class="vpn-chart-ylabel" style="top:88%">0</span></div>
      <div class="vpn-chart-plot">
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
          <line x1="${padX}" y1="50" x2="${W - padX}" y2="50" stroke="var(--border)" stroke-dasharray="4 4" stroke-width="1" vector-effect="non-scaling-stroke"/>
          <polyline fill="none" stroke="var(--green)" stroke-width="1.7" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${mk("dl")}"/>
          <polyline fill="none" stroke="var(--teal)" stroke-width="1.7" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round" points="${mk("up")}"/>
        </svg>
      </div>
    </div>`;
  }

  async function loadQbStatus() {
    try {
      const res = await api("/api/qb/status");
      if (!res.ok || !res.online) {
        $("#qb-subtitle").textContent = res.msg || "qBittorrent 离线";
        $("#qb-torrents-tbody").innerHTML = `<tr><td colspan="8" class="empty-cell">${esc(res.msg || "无法连接 qBittorrent")}</td></tr>`;
        return;
      }
      state.qbStatus = res;
      renderQbView(res);
    } catch (_) {}
  }

  function updateQbBatchBar() {
    const n = state.qbSelectedHashes.size;
    $("#qb-batch-bar").classList.toggle("hidden", n === 0);
    $("#qb-sel-count").textContent = `已选 ${n} 个任务`;
  }

  function renderQbView(d) {
    const connMap = { connected: "连接正常", firewalled: "防火墙受限", disconnected: "未连接" };
    $("#qb-subtitle").textContent = `qBittorrent ${d.version || ""} (API ${d.webapi_version || ""}) · ${connMap[d.connection_status] || d.connection_status} · 默认路径 ${d.default_save_path || "-"}`;

    $("#qb-kpi-speed").textContent = `↓ ${fmtSpeed(d.dl_speed)} · ↑ ${fmtSpeed(d.up_speed)}`;
    const dlLimTxt = d.dl_limit > 0 ? fmtSpeed(d.dl_limit) : "不限";
    const upLimTxt = d.up_limit > 0 ? fmtSpeed(d.up_limit) : "不限";
    $("#qb-kpi-limits").textContent = `限速：↓ ${dlLimTxt} · ↑ ${upLimTxt}${d.alt_speed ? "（备用限速中）" : ""}`;

    $("#qb-kpi-data").textContent = `↓ ${fmtBytes(d.dl_data, 1)} · ↑ ${fmtBytes(d.up_data, 1)}`;
    $("#qb-kpi-conn").textContent = `${connMap[d.connection_status] || d.connection_status} · DHT ${d.dht_nodes || 0} 节点 · 累计 ↑${fmtBytes(d.alltime_ul, 1)}`;

    const c = d.counts || {};
    $("#qb-kpi-counts").textContent = `${c.all || 0} 任务`;
    $("#qb-kpi-disk").textContent = `下载 ${c.downloading || 0} · 做种 ${c.seeding || 0} · 剩余 ${fmtBytes(d.free_space_on_disk, 1)}`;
    $("#qb-speed-chart").innerHTML = renderQbSpeedChart(d.speed_history || []);

    const altBtn = $("#btn-qb-alt-speed");
    altBtn.textContent = d.alt_speed ? "备用限速：开" : "备用限速：关";
    altBtn.classList.toggle("qb-alt-on", Boolean(d.alt_speed));

    ["all", "active", "downloading", "seeding", "completed", "paused", "errored"].forEach((k) => {
      const el = $(`#qb-cnt-${k}`);
      if (el) el.textContent = String(c[k] || 0);
    });

    // Populate category dropdowns while preserving current selection
    const cats = d.categories || [];
    const catOpts = `<option value="">全部分类</option>` + cats.map((x) => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join("");
    const cf = $("#qb-cat-filter");
    if (cf && cf.dataset.sig !== cats.map((x) => x.name).join("|")) {
      cf.innerHTML = catOpts;
      cf.value = state.qbCatFilter;
      cf.dataset.sig = cats.map((x) => x.name).join("|");
    }
    const bc = $("#qb-batch-cat");
    if (bc && bc.dataset.sig !== cats.map((x) => x.name).join("|")) {
      bc.innerHTML = `<option value="">修改分类...</option><option value="__NONE__">（清除分类）</option>` + cats.map((x) => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join("");
      bc.dataset.sig = cats.map((x) => x.name).join("|");
    }

    renderQbTable();
  }

  function renderQbTable() {
    const d = state.qbStatus;
    if (!d) return;
    const f = state.qbStateFilter;
    const cat = state.qbCatFilter;
    const q = state.qbSearch.trim().toLowerCase();

    let list = (d.torrents || []).filter((t) => {
      if (f === "active" && !t.active) return false;
      if (f === "completed" && t.progress < 100) return false;
      if (!["all", "active", "completed"].includes(f) && t.state_group !== f) return false;
      if (cat && t.category !== cat) return false;
      if (q) {
        const hay = `${t.name} ${t.category} ${(t.tags || []).join(" ")} ${t.tracker_host} ${t.save_path}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const sortBy = state.qbSort;
    list.sort((a, b) => {
      if (sortBy === "added") return (b.added_on || 0) - (a.added_on || 0);
      if (sortBy === "progress") return (b.progress || 0) - (a.progress || 0);
      if (sortBy === "size") return (b.size || 0) - (a.size || 0);
      if (sortBy === "ratio") return (b.ratio || 0) - (a.ratio || 0);
      return (b.dlspeed + b.upspeed) - (a.dlspeed + a.upspeed) || (b.added_on - a.added_on);
    });

    const validHashes = new Set((d.torrents || []).map((t) => t.hash));
    for (const h of Array.from(state.qbSelectedHashes)) {
      if (!validHashes.has(h)) state.qbSelectedHashes.delete(h);
    }
    updateQbBatchBar();

    if (!list.length) {
      $("#qb-torrents-tbody").innerHTML = `<tr><td colspan="8" class="empty-cell">当前筛选条件下暂无种子任务</td></tr>`;
      return;
    }

    const badgeCls = { downloading: "badge-teal", seeding: "badge-green", completed: "badge-neutral", paused: "badge-neutral", errored: "badge-red" };
    $("#qb-torrents-tbody").innerHTML = list
      .map((t) => {
        const checked = state.qbSelectedHashes.has(t.hash) ? "checked" : "";
        const isPaused = t.state_group === "paused" || t.state === "pausedUP" || t.state === "stoppedUP";
        const tagsHtml = (t.tags || []).slice(0, 3).map((tg) => `<span class="badge badge-neutral">${esc(tg)}</span>`).join(" ");
        return `<tr>
          <td><input type="checkbox" class="qb-row-chk" data-hash="${esc(t.hash)}" ${checked} /></td>
          <td>
            <span class="qb-name-link" data-hash="${esc(t.hash)}" title="${esc(t.name)}">${esc(t.name)}</span>
            <div class="sub-path" style="display:flex;gap:5px;flex-wrap:wrap;margin-top:3px">
              ${t.category ? `<span class="badge badge-ink">${esc(t.category)}</span>` : ""}
              ${tagsHtml}
              ${t.tracker_host ? `<span>${esc(t.tracker_host)}</span>` : ""}
            </div>
          </td>
          <td class="mono">${fmtBytes(t.size, 1)}</td>
          <td>
            <div class="qb-prog-cell">
              <span>${Number(t.progress || 0).toFixed(1)}%</span>
              <div class="meter-track"><div class="meter-fill ${t.progress >= 100 ? "fill-teal" : "fill-ink"}" style="width:${Math.min(100, t.progress || 0)}%"></div></div>
            </div>
          </td>
          <td><span class="badge ${badgeCls[t.state_group] || "badge-neutral"}">${esc(t.state_label)}</span></td>
          <td class="mono">
            <div style="color:${t.dlspeed > 0 ? "var(--green)" : "var(--text-muted)"}">↓ ${fmtSpeed(t.dlspeed)}</div>
            <div style="color:${t.upspeed > 0 ? "var(--teal)" : "var(--text-muted)"};font-size:11px">↑ ${fmtSpeed(t.upspeed)}</div>
          </td>
          <td class="mono">
            <div>${Number(t.ratio || 0).toFixed(2)}</div>
            <div class="sub-path">${t.progress < 100 ? fmtEta(t.eta) : `↑${fmtBytes(t.uploaded, 1)}`}</div>
          </td>
          <td>
            <div class="filter-bar" style="gap:4px">
              <button class="btn btn-secondary btn-sm btn-qb-act" data-act="${isPaused ? "resume" : "pause"}" data-hash="${esc(t.hash)}">${isPaused ? "开始" : "暂停"}</button>
              <button class="btn btn-danger btn-sm btn-qb-del-one" data-hash="${esc(t.hash)}" data-name="${esc(t.name)}">删</button>
            </div>
          </td>
        </tr>`;
      })
      .join("");

    $$(".qb-row-chk").forEach((chk) =>
      chk.addEventListener("change", () => {
        if (chk.checked) state.qbSelectedHashes.add(chk.dataset.hash);
        else state.qbSelectedHashes.delete(chk.dataset.hash);
        updateQbBatchBar();
      })
    );
    $$(".qb-name-link").forEach((el) => el.addEventListener("click", () => openQbDetail(el.dataset.hash)));
    $$(".btn-qb-act").forEach((b) =>
      b.addEventListener("click", async () => {
        const r = await api("/api/qb/action", { method: "POST", body: { action: b.dataset.act, hashes: [b.dataset.hash] } });
        toast(r.msg || (r.ok ? "操作成功" : "操作失败"), r.ok ? "ok" : "err");
        loadQbStatus();
        loadOverview();
      })
    );
    $$(".btn-qb-del-one").forEach((b) =>
      b.addEventListener("click", async () => {
        const delFiles = confirm(`确定删除「${b.dataset.name.slice(0, 48)}」？\n\n点「确定」删除任务并清理本地文件；点「取消」不执行删除（如需仅删任务保留文件，请勾选后用上方批量「删除任务」）。`);
        if (!delFiles) return;
        const r = await api("/api/qb/action", { method: "POST", body: { action: "delete", hashes: [b.dataset.hash], delete_files: true } });
        toast(r.msg || (r.ok ? "已删除" : "删除失败"), r.ok ? "ok" : "err");
        loadQbStatus();
        loadOverview();
      })
    );
  }

  async function openQbDetail(hash) {
    const t = (state.qbStatus?.torrents || []).find((x) => x.hash === hash);
    if (!t) return;
    $("#qb-detail-title").textContent = t.name;
    $("#qb-detail-body").innerHTML = `<div class="empty-cell">正在读取文件列表...</div>`;
    $("#qb-detail-modal").classList.remove("hidden");
    const r = await api(`/api/qb/files?hash=${encodeURIComponent(hash)}`);
    const files = r.files || [];
    $("#qb-detail-body").innerHTML = `
      <div class="config-grid" style="margin-bottom:14px">
        <div class="cfg-box"><div class="cfg-k">保存路径</div><div class="cfg-v mono" style="font-size:12px">${esc(t.save_path)}</div></div>
        <div class="cfg-box"><div class="cfg-k">分类 / 状态</div><div class="cfg-v">${esc(t.category || "无分类")} · ${esc(t.state_label)}</div></div>
        <div class="cfg-box"><div class="cfg-k">已下载 / 已上传</div><div class="cfg-v mono">↓ ${fmtBytes(t.downloaded, 1)} · ↑ ${fmtBytes(t.uploaded, 1)} (比率 ${t.ratio})</div></div>
        <div class="cfg-box"><div class="cfg-k">做种 / 连接 / Tracker</div><div class="cfg-v mono">S:${t.num_seeds}(${t.num_complete}) L:${t.num_leechs}(${t.num_incomplete}) · ${esc(t.tracker_host || "-")}</div></div>
      </div>
      <div class="btn-row" style="margin-bottom:12px">
        <button class="btn btn-secondary btn-sm" id="btn-qbd-recheck">强制校验</button>
        <button class="btn btn-secondary btn-sm" id="btn-qbd-reannounce">重新汇报 Tracker</button>
      </div>
      <div class="table-wrap">
        <table class="data-table compact-table">
          <thead><tr><th>文件路径（共 ${files.length} 个）</th><th style="width:90px">大小</th><th style="width:110px">进度</th></tr></thead>
          <tbody>
            ${
              files.length
                ? files
                    .slice(0, 150)
                    .map(
                      (f) => `<tr>
                        <td class="mono" style="font-size:12px;word-break:break-all">${esc(f.name)}</td>
                        <td class="mono">${fmtBytes(f.size, 1)}</td>
                        <td><div class="qb-prog-cell"><span>${f.progress}%</span><div class="meter-track"><div class="meter-fill fill-teal" style="width:${f.progress}%"></div></div></div></td>
                      </tr>`
                    )
                    .join("")
                : `<tr><td colspan="3" class="empty-cell">暂无文件信息（可能正在拉取元数据）</td></tr>`
            }
          </tbody>
        </table>
      </div>`;
    $("#btn-qbd-recheck")?.addEventListener("click", async () => {
      const res = await api("/api/qb/action", { method: "POST", body: { action: "recheck", hashes: [hash] } });
      toast(res.msg || "已触发校验");
    });
    $("#btn-qbd-reannounce")?.addEventListener("click", async () => {
      const res = await api("/api/qb/action", { method: "POST", body: { action: "reannounce", hashes: [hash] } });
      toast(res.msg || "已汇报 Tracker");
    });
  }

  $$("#qb-state-pills .pill-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.qbStateFilter = btn.dataset.qbf;
      $$("#qb-state-pills .pill-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderQbTable();
    })
  );
  $("#qb-cat-filter").addEventListener("change", (e) => { state.qbCatFilter = e.target.value; renderQbTable(); });
  $("#qb-sort-select").addEventListener("change", (e) => { state.qbSort = e.target.value; renderQbTable(); });
  $("#qb-search-input").addEventListener("input", (e) => { state.qbSearch = e.target.value; renderQbTable(); });
  $("#qb-select-all").addEventListener("change", (e) => {
    $$(".qb-row-chk").forEach((c) => {
      c.checked = e.target.checked;
      if (e.target.checked) state.qbSelectedHashes.add(c.dataset.hash);
      else state.qbSelectedHashes.delete(c.dataset.hash);
    });
    updateQbBatchBar();
  });

  async function runQbBatch(action, deleteFiles = false) {
    const hashes = Array.from(state.qbSelectedHashes);
    if (!hashes.length) return;
    if (action === "delete" && !confirm(`确定删除选中的 ${hashes.length} 个任务${deleteFiles ? "并彻底删除本地文件" : "（保留本地文件）"}吗？`)) return;
    const r = await api("/api/qb/action", { method: "POST", body: { action, hashes, delete_files: deleteFiles } });
    toast(r.msg || (r.ok ? "操作成功" : "操作失败"), r.ok ? "ok" : "err");
    if (action === "delete" && r.ok) state.qbSelectedHashes.clear();
    loadQbStatus();
    loadOverview();
  }
  $("#btn-qb-batch-resume").addEventListener("click", () => runQbBatch("resume"));
  $("#btn-qb-batch-pause").addEventListener("click", () => runQbBatch("pause"));
  $("#btn-qb-batch-reannounce").addEventListener("click", () => runQbBatch("reannounce"));
  $("#btn-qb-batch-del").addEventListener("click", () => runQbBatch("delete", false));
  $("#btn-qb-batch-delfiles").addEventListener("click", () => runQbBatch("delete", true));
  $("#qb-batch-cat").addEventListener("change", async (e) => {
    const val = e.target.value;
    if (!val) return;
    const cat = val === "__NONE__" ? "" : val;
    const hashes = Array.from(state.qbSelectedHashes);
    e.target.value = "";
    if (!hashes.length) return;
    const r = await api("/api/qb/category", { method: "POST", body: { hashes, category: cat } });
    toast(r.msg || (r.ok ? "分类已更新" : "修改失败"), r.ok ? "ok" : "err");
    loadQbStatus();
  });

  $("#btn-qb-refresh").addEventListener("click", loadQbStatus);
  $("#btn-qb-alt-speed").addEventListener("click", async () => {
    const r = await api("/api/qb/speed-limit", { method: "POST", body: { toggle_alt: true } });
    toast(r.msg || (r.ok ? "已切换" : "失败"), r.ok ? "ok" : "err");
    loadQbStatus();
  });
  $("#btn-qb-limits").addEventListener("click", () => {
    const d = state.qbStatus || {};
    $("#qb-lim-dl").value = String(Math.round((d.dl_limit || 0) / 1024));
    $("#qb-lim-up").value = String(Math.round((d.up_limit || 0) / 1024));
    $("#qb-limits-modal").classList.remove("hidden");
  });
  $("#btn-close-qb-limits").addEventListener("click", () => $("#qb-limits-modal").classList.add("hidden"));
  $("#btn-cancel-qb-limits").addEventListener("click", () => $("#qb-limits-modal").classList.add("hidden"));
  $("#btn-save-qb-limits").addEventListener("click", async () => {
    const r = await api("/api/qb/speed-limit", {
      method: "POST",
      body: {
        dl_limit_kb: Math.max(0, Number($("#qb-lim-dl").value) || 0),
        up_limit_kb: Math.max(0, Number($("#qb-lim-up").value) || 0),
      },
    });
    toast(r.msg || (r.ok ? "已保存" : "失败"), r.ok ? "ok" : "err");
    $("#qb-limits-modal").classList.add("hidden");
    loadQbStatus();
  });

  $("#btn-qb-add").addEventListener("click", () => {
    const cats = state.qbStatus?.categories || [];
    $("#qb-add-cat").innerHTML =
      `<option value="">（无分类 · 默认 ${esc(state.qbStatus?.default_save_path || "/零散/")}）</option>` +
      cats.map((c) => `<option value="${esc(c.name)}">${esc(c.name)}${c.savePath ? ` → ${esc(c.savePath)}` : ""}</option>`).join("");
    $("#qb-add-urls").value = "";
    $("#qb-add-files").value = "";
    $("#qb-add-path").value = "";
    $("#qb-add-tags").value = "";
    $("#qb-add-paused").checked = false;
    $("#qb-add-modal").classList.remove("hidden");
    setTimeout(() => $("#qb-add-urls").focus(), 50);
  });
  $("#btn-close-qb-add").addEventListener("click", () => $("#qb-add-modal").classList.add("hidden"));
  $("#btn-cancel-qb-add").addEventListener("click", () => $("#qb-add-modal").classList.add("hidden"));
  $("#btn-submit-qb-add").addEventListener("click", async (e) => {
    const urls = $("#qb-add-urls").value.trim();
    const fileInput = $("#qb-add-files");
    const files = [];
    for (const f of Array.from(fileInput.files || [])) {
      const buf = await f.arrayBuffer();
      let bin = "";
      const bytes = new Uint8Array(buf);
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      files.push({ name: f.name, content_b64: btoa(bin) });
    }
    if (!urls && !files.length) return toast("请输入磁力/种子链接或选择 .torrent 文件", "warn");
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "提交中...";
    try {
      const r = await api("/api/qb/add", {
        method: "POST",
        body: {
          urls,
          files,
          category: $("#qb-add-cat").value,
          save_path: $("#qb-add-path").value.trim(),
          tags: $("#qb-add-tags").value.trim(),
          paused: $("#qb-add-paused").checked,
        },
      });
      toast(r.msg || (r.ok ? "添加成功" : "添加失败"), r.ok ? "ok" : "err");
      if (r.ok) {
        $("#qb-add-modal").classList.add("hidden");
        setTimeout(() => { loadQbStatus(); loadOverview(); }, 600);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "提交下载";
    }
  });
  $("#btn-close-qb-detail").addEventListener("click", () => $("#qb-detail-modal").classList.add("hidden"));

  // ================= MODULE I: MOVIEPILOT RECOMMEND & SEARCH =================
  try {
    const savedSites = JSON.parse(localStorage.getItem("nas_hub_mp_sites") || "[]");
    if (Array.isArray(savedSites)) savedSites.forEach((id) => state.mpSelectedSiteIds.add(Number(id)));
  } catch (_) {}

  function saveMpSelectedSites() {
    try {
      localStorage.setItem("nas_hub_mp_sites", JSON.stringify(Array.from(state.mpSelectedSiteIds)));
    } catch (_) {}
  }

  function getMpSitesParam() {
    if (!state.mpSelectedSiteIds.size || (state.mpSites.length && state.mpSelectedSiteIds.size >= state.mpSites.length)) {
      return "";
    }
    return Array.from(state.mpSelectedSiteIds).join(",");
  }

  async function loadMpSites() {
    try {
      const res = await api("/api/mp/sites");
      if (res.ok) {
        state.mpSites = res.sites || [];
        // Prune stale IDs
        const valid = new Set(state.mpSites.map((s) => s.id));
        for (const id of Array.from(state.mpSelectedSiteIds)) {
          if (!valid.has(id)) state.mpSelectedSiteIds.delete(id);
        }
        renderAllMpSiteBars();
      }
    } catch (_) {}
  }

  function renderMpSiteBar(el) {
    if (!el) return;
    const sites = state.mpSites || [];
    if (!sites.length) {
      el.innerHTML = `<span class="mp-site-label">正在加载 MoviePilot 站点...</span>`;
      return;
    }
    const allSelected = state.mpSelectedSiteIds.size === 0 || state.mpSelectedSiteIds.size >= sites.length;
    el.innerHTML =
      `<span class="mp-site-label">检索站点 (${allSelected ? `全部 ${sites.length}` : `已选 ${state.mpSelectedSiteIds.size}/${sites.length}`}):</span>` +
      `<button type="button" class="mp-site-preset" data-preset="all">全部</button>` +
      `<button type="button" class="mp-site-preset" data-preset="pri0" title="仅选 MoviePilot 优先级 0 的主力站点，速度最快">高优主力站</button>` +
      sites
        .map((s) => {
          const active = allSelected || state.mpSelectedSiteIds.has(s.id);
          return `<button type="button" class="mp-site-chip ${active ? "active" : ""}" data-site-id="${s.id}" title="${esc(s.domain)} (优先级 ${s.pri})">${esc(s.name)}</button>`;
        })
        .join("");

    el.querySelectorAll(".mp-site-preset").forEach((btn) =>
      btn.addEventListener("click", () => {
        if (btn.dataset.preset === "all") {
          state.mpSelectedSiteIds.clear();
        } else if (btn.dataset.preset === "pri0") {
          state.mpSelectedSiteIds.clear();
          const pri0 = sites.filter((s) => s.pri === 0);
          (pri0.length ? pri0 : sites.slice(0, 4)).forEach((s) => state.mpSelectedSiteIds.add(s.id));
        }
        saveMpSelectedSites();
        renderAllMpSiteBars();
      })
    );

    el.querySelectorAll(".mp-site-chip").forEach((chip) =>
      chip.addEventListener("click", () => {
        const sid = Number(chip.dataset.siteId);
        if (state.mpSelectedSiteIds.size === 0) {
          // Clicking a site while in "All" mode -> focus on just that site (fast single-site pick!)
          state.mpSelectedSiteIds.add(sid);
        } else if (state.mpSelectedSiteIds.has(sid)) {
          state.mpSelectedSiteIds.delete(sid);
        } else {
          state.mpSelectedSiteIds.add(sid);
          if (state.mpSelectedSiteIds.size >= sites.length) state.mpSelectedSiteIds.clear();
        }
        saveMpSelectedSites();
        renderAllMpSiteBars();
      })
    );
  }

  function renderAllMpSiteBars() {
    renderMpSiteBar($("#mp-search-site-bar"));
    renderMpSiteBar($("#mp-det-site-bar"));
  }

  function syncMpSearchControls() {
    const mode = $("#mp-search-mode").value;
    $("#mp-search-source").classList.toggle("hidden", mode !== "media");
    $("#mp-search-site-bar").classList.toggle("hidden", mode !== "torrents");
    if (mode === "torrents" && !state.mpSites.length) loadMpSites();
  }
  $("#mp-search-mode").addEventListener("change", syncMpSearchControls);

  bindSubtabs("#mp-subtabs", "mp-pane-", (tab) => {
    if (tab === "subscribes") loadMpSubscribes();
    if (tab === "search") {
      syncMpSearchControls();
      setTimeout(() => $("#mp-search-input")?.focus(), 40);
    }
  });

  function mpImgSrc(url) {
    if (!url) return "";
    return `/api/mp/image?url=${encodeURIComponent(url)}`;
  }

  function isMpSubscribed(item) {
    return (state.mpSubs || []).some(
      (s) =>
        (item.tmdb_id && s.tmdbid && String(s.tmdbid) === String(item.tmdb_id)) ||
        (item.douban_id && s.doubanid && String(s.doubanid) === String(item.douban_id)) ||
        (item.title && s.name && s.name.trim() === item.title.trim() && (!item.year || !s.year || String(s.year) === String(item.year)))
    );
  }

  function formatMpLibBadge(it) {
    if (!it || !it.in_library) return "";
    const li = it.lib_info || {};
    if (it.type === "电视剧" && li.episodes > 0) {
      return `✓ 已入库 · ${li.episodes}集`;
    }
    if (li.quality) return `✓ 已入库 · ${li.quality}`;
    return "✓ 已入库";
  }

  function renderMpPosterGrid(containerSel, items, sourceTag) {
    const box = $(containerSel);
    const hideLib = sourceTag === "search" ? Boolean($("#mp-search-hide-lib")?.checked) : Boolean($("#mp-rec-hide-lib")?.checked);
    const indexed = (items || []).map((it, origIdx) => ({ it, origIdx }));
    const visible = hideLib ? indexed.filter(({ it }) => !it.in_library) : indexed;
    if (!items || !items.length) {
      box.innerHTML = `<div class="empty-cell" style="grid-column:1/-1">暂无匹配影视条目</div>`;
      return;
    }
    if (!visible.length) {
      box.innerHTML = `<div class="empty-cell" style="grid-column:1/-1">本页全部 ${items.length} 部均已在库（取消勾选「隐藏已入库」即可查看）</div>`;
      return;
    }
    box.innerHTML = visible
      .map(({ it, origIdx }) => {
        const subbed = isMpSubscribed(it);
        const libBadge = formatMpLibBadge(it);
        return `<article class="mp-card ${it.in_library ? "in-lib" : ""}" data-mp-src="${sourceTag}" data-mp-idx="${origIdx}">
          <div class="mp-poster-wrap">
            ${
              it.poster
                ? `<img src="${esc(mpImgSrc(it.poster))}" alt="${esc(it.title)}" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'" /><div class="mp-poster-fallback" style="display:none">${esc(it.title)}</div>`
                : `<div class="mp-poster-fallback">${esc(it.title)}</div>`
            }
            <span class="mp-badge-tl">${esc(it.type || "影视")}</span>
            ${it.vote > 0 ? `<span class="mp-badge-tr">★ ${Number(it.vote).toFixed(1)}</span>` : ""}
            ${libBadge ? `<span class="mp-badge-lib" title="${esc(it.lib_info?.path_hint || "飞牛影视已入库")}">${esc(libBadge)}</span>` : ""}
            ${subbed ? `<span class="mp-badge-sub">已订阅</span>` : ""}
          </div>
          <div class="mp-card-body">
            <div class="mp-card-title" title="${esc(it.title)}">${esc(it.title)}</div>
            <div class="mp-card-meta"><span>${esc(it.year || "-")}</span><span>${esc(it.source || "")}</span></div>
            ${it.overview ? `<div class="mp-card-desc">${esc(it.overview)}</div>` : ""}
          </div>
        </article>`;
      })
      .join("");

    box.querySelectorAll(".mp-card").forEach((el) =>
      el.addEventListener("click", () => {
        const src = el.dataset.mpSrc;
        const idx = Number(el.dataset.mpIdx);
        const list = src === "search" ? state.mpSearchItems : state.mpRecItems;
        if (list[idx]) openMpDetail(list[idx]);
      })
    );
  }

  async function initMpView() {
    if (!state.mpLoaded) {
      state.mpLoaded = true;
      loadMpSites();
      await loadMpSubscribes();
      loadMpRecommend();
    } else {
      loadMpSubscribes();
      if (!state.mpSites.length) loadMpSites();
    }
  }

  async function loadMpRecommend(refresh = false) {
    const grid = $("#mp-rec-grid");
    grid.innerHTML = `<div class="empty-cell" style="grid-column:1/-1">正在加载榜单...</div>`;
    $("#mp-rec-page-info").textContent = `第 ${state.mpRecPage} 页`;
    try {
      const res = await api(`/api/mp/recommend?feed=${encodeURIComponent(state.mpFeed)}&page=${state.mpRecPage}&refresh=${refresh ? 1 : 0}`);
      if (!res.ok) {
        grid.innerHTML = `<div class="empty-cell" style="grid-column:1/-1;color:var(--red)">${esc(res.msg || "加载榜单失败（若为 TMDB 榜单请检查 MP 代理网络）")}</div>`;
        return;
      }
      state.mpRecItems = res.items || [];
      const inLibCnt = state.mpRecItems.filter((x) => x.in_library).length;
      const statEl = $("#mp-rec-lib-stat");
      if (statEl) {
        statEl.textContent = `本页已入库 ${inLibCnt} / ${state.mpRecItems.length}`;
        statEl.classList.toggle("hidden", state.mpRecItems.length === 0);
      }
      renderMpPosterGrid("#mp-rec-grid", state.mpRecItems, "rec");
    } catch (e) {
      grid.innerHTML = `<div class="empty-cell" style="grid-column:1/-1;color:var(--red)">${esc(e.message)}</div>`;
    }
  }

  $("#mp-rec-hide-lib")?.addEventListener("change", () => renderMpPosterGrid("#mp-rec-grid", state.mpRecItems, "rec"));
  $("#mp-search-hide-lib")?.addEventListener("change", () => renderMpPosterGrid("#mp-search-grid", state.mpSearchItems, "search"));

  $$("#mp-feed-pills .pill-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.mpFeed = btn.dataset.feed;
      state.mpRecPage = 1;
      $$("#mp-feed-pills .pill-btn").forEach((b) => b.classList.toggle("active", b === btn));
      loadMpRecommend(false);
    })
  );
  $("#btn-mp-rec-prev").addEventListener("click", () => {
    if (state.mpRecPage > 1) { state.mpRecPage--; loadMpRecommend(false); }
  });
  $("#btn-mp-rec-next").addEventListener("click", () => { state.mpRecPage++; loadMpRecommend(false); });
  $("#btn-mp-rec-refresh").addEventListener("click", () => loadMpRecommend(true));

  function updateSiteFilterDropdown(selectEl, rawList) {
    if (!selectEl) return;
    const prev = selectEl.value;
    const counts = new Map();
    for (const t of rawList || []) {
      const sn = t.site_name || "未知";
      counts.set(sn, (counts.get(sn) || 0) + 1);
    }
    const opts = [`<option value="">全部站点 (${(rawList || []).length})</option>`];
    Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .forEach(([sn, cnt]) => opts.push(`<option value="${esc(sn)}">${esc(sn)} (${cnt})</option>`));
    selectEl.innerHTML = opts.join("");
    if (prev && counts.has(prev)) selectEl.value = prev;
  }

  function updateMpScopePills(containerEl, rawList, currentScope, onChange) {
    if (!containerEl) return;
    const seasonCnt = (rawList || []).filter((x) => x.is_season_pack).length;
    const epCnt = (rawList || []).filter((x) => x.is_episode_item).length;
    if (seasonCnt === 0 && epCnt === 0) {
      containerEl.classList.add("hidden");
      containerEl.innerHTML = "";
      return;
    }
    containerEl.classList.remove("hidden");
    const opts = [
      ["all", `全部 (${rawList.length})`],
      ...(seasonCnt > 0 ? [["season", `仅整季/全集 (${seasonCnt})`]] : []),
      ...(epCnt > 0 ? [["episode", `仅分集 (${epCnt})`]] : []),
    ];
    containerEl.innerHTML = opts
      .map(([k, lbl]) => `<button type="button" class="pill-btn ${currentScope === k ? "active" : ""}" data-scope="${k}">${esc(lbl)}</button>`)
      .join("");
    containerEl.querySelectorAll(".pill-btn").forEach((b) =>
      b.addEventListener("click", () => onChange(b.dataset.scope))
    );
  }

  function applyMpTorrentFilters(rawList, cfg) {
    let list = (rawList || []).map((item, origIdx) => ({ item, origIdx }));
    if (cfg.scope === "season") list = list.filter(({ item }) => item.is_season_pack);
    else if (cfg.scope === "episode") list = list.filter(({ item }) => item.is_episode_item);
    if (cfg.site) list = list.filter(({ item }) => (item.site_name || "") === cfg.site);
    if (cfg.free) list = list.filter(({ item }) => item.is_free);
    if (cfg.zh) list = list.filter(({ item }) => item.has_zh_sub);
    if (cfg.pix) {
      list = list.filter(({ item }) => {
        const hay = `${item.pix || ""} ${item.res_type || ""} ${item.edition || ""} ${item.title || ""} ${(item.tags || []).join(" ")}`.toLowerCase();
        if (cfg.pix === "4k") return /2160p|\b4k\b|uhd/.test(hay);
        if (cfg.pix === "1080p") return /1080[pi]/.test(hay);
        if (cfg.pix === "remux") return /remux|bdmv|原盘/.test(hay);
        return true;
      });
    }
    if (cfg.kw) {
      const q = cfg.kw.toLowerCase();
      list = list.filter(({ item }) =>
        `${item.site_name} ${item.title} ${item.short_desc || ""} ${item.description} ${item.team || ""} ${item.ep_label || ""} ${(item.tags || []).join(" ")}`.toLowerCase().includes(q)
      );
    }
    const sortBy = cfg.sort || "smart";
    list.sort((a, b) => {
      if (sortBy === "smart") {
        const spDiff = (b.item.is_season_pack ? 1 : 0) - (a.item.is_season_pack ? 1 : 0);
        if (spDiff !== 0) return spDiff;
        return (b.item.seeders || 0) - (a.item.seeders || 0) || (b.item.size || 0) - (a.item.size || 0);
      }
      if (sortBy === "size") return (b.item.size || 0) - (a.item.size || 0) || (b.item.seeders || 0) - (a.item.seeders || 0);
      if (sortBy === "pubdate") return String(b.item.pubdate || "").localeCompare(String(a.item.pubdate || "")) || (b.item.seeders || 0) - (a.item.seeders || 0);
      return (b.item.seeders || 0) - (a.item.seeders || 0) || (b.item.size || 0) - (a.item.size || 0);
    });
    return list;
  }

  function renderMpTorrentCards(containerSel, rawList, sourceTag, filterCfg = {}, countBadgeEl = null, limit = 30, onShowMore = null) {
    const box = $(containerSel);
    if (!box) return;
    if (!rawList || !rawList.length) {
      if (countBadgeEl) countBadgeEl.textContent = "0";
      box.innerHTML = `<div class="empty-cell">未搜索到站点资源</div>`;
      return;
    }
    const filtered = applyMpTorrentFilters(rawList, filterCfg);
    if (countBadgeEl) {
      countBadgeEl.textContent = filtered.length === rawList.length ? String(rawList.length) : `${filtered.length} / ${rawList.length}`;
    }
    if (!filtered.length) {
      box.innerHTML = `<div class="empty-cell">当前筛选条件下无匹配种子（共 ${rawList.length} 条，放宽上方筛选即可显示）</div>`;
      return;
    }

    const visible = filtered.slice(0, limit);
    const remain = filtered.length - visible.length;

    box.innerHTML =
      visible
        .map(({ item: t, origIdx }) => {
          const badges = [];
          badges.push(`<span class="mp-tag mp-tag-site">${esc(t.site_name || "-")}</span>`);
          if (t.ep_label) {
            badges.push(`<span class="mp-tag ${t.is_season_pack ? "mp-tag-season" : "mp-tag-ep"}">${esc(t.ep_label)}</span>`);
          }
          if (t.pix) {
            const is4k = /2160|4k/i.test(t.pix);
            badges.push(`<span class="mp-tag ${is4k ? "mp-tag-4k" : "mp-tag-hd"}">${is4k ? "4K · " + esc(t.pix) : esc(t.pix)}</span>`);
          }
          if (t.effect) badges.push(`<span class="mp-tag mp-tag-hdr">${esc(t.effect)}</span>`);
          if (t.res_type) badges.push(`<span class="mp-tag mp-tag-spec">${esc(t.res_type)}</span>`);
          if (t.vcodec) badges.push(`<span class="mp-tag mp-tag-spec">${esc(t.vcodec)}</span>`);
          if (t.acodec) badges.push(`<span class="mp-tag mp-tag-spec">${esc(t.acodec)}</span>`);
          (t.labels || []).slice(0, 2).forEach((lb) => {
            if (/中字|国语|中配|粤语/.test(lb)) badges.push(`<span class="mp-tag mp-tag-zh">${esc(lb)}</span>`);
          });
          if (t.team) badges.push(`<span class="mp-tag mp-tag-team">${esc(t.team)}</span>`);
          if (t.volume_factor) {
            badges.push(`<span class="mp-tag ${t.is_free ? "mp-tag-free" : "mp-tag-promo"}">${esc(t.volume_factor)}</span>`);
          }

          const primaryText = t.short_desc || t.title;
          const shortDate = t.pubdate ? String(t.pubdate).slice(5, 10) : "";

          return `<article class="mp-res-card ${t.is_season_pack ? "is-season" : ""}">
            <div class="mp-res-main">
              <div class="mp-res-badges">${badges.join("")}</div>
              <div class="mp-res-summary">${esc(primaryText)}</div>
              <div class="mp-res-raw" title="点击展开完整原始种名：${esc(t.title)}">${esc(t.title)}</div>
            </div>
            <div class="mp-res-side">
              <div class="mp-res-stats">
                <div class="mp-res-size">${fmtBytes(t.size, 1)}</div>
                <div class="mp-res-peers"><span class="text-green">↑${t.seeders || 0}</span> / ${t.peers || 0}${shortDate ? ` · ${esc(shortDate)}` : ""}</div>
              </div>
              <button class="btn btn-primary btn-sm mp-dl-btn btn-mp-dl" data-src="${sourceTag}" data-idx="${origIdx}">MP 下载</button>
            </div>
          </article>`;
        })
        .join("") +
      (remain > 0
        ? `<div class="mp-res-more"><button type="button" class="btn btn-secondary btn-sm btn-mp-more">展开更多（当前显示 ${visible.length} / ${filtered.length} 条）</button></div>`
        : "");

    box.querySelectorAll(".mp-res-raw").forEach((el) =>
      el.addEventListener("click", () => el.classList.toggle("expanded"))
    );
    box.querySelector(".btn-mp-more")?.addEventListener("click", () => onShowMore?.());

    box.querySelectorAll(".btn-mp-dl").forEach((b) =>
      b.addEventListener("click", async () => {
        const src = b.dataset.src;
        const idx = Number(b.dataset.idx);
        const item = (src === "detail" ? state.mpDetailTorrents : state.mpSearchTorrents)[idx];
        if (!item) return;
        b.disabled = true;
        b.textContent = "推送中...";
        try {
          const r = await api("/api/mp/download", {
            method: "POST",
            body: { media_info: item.media_info || state.mpDetailItem?.raw || {}, torrent_info: item.torrent_info || {} },
          });
          toast(r.msg || (r.ok ? "已推送下载" : "推送失败"), r.ok ? "ok" : "err");
          b.textContent = r.ok ? "已推送" : "重试";
          if (!r.ok) b.disabled = false;
        } catch (e) {
          toast(e.message, "err");
          b.disabled = false;
          b.textContent = "MP 下载";
        }
      })
    );
  }

  function startMpTorrentStream(params, handlers) {
    const es = new EventSource(`/api/mp/torrents/stream?${params.toString()}`);
    let acc = [];
    let closed = false;
    const stop = () => {
      if (!closed) {
        closed = true;
        es.close();
      }
    };
    es.onmessage = (evt) => {
      if (closed) return;
      let ev;
      try { ev = JSON.parse(evt.data); } catch (_) { return; }
      if (ev.type === "replace") {
        acc = (ev.items || []).slice();
        handlers.onProgress?.(ev);
        handlers.onItems?.(acc, ev);
      } else if (ev.type === "append") {
        if (ev.items?.length) acc = acc.concat(ev.items);
        handlers.onProgress?.(ev);
        if (ev.items?.length) handlers.onItems?.(acc, ev);
      } else if (ev.type === "progress") {
        handlers.onProgress?.(ev);
      } else if (ev.type === "fallback") {
        acc = [];
        handlers.onFallback?.(ev);
      } else if (ev.type === "done") {
        stop();
        handlers.onDone?.(acc, ev);
      } else if (ev.type === "error") {
        stop();
        handlers.onError?.(ev.msg || "检索失败");
      }
    };
    es.onerror = () => {
      if (!closed) {
        stop();
        handlers.onError?.("站点搜索连接意外中断");
      }
    };
    return { stop };
  }

  function getSearchTabFilterCfg() {
    return {
      scope: state.mpSearchScope || "all",
      site: $("#mp-sf-site")?.value || "",
      pix: $("#mp-sf-pix")?.value || "",
      sort: $("#mp-sf-sort")?.value || "smart",
      free: Boolean($("#mp-sf-free")?.checked),
      zh: Boolean($("#mp-sf-zh")?.checked),
      kw: ($("#mp-sf-kw")?.value || "").trim(),
    };
  }

  function rerenderMpSearchTorrents() {
    updateMpScopePills($("#mp-sf-scope-pills"), state.mpSearchTorrents, state.mpSearchScope, (sc) => {
      state.mpSearchScope = sc;
      state.mpSearchLimit = 30;
      rerenderMpSearchTorrents();
    });
    renderMpTorrentCards(
      "#mp-search-torrents-list",
      state.mpSearchTorrents,
      "search",
      getSearchTabFilterCfg(),
      $("#mp-search-torrents-cnt"),
      state.mpSearchLimit,
      () => {
        state.mpSearchLimit += 50;
        rerenderMpSearchTorrents();
      }
    );
  }

  ["#mp-sf-site", "#mp-sf-pix", "#mp-sf-sort", "#mp-sf-free", "#mp-sf-zh"].forEach((s) =>
    $(s)?.addEventListener("change", () => {
      state.mpSearchLimit = 30;
      rerenderMpSearchTorrents();
    })
  );
  $("#mp-sf-kw")?.addEventListener("input", () => {
    state.mpSearchLimit = 30;
    rerenderMpSearchTorrents();
  });

  function stopMpSearchStream(userCancelled = false) {
    if (state.mpSearchStream) {
      state.mpSearchStream.stop();
      state.mpSearchStream = null;
    }
    $("#btn-mp-search").disabled = false;
    $("#btn-mp-search").textContent = "搜索";
    $("#btn-mp-search-stop").classList.add("hidden");
    if (userCancelled) {
      $("#mp-search-prog-text").textContent = `已手动停止搜索（当前保留 ${state.mpSearchTorrents.length} 条结果）`;
    }
  }

  $("#btn-mp-search-stop").addEventListener("click", () => stopMpSearchStream(true));

  $("#btn-mp-search-last").addEventListener("click", async (e) => {
    stopMpSearchStream(false);
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await api("/api/mp/torrents/last");
      if (!res.ok) return toast(res.msg || "读取缓存失败", "warn");
      $("#mp-search-grid").innerHTML = "";
      $("#mp-search-progress").classList.add("hidden");
      $("#mp-search-torrents-card").classList.remove("hidden");
      state.mpSearchTorrents = res.items || [];
      state.mpSearchScope = "all";
      state.mpSearchLimit = 30;
      $("#mp-search-torrents-title").textContent = "MoviePilot 上次搜索缓存";
      updateSiteFilterDropdown($("#mp-sf-site"), state.mpSearchTorrents);
      rerenderMpSearchTorrents();
      $("#mp-search-meta").textContent = `已加载上次搜索缓存：共 ${state.mpSearchTorrents.length} 条资源`;
    } finally {
      btn.disabled = false;
    }
  });

  async function runMpSearch() {
    const q = $("#mp-search-input").value.trim();
    if (!q) return toast("请输入搜索关键词", "warn");
    stopMpSearchStream(false);
    const mode = $("#mp-search-mode").value;
    const source = $("#mp-search-source").value;
    const btn = $("#btn-mp-search");

    if (mode === "media") {
      btn.disabled = true;
      btn.textContent = "搜索中...";
      $("#mp-search-progress").classList.add("hidden");
      $("#mp-search-torrents-card").classList.add("hidden");
      $("#mp-search-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1">正在搜索「${esc(q)}」...</div>`;
      try {
        const res = await api(`/api/mp/search?q=${encodeURIComponent(q)}&source=${encodeURIComponent(source)}`);
        if (!res.ok) {
          $("#mp-search-meta").textContent = res.msg || "搜索失败";
          $("#mp-search-grid").innerHTML = `<div class="empty-cell" style="grid-column:1/-1;color:var(--red)">${esc(res.msg || "搜索失败")}</div>`;
          return;
        }
        state.mpSearchItems = res.items || [];
        const inLibCnt = state.mpSearchItems.filter((x) => x.in_library).length;
        $("#mp-search-hide-lib-wrap")?.classList.toggle("hidden", inLibCnt === 0);
        $("#mp-search-meta").textContent = `关键词「${q}」命中 ${state.mpSearchItems.length} 部影视条目${inLibCnt > 0 ? `（其中 ${inLibCnt} 部已入库）` : ""}，点击海报可订阅或渐进式检索 PT 站资源`;
        renderMpPosterGrid("#mp-search-grid", state.mpSearchItems, "search");
      } finally {
        btn.disabled = false;
        btn.textContent = "搜索";
      }
      return;
    }

    // Progressive SSE torrent search
    $("#mp-search-grid").innerHTML = "";
    $("#mp-search-torrents-card").classList.remove("hidden");
    $("#mp-search-progress").classList.remove("hidden");
    $("#mp-search-prog-text").textContent = `正在向站点发起渐进式检索「${q}」...`;
    $("#mp-search-prog-pct").textContent = "0%";
    $("#mp-search-prog-bar").style.width = "4%";
    $("#mp-search-torrents-title").textContent = `PT 站点搜索：${q}`;
    $("#mp-search-torrents-list").innerHTML = `<div class="empty-cell">正在实时接收站点返回的种子（最快 1~2 秒出首批结果）...</div>`;
    state.mpSearchTorrents = [];
    state.mpSearchScope = "all";
    state.mpSearchLimit = 30;
    updateSiteFilterDropdown($("#mp-sf-site"), []);
    updateMpScopePills($("#mp-sf-scope-pills"), [], "all", () => {});
    $("#mp-search-torrents-cnt").textContent = "0";
    btn.disabled = true;
    btn.textContent = "检索中...";
    $("#btn-mp-search-stop").classList.remove("hidden");

    const params = new URLSearchParams({ q });
    const sitesParam = getMpSitesParam();
    if (sitesParam) params.set("sites", sitesParam);

    state.mpSearchStream = startMpTorrentStream(params, {
      onProgress(ev) {
        if (ev.text) $("#mp-search-prog-text").textContent = ev.text;
        const pct = ev.value != null ? Math.min(100, Math.max(4, Math.round(Number(ev.value)))) : null;
        if (pct != null) {
          $("#mp-search-prog-pct").textContent = `${pct}%`;
          $("#mp-search-prog-bar").style.width = `${pct}%`;
        }
      },
      onItems(items) {
        state.mpSearchTorrents = items;
        updateSiteFilterDropdown($("#mp-sf-site"), items);
        rerenderMpSearchTorrents();
      },
      onDone(items, ev) {
        state.mpSearchTorrents = items;
        $("#mp-search-prog-text").textContent = ev.text || `检索完成，共 ${items.length} 条资源`;
        $("#mp-search-prog-pct").textContent = "100%";
        $("#mp-search-prog-bar").style.width = "100%";
        $("#mp-search-meta").textContent = ev.text || `站点共检索到 ${items.length} 条资源`;
        updateSiteFilterDropdown($("#mp-sf-site"), items);
        rerenderMpSearchTorrents();
        stopMpSearchStream(false);
      },
      onError(msg) {
        $("#mp-search-prog-text").textContent = msg;
        $("#mp-search-meta").textContent = msg;
        toast(msg, "warn");
        if (!state.mpSearchTorrents.length) {
          $("#mp-search-torrents-list").innerHTML = `<div class="empty-cell">${esc(msg)}</div>`;
        }
        stopMpSearchStream(false);
      },
    });
  }

  $("#btn-mp-search").addEventListener("click", runMpSearch);
  $("#mp-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") runMpSearch(); });

  async function loadMpSubscribes() {
    try {
      const res = await api("/api/mp/subscribes");
      if (!res.ok) return;
      state.mpSubs = res.items || [];
      $("#mp-tab-subs-cnt").textContent = String(state.mpSubs.length);
      const stMap = { R: ["订阅中", "badge-green"], N: ["新建", "badge-teal"], P: ["待定", "badge-amber"], S: ["已暂停", "badge-neutral"] };
      $("#mp-subs-tbody").innerHTML = state.mpSubs.length
        ? state.mpSubs
            .map((s) => {
              const [sl, sc] = stMap[s.state] || [s.state || "-", "badge-neutral"];
              const epText = s.type === "电视剧" ? (s.total_episode > 0 ? `缺 ${s.lack_episode} / 共 ${s.total_episode} 集` : "追踪中") : "电影";
              return `<tr>
                <td>
                  <div style="display:flex;align-items:center;gap:10px">
                    ${s.poster ? `<img src="${esc(mpImgSrc(s.poster))}" style="width:34px;height:48px;object-fit:cover;border-radius:5px;border:1px solid var(--border)" />` : ""}
                    <div><strong>${esc(s.name)}</strong><div class="sub-path">${esc(s.year || "")}${s.vote ? ` · ★ ${s.vote}` : ""}</div></div>
                  </div>
                </td>
                <td><span class="badge badge-neutral">${esc(s.type || "-")}</span>${s.season != null ? ` S${s.season}` : ""}</td>
                <td class="mono">${esc(epText)}</td>
                <td><span class="badge ${sc}">${esc(sl)}</span></td>
                <td>
                  <div class="filter-bar" style="gap:4px">
                    <button class="btn btn-secondary btn-sm btn-mp-sub-search" data-id="${s.id}">立即搜</button>
                    <button class="btn btn-danger btn-sm btn-mp-sub-del" data-id="${s.id}" data-name="${esc(s.name)}">取消</button>
                  </div>
                </td>
              </tr>`;
            })
            .join("")
        : `<tr><td colspan="5" class="empty-cell">当前无活跃订阅</td></tr>`;

      $$(".btn-mp-sub-search").forEach((b) =>
        b.addEventListener("click", async () => {
          b.disabled = true;
          const r = await api("/api/mp/subscribe/search", { method: "POST", body: { id: Number(b.dataset.id) } });
          toast(r.msg || (r.ok ? "已触发搜索" : "失败"), r.ok ? "ok" : "err");
          b.disabled = false;
        })
      );
      $$(".btn-mp-sub-del").forEach((b) =>
        b.addEventListener("click", async () => {
          if (!confirm(`确定取消订阅「${b.dataset.name}」吗？`)) return;
          const r = await api("/api/mp/subscribe/delete", { method: "POST", body: { id: Number(b.dataset.id) } });
          toast(r.msg || (r.ok ? "已取消" : "失败"), r.ok ? "ok" : "err");
          loadMpSubscribes();
          loadOverview();
        })
      );
    } catch (_) {}
  }
  $("#btn-mp-subs-refresh").addEventListener("click", loadMpSubscribes);

  function stopMpDetailStream(userCancelled = false) {
    if (state.mpDetailStream) {
      state.mpDetailStream.stop();
      state.mpDetailStream = null;
    }
    const btn = $("#btn-mp-det-torrents");
    const stopBtn = $("#btn-mp-det-stop");
    if (btn) {
      btn.disabled = false;
      btn.textContent = state.mpDetailTorrents.length ? "重新搜索" : "搜索站点资源";
    }
    if (stopBtn) stopBtn.classList.add("hidden");
    if (userCancelled && $("#mp-det-prog-text")) {
      $("#mp-det-prog-text").textContent = `已手动停止搜索（保留已加载的 ${state.mpDetailTorrents.length} 条资源）`;
    }
  }

  function openMpDetail(item) {
    stopMpDetailStream(false);
    state.mpDetailItem = item;
    state.mpDetailTorrents = [];
    const subbed = isMpSubscribed(item);
    const li = item.lib_info || null;
    const libDetailParts = [];
    if (li) {
      if (li.title) libDetailParts.push(li.title + (li.year ? ` (${li.year})` : ""));
      if (li.quality) libDetailParts.push(li.quality);
      if (item.type === "电视剧" && (li.seasons || li.episodes)) {
        libDetailParts.push(`${li.seasons ? `${li.seasons}季 ` : ""}${li.episodes ? `共${li.episodes}集` : ""}`.trim());
      }
    }
    $("#mp-detail-title").textContent = `${item.title}${item.year ? ` (${item.year})` : ""}`;
    $("#mp-detail-body").innerHTML = `
      <div class="mp-detail-hero">
        <div class="mp-detail-poster">
          ${item.poster ? `<img src="${esc(mpImgSrc(item.poster))}" alt="${esc(item.title)}" />` : `<div class="mp-poster-fallback">${esc(item.title)}</div>`}
        </div>
        <div>
          <h3 style="margin:0 0 8px;font-size:18px">${esc(item.title)}${item.en_title ? ` <span class="hint-text" style="font-weight:400">${esc(item.en_title)}</span>` : ""}</h3>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
            <span class="badge badge-ink">${esc(item.type || "影视")}</span>
            ${item.year ? `<span class="badge badge-neutral">${esc(item.year)}</span>` : ""}
            ${item.vote > 0 ? `<span class="badge badge-amber">★ ${Number(item.vote).toFixed(1)}</span>` : ""}
            ${item.media_key ? `<span class="badge badge-neutral mono">${esc(item.media_key)}</span>` : ""}
            ${item.in_library ? `<span class="badge badge-teal">${esc(formatMpLibBadge(item))}</span>` : ""}
            ${subbed ? `<span class="badge badge-green">已在 MP 订阅中</span>` : ""}
          </div>
          ${
            item.in_library
              ? `<div class="mp-lib-banner">
                  <div><strong>✓ 飞牛影视库中已存在</strong>${libDetailParts.length ? ` · ${esc(libDetailParts.join(" · "))}` : ""}</div>
                  ${li?.path_hint ? `<div class="mp-lib-banner-path">${esc(li.path_hint)}</div>` : ""}
                </div>`
              : ""
          }
          <p style="font-size:13px;color:var(--text-secondary);line-height:1.65;margin:0 0 14px">${esc(item.overview || "暂无简介")}</p>
          <div class="filter-bar" style="gap:8px">
            ${item.type === "电视剧" ? `<label class="checkbox-inline"><span>季数</span><input id="mp-det-season" type="text" class="input-sm" style="width:54px" value="${item.season || 1}" /></label>` : ""}
            <button class="btn btn-primary btn-sm" id="btn-mp-det-sub" ${subbed ? "disabled" : ""}>${subbed ? "已加入订阅" : "加入 MP 订阅"}</button>
          </div>
        </div>
      </div>

      <div class="mp-det-search-box">
        <div class="mp-det-search-row">
          <select id="mp-det-mode" class="input-sm" title="搜索策略">
            <option value="exact_title" ${item.media_key ? "selected" : ""}>精确匹配（媒体ID+别名，空结果自动兜底）</option>
            <option value="exact_imdb">按 IMDB ID 匹配（空结果自动兜底）</option>
            <option value="fuzzy" ${!item.media_key ? "selected" : ""}>按关键词直接模糊搜</option>
          </select>
          <input id="mp-det-kw" type="text" class="input-sm" value="${esc(item.title)}" placeholder="自定义搜索词（如英文名）..." />
          <button class="btn btn-primary btn-sm" id="btn-mp-det-torrents">搜索站点资源</button>
          <button class="btn btn-danger btn-sm hidden" id="btn-mp-det-stop">停止</button>
        </div>
        <div id="mp-det-site-bar" class="mp-site-bar"></div>
        <div id="mp-det-progress" class="mp-sse-progress hidden">
          <div class="mp-sse-head">
            <span class="mp-sse-text" id="mp-det-prog-text">准备检索...</span>
            <span class="mono hint-text" id="mp-det-prog-pct">0%</span>
          </div>
          <div class="meter-track"><div class="meter-fill fill-teal" id="mp-det-prog-bar" style="width:0%"></div></div>
        </div>

        <div id="mp-det-torrents-wrap" class="hidden" style="margin-top:12px">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <h4 style="margin:0;font-size:14px">站点匹配资源</h4>
              <span class="badge badge-neutral" id="mp-det-torrents-cnt">0</span>
              <div class="pill-bar hidden" id="mp-df-scope-pills"></div>
            </div>
            <div class="filter-bar">
              <select id="mp-df-site" class="input-sm"><option value="">全部站点</option></select>
              <select id="mp-df-pix" class="input-sm">
                <option value="">全部画质</option>
                <option value="4k">4K / 2160p</option>
                <option value="1080p">1080p</option>
                <option value="remux">REMUX</option>
              </select>
              <select id="mp-df-sort" class="input-sm">
                <option value="smart" selected>智能排序（整季优先）</option>
                <option value="seeders">按做种数</option>
                <option value="size">按大小</option>
                <option value="pubdate">按发布时间</option>
              </select>
              <label class="checkbox-inline"><input type="checkbox" id="mp-df-free" /><span>仅 Free</span></label>
              <label class="checkbox-inline"><input type="checkbox" id="mp-df-zh" /><span>含中字</span></label>
              <input id="mp-df-kw" type="text" class="input-sm" placeholder="筛选..." style="width:120px" />
            </div>
          </div>
          <div id="mp-det-torrents-list" class="mp-res-list"></div>
        </div>
      </div>`;
    $("#mp-detail-modal").classList.remove("hidden");

    state.mpDetailScope = "all";
    state.mpDetailLimit = 30;
    if (state.mpSites.length) renderMpSiteBar($("#mp-det-site-bar"));
    else loadMpSites();

    const getDetFilter = () => ({
      scope: state.mpDetailScope || "all",
      site: $("#mp-df-site")?.value || "",
      pix: $("#mp-df-pix")?.value || "",
      sort: $("#mp-df-sort")?.value || "smart",
      free: Boolean($("#mp-df-free")?.checked),
      zh: Boolean($("#mp-df-zh")?.checked),
      kw: ($("#mp-df-kw")?.value || "").trim(),
    });
    const rerenderDet = () => {
      updateMpScopePills($("#mp-df-scope-pills"), state.mpDetailTorrents, state.mpDetailScope, (sc) => {
        state.mpDetailScope = sc;
        state.mpDetailLimit = 30;
        rerenderDet();
      });
      renderMpTorrentCards(
        "#mp-det-torrents-list",
        state.mpDetailTorrents,
        "detail",
        getDetFilter(),
        $("#mp-det-torrents-cnt"),
        state.mpDetailLimit,
        () => {
          state.mpDetailLimit += 50;
          rerenderDet();
        }
      );
    };

    ["#mp-df-site", "#mp-df-pix", "#mp-df-sort", "#mp-df-free", "#mp-df-zh"].forEach((s) =>
      $(s)?.addEventListener("change", () => {
        state.mpDetailLimit = 30;
        rerenderDet();
      })
    );
    $("#mp-df-kw")?.addEventListener("input", () => {
      state.mpDetailLimit = 30;
      rerenderDet();
    });

    $("#btn-mp-det-sub")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "提交中...";
      const body = { ...item };
      const sInp = $("#mp-det-season");
      if (sInp) body.season = Number(sInp.value) || 1;
      try {
        const r = await api("/api/mp/subscribe/add", { method: "POST", body });
        toast(r.msg || (r.ok ? "订阅成功" : "订阅失败"), r.ok ? "ok" : "err");
        if (r.ok) {
          btn.textContent = "已加入订阅";
          await loadMpSubscribes();
          loadOverview();
          renderMpPosterGrid("#mp-rec-grid", state.mpRecItems, "rec");
        } else {
          btn.disabled = false;
          btn.textContent = "加入 MP 订阅";
        }
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
        btn.textContent = "加入 MP 订阅";
      }
    });

    const runDetailSearch = () => {
      stopMpDetailStream(false);
      const mode = $("#mp-det-mode").value;
      const kw = ($("#mp-det-kw").value || item.title || "").trim();
      const btn = $("#btn-mp-det-torrents");
      btn.disabled = true;
      btn.textContent = "检索中...";
      $("#btn-mp-det-stop").classList.remove("hidden");
      $("#mp-det-progress").classList.remove("hidden");
      $("#mp-det-prog-text").textContent = `正在实时检索「${kw || item.title}」...`;
      $("#mp-det-prog-pct").textContent = "0%";
      $("#mp-det-prog-bar").style.width = "4%";
      $("#mp-det-torrents-wrap").classList.remove("hidden");
      $("#mp-det-torrents-list").innerHTML = `<div class="empty-cell">正在接收站点渐进式返回（最快 1~2 秒出结果）...</div>`;
      state.mpDetailTorrents = [];
      state.mpDetailScope = "all";
      state.mpDetailLimit = 30;
      updateSiteFilterDropdown($("#mp-df-site"), []);
      updateMpScopePills($("#mp-df-scope-pills"), [], "all", () => {});
      $("#mp-det-torrents-cnt").textContent = "0";

      const q = new URLSearchParams();
      if (mode !== "fuzzy" && item.media_key) {
        q.set("mediaid", item.media_key);
        q.set("mtype", item.type || "电影");
        q.set("area", mode === "exact_imdb" ? "imdbid" : "title");
        q.set("title", kw || item.title || "");
        if (item.year) q.set("year", item.year);
        const sInp = $("#mp-det-season");
        if (sInp) q.set("season", sInp.value || "1");
        q.set("fallback", "1");
      } else {
        q.set("q", kw || item.title || "");
      }
      const sitesParam = getMpSitesParam();
      if (sitesParam) q.set("sites", sitesParam);

      state.mpDetailStream = startMpTorrentStream(q, {
        onProgress(ev) {
          if (ev.text && $("#mp-det-prog-text")) $("#mp-det-prog-text").textContent = ev.text;
          const pct = ev.value != null ? Math.min(100, Math.max(4, Math.round(Number(ev.value)))) : null;
          if (pct != null && $("#mp-det-prog-pct")) {
            $("#mp-det-prog-pct").textContent = `${pct}%`;
            $("#mp-det-prog-bar").style.width = `${pct}%`;
          }
        },
        onFallback(ev) {
          state.mpDetailTorrents = [];
          if ($("#mp-det-prog-text")) $("#mp-det-prog-text").textContent = ev.text || "精确匹配未命中，自动切换为模糊搜索...";
          if ($("#mp-det-prog-bar")) $("#mp-det-prog-bar").style.width = "15%";
          toast(ev.text || "精确匹配为空，已自动切换为按片名模糊搜索", "warn");
        },
        onItems(items) {
          state.mpDetailTorrents = items;
          updateSiteFilterDropdown($("#mp-df-site"), items);
          rerenderDet();
        },
        onDone(items, ev) {
          state.mpDetailTorrents = items;
          if ($("#mp-det-prog-text")) {
            const fbNote = ev.fallback_used ? "（已由模糊搜索兜底）" : "";
            $("#mp-det-prog-text").textContent = `${ev.text || `检索完成，共 ${items.length} 条资源`}${fbNote}`;
          }
          if ($("#mp-det-prog-pct")) $("#mp-det-prog-pct").textContent = "100%";
          if ($("#mp-det-prog-bar")) $("#mp-det-prog-bar").style.width = "100%";
          updateSiteFilterDropdown($("#mp-df-site"), items);
          rerenderDet();
          stopMpDetailStream(false);
        },
        onError(msg) {
          if ($("#mp-det-prog-text")) $("#mp-det-prog-text").textContent = msg;
          toast(msg, "warn");
          if (!state.mpDetailTorrents.length && $("#mp-det-torrents-list")) {
            $("#mp-det-torrents-list").innerHTML = `<div class="empty-cell">${esc(msg)}</div>`;
          }
          stopMpDetailStream(false);
        },
      });
    };

    $("#btn-mp-det-torrents")?.addEventListener("click", runDetailSearch);
    $("#btn-mp-det-stop")?.addEventListener("click", () => stopMpDetailStream(true));
    $("#mp-det-kw")?.addEventListener("keydown", (e) => { if (e.key === "Enter") runDetailSearch(); });
  }
  $("#btn-close-mp-detail").addEventListener("click", () => {
    stopMpDetailStream(false);
    $("#mp-detail-modal").classList.add("hidden");
  });
  $("#mp-detail-modal").addEventListener("click", (e) => {
    if (e.target === $("#mp-detail-modal")) {
      stopMpDetailStream(false);
      $("#mp-detail-modal").classList.add("hidden");
    }
  });

  // ================= MODULE E: LIBRARY SEARCH =================
  async function runLibrarySearch() {
    const q = $("#lib-search-input").value.trim();
    if (!q) return toast("请输入番号、演员或片名关键词", "warn");
    const res = await api(`/api/library/search?q=${encodeURIComponent(q)}`);
    if (!res.ok) return toast(res.msg || "查询失败", "err");
    $("#lib-search-results").classList.remove("hidden");
    const codes = (res.codes || []).map((c) => `<span class="badge badge-ink">${esc(c)}</span>`).join(" ");
    $("#lib-search-meta").innerHTML = `关键词「<strong>${esc(res.query)}</strong>」${codes ? ` · 识别番号 ${codes}` : ""} · 命中媒体库 <strong>${res.videos.length}</strong> 条，历史转存 <strong>${res.shares.length}</strong> 条`;
    $("#search-videos-count").textContent = String(res.videos.length);
    $("#search-shares-count").textContent = String(res.shares.length);

    $("#search-videos-list").innerHTML = res.videos.length
      ? res.videos.map((v) => `<div class="search-item"><div class="search-item-title"><span>${esc(v.name)}</span>${(v.tags || []).map((t) => `<span class="badge badge-teal">${esc(t)}</span>`).join("")}${v.size ? `<span class="badge badge-neutral">${fmtBytes(v.size)}</span>` : ""}</div><div class="search-item-path">${esc(v.path)}</div></div>`).join("")
      : `<div class="empty-cell">媒体库中未找到匹配影片</div>`;

    $("#search-shares-list").innerHTML = res.shares.length
      ? res.shares.map((s) => `<div class="search-item"><div class="search-item-title"><span class="badge badge-neutral">${esc(s.type)}</span><span class="badge ${s.status === 1 ? "badge-green" : "badge-red"}">${s.status === 1 ? "成功" : "失败"}</span><span>${esc(s.share_name || s.share_id.slice(0, 60))}</span></div><div class="search-item-path">#${s.id} · ${esc(s.create_time)} · ${esc(s.share_id)}</div></div>`).join("")
      : `<div class="empty-cell">历史转存记录中未找到匹配项</div>`;
  }

  $("#btn-lib-search").addEventListener("click", runLibrarySearch);
  $("#lib-search-input").addEventListener("keydown", (e) => { if (e.key === "Enter") runLibrarySearch(); });

  init();
})();
