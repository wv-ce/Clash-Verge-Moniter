(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const VIEW_TITLES = {
    overview: "总览",
    ranking: "流量排行",
    connections: "活动连接",
    multipliers: "节点倍率",
    checkin: "订阅签到",
  };
  const VIEW_SUBTITLES = {
    multipliers: "自动识别或手动设置各代理节点的计费倍率",
    checkin: "管理订阅账号与每日自动签到",
  };
  const TOP_HOUR_TITLES = {
    "1": "近 1 小时排行",
    "24": "近 24 小时排行",
    "168": "近 7 天排行",
    "720": "近 30 天排行",
  };

  const state = {
    view: "overview",
    summary: null,
    connections: [],
    connPaused: false,
    tops: {},
    topDim: "app",
    topFlow: "proxy",
    topHours: localStorage.getItem("cvtm-top-hours") || "24",
    connFlow: "proxy",
    metric: localStorage.getItem("cvtm-metric") === "raw" ? "raw" : "billed",
    selectedId: null,
    liveHistory: [],
    usage: [],
    usageSeries: [],
    usageRangeMode: localStorage.getItem("cvtm-usage-range") || "24h",
    usageFlow: "proxy",
    usageSplit: localStorage.getItem("cvtm-usage-split") || "app",
    usageChartType: localStorage.getItem("cvtm-usage-chart-type") === "line" ? "line" : "bar",
    usageMeta: null,
    usageHover: -1,
    usageHighlightSeries: -1,
    usageLayout: null,
    multipliers: [],
    multSearch: "",
    multFilter: "all",
    multHighlightNode: "",
    checkinAccounts: [],
    editingCheckinId: null,
    checkinAuthMode: "session",
    pendingCheckinLogin: null,
    checkinStatusLoaded: false,
    checkinRefreshPending: 0,
    search: "",
    sortKey: "total",
    started: Date.now(),
  };

  const $pageTitle = $("#pageTitle");
  const $topbarLiveSubline = $("#topbarLiveSubline");
  const $topbarPageSubline = $("#topbarPageSubline");
  const $navConnBadge = $("#navConnBadge");
  const $exportBtn = $("#exportBtn");
  const $refreshBtn = $("#refreshBtn");
  const $metricTabsEl = $("#metricTabs");
  const $statusDot = $("#statusDot");
  const $statusText = $("#statusText");
  const $socketText = $("#socketText");
  const $subscriptionText = $("#subscriptionText");
  const $connBody = $("#connBody");
  const $connCount = $("#connCount");
  const $pauseConnBtn = $("#pauseConnBtn");
  const $detailPanel = $("#detailPanel");
  const $detail = $("#connectionDetail");
  const $topList = $("#topList");
  const $rankingTitle = $("#rankingTitle");
  const $search = $("#searchInput");
  const $sort = $("#sortSelect");
  const $usageCanvas = $("#usageChart");
  const $usageTooltip = $("#usageTooltip");
  const $usageBreakdown = $("#usageBreakdown");
  const $sidebarRateUp = $("#sidebarRateUp");
  const $sidebarRateDown = $("#sidebarRateDown");
  const $multList = $("#multList");
  const $multCount = $("#multCount");
  const $multSearch = $("#multSearch");
  const $multCustomForm = $("#multCustomForm");
  const $multCustomMsg = $("#multCustomMsg");
  const $checkinList = $("#checkinList");
  const $checkinCount = $("#checkinCount");
  const $checkinForm = $("#checkinForm");
  const $checkinFormTitle = $("#checkinFormTitle");
  const $checkinAuthTip = $("#checkinAuthTip");
  const $checkinDetectResult = $("#checkinDetectResult");
  const $themeToggle = $("#themeToggle");
  const $sidebarToggleBtn = $("#sidebarToggleBtn");
  const $sidebarDot = $("#sidebarDot");
  const $sidebarStatus = $("#sidebarStatus");
  const $toastHost = $("#toastHost");

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, type = "info") {
    if (!$toastHost || !message) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = String(message);
    $toastHost.appendChild(toast);
    while ($toastHost.children.length > 4) {
      $toastHost.removeChild($toastHost.firstChild);
    }
    setTimeout(() => {
      toast.classList.add("leaving");
      setTimeout(() => {
        if (toast.parentNode) toast.parentNode.removeChild(toast);
      }, 200);
    }, 2800);
  }

  async function copyText(value) {
    const text = String(value || "").trim();
    if (!text || text === "—") return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      showToast(`已复制：${text.length > 40 ? text.slice(0, 40) + "…" : text}`, "success");
    } catch (_) {
      showToast("复制失败", "error");
    }
  }

  function formatBytes(value, digits = 2) {
    const n = Number(value) || 0;
    if (n < 1024) return `${Math.round(n)} B`;
    const units = ["KiB", "MiB", "GiB", "TiB", "PiB"];
    let v = n;
    let i = -1;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i += 1;
    }
    return `${v.toFixed(v >= 100 ? 1 : digits)} ${units[i]}`;
  }

  function formatRate(value) {
    return `${formatBytes(value)}/s`;
  }

  function formatDuration(sec) {
    let s = Math.max(0, Math.floor(Number(sec) || 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    s %= 60;
    if (m < 60) return `${m}m ${s}s`;
    const h = Math.floor(m / 60);
    const mm = m % 60;
    if (h < 24) return `${h}h ${mm}m`;
    return `${Math.floor(h / 24)}d ${h % 24}h`;
  }

  function formatClock(ts) {
    if (!ts) return "-";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  }

  async function fetchJSON(url) {
    const res = await fetch(url, { cache: "no-store" });
    const body = await res.json().catch(() => null);
    if (!res.ok) throw new Error((body && body.error) || `${url} -> HTTP ${res.status}`);
    return body;
  }

  async function postJSON(url, data, timeoutMs = 30000) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller && timeoutMs > 0
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data || {}),
        signal: controller ? controller.signal : undefined,
      });
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new Error((body && body.error) || `${url} -> HTTP ${res.status}`);
      return body;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error("请求超时，请稍后重试");
      }
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function chartPalette() {
    const dark = document.documentElement.dataset.theme === "dark";
    return dark ? {
      up: "#34d399", down: "#7aa2ff",
      upFill: "rgba(52,211,153,.18)", downFill: "rgba(122,162,255,.16)",
      grid: "rgba(148,163,184,.16)", label: "rgba(148,163,184,.84)",
      hoverBg: "rgba(122,162,255,.10)",
      series: ["#7c72ff", "#38bdf8", "#34d399", "#fbbf24", "#f472b6", "#64748b"],
    } : {
      up: "#0f9f74", down: "#4f72f8",
      upFill: "rgba(15,159,116,.14)", downFill: "rgba(79,114,248,.12)",
      grid: "rgba(148,163,184,.28)", label: "rgba(100,116,139,.88)",
      hoverBg: "rgba(85,80,230,.06)",
      series: ["#5550e6", "#0ea5e9", "#10b981", "#f59e0b", "#ec4899", "#94a3b8"],
    };
  }

  function seriesColor(index, isOther, split, pal) {
    if (isOther) return pal.series[pal.series.length - 1];
    if (split === "direction") return index === 0 ? pal.down : pal.up;
    return pal.series[index % (pal.series.length - 1)];
  }

  function niceAxisTicks(maxVal, count = 4, isRate = false) {
    const rawMax = Math.max(0, Number(maxVal) || 0);
    const suffix = isRate ? "/s" : "";
    if (rawMax <= 0) {
      return {
        max: 4,
        ticks: Array.from({ length: count + 1 }, (_, i) => ({
          value: i,
          label: i === 0 ? "0" : `${i} B${suffix}`,
        })),
      };
    }
    const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
    let unitIdx = 0;
    let base = 1;
    while (rawMax / base >= 1024 && unitIdx < units.length - 1) {
      base *= 1024;
      unitIdx += 1;
    }
    const scaled = rawMax / base;
    const rawStep = scaled / count;
    const pow = Math.pow(10, Math.floor(Math.log10(rawStep || 1)));
    const norm = rawStep / pow;
    let niceNorm = 1;
    if (norm <= 1) niceNorm = 1;
    else if (norm <= 2) niceNorm = 2;
    else if (norm <= 2.5) niceNorm = 2.5;
    else if (norm <= 5) niceNorm = 5;
    else niceNorm = 10;
    const niceStepScaled = niceNorm * pow;
    const niceStep = niceStepScaled * base;
    const niceMax = niceStep * count;
    const ticks = [];
    for (let i = 0; i <= count; i++) {
      const val = niceStep * i;
      if (i === 0) {
        ticks.push({ value: 0, label: "0" });
      } else {
        const vInUnit = niceStepScaled * i;
        let lbl;
        if (vInUnit >= 1024 && unitIdx < units.length - 1) {
          const nextV = vInUnit / 1024;
          lbl = `${Number(nextV.toFixed(1))} ${units[unitIdx + 1]}${suffix}`;
        } else {
          const numStr = Number(vInUnit.toFixed(vInUnit < 10 ? 1 : 0));
          lbl = `${numStr} ${units[unitIdx]}${suffix}`;
        }
        ticks.push({ value: val, label: lbl });
      }
    }
    return { max: niceMax, ticks };
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    const rad = Math.min(r, w / 2, h / 2);
    if (rad <= 0.2) {
      ctx.rect(x, y, w, h);
      return;
    }
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x + rad, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.closePath();
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("cvtm-theme", theme);
    if ($themeToggle) {
      $themeToggle.title = theme === "dark" ? "切换为浅色模式" : "切换为深色模式";
    }
    drawChart($("#liveChart"), state.liveHistory, { upKey: "up_rate", downKey: "down_rate" });
    drawUsageChart($usageCanvas, state.usage, state.usageHover);
    renderUsageBreakdown();
  }

  function formatMultiplier(value) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "1x";
    return `${n.toFixed(4).replace(/\.?0+$/, "")}x`;
  }

  function multiplierSourceText(source) {
    if (source === "manual") return "手动设置";
    if (source === "auto") return "自动识别";
    return "默认 1x";
  }

  function multiplierBadgeHtml(mult, source, options = {}) {
    const n = Number(mult);
    const val = Number.isFinite(n) ? n : 1;
    const isOne = Math.abs(val - 1) <= 1e-6;
    if (!options.showOne && isOne && source !== "manual") return "";
    let cls = "mult-badge";
    if (val >= 4) cls += " very-high";
    else if (val > 1) cls += " high";
    else if (val < 1) cls += " low";
    if (source === "manual") cls += " manual";
    if (options.clickable) cls += " clickable";
    const title = `节点倍率 ${formatMultiplier(val)}（${multiplierSourceText(source)}）${options.clickable ? "，点击编辑" : ""}`;
    const nodeAttr = options.node ? ` data-edit-node="${escapeHtml(options.node)}"` : "";
    return `<span class="${cls}" title="${escapeHtml(title)}"${nodeAttr}>${formatMultiplier(val)}${source === "manual" ? "·手" : ""}</span>`;
  }

  function pillClass(value, route) {
    if (route === "直连") return "pill direct";
    if (route === "代理") return "pill proxy";
    if (route === "阻断") return "pill route-block";
    const s = String(value || "").toUpperCase();
    if (s === "DIRECT") return "pill direct";
    return "pill proxy";
  }

  function routeClass(value) {
    if (value === "直连") return "pill route-direct";
    if (value === "代理") return "pill route-proxy";
    if (value === "阻断") return "pill route-block";
    return "pill";
  }

  function renderSummary() {
    const s = state.summary;
    if (!s) return;
    const online = s.status === "online";
    $statusDot.className = `dot ${online ? "online" : "offline"}`;
    if ($sidebarDot) $sidebarDot.className = `dot ${online ? "online" : "offline"}`;
    $statusText.textContent = online ? "已连接 · 正在采集" : (s.last_error || "未连接");
    if ($socketText) {
      $socketText.textContent = s.socket || "";
      $socketText.title = s.socket || "控制接口";
    }
    if ($subscriptionText) {
      $subscriptionText.textContent = s.current_subscription
        ? `订阅：${s.current_subscription}${s.subscription_count > 1 ? `（共 ${s.subscription_count} 个）` : ""}`
        : "订阅 -";
    }
    if ($sidebarStatus) $sidebarStatus.textContent = online ? "已连接" : "未连接";
    if ($sidebarRateUp) $sidebarRateUp.textContent = `↑ ${formatRate(s.rate_up)}`;
    if ($sidebarRateDown) $sidebarRateDown.textContent = `↓ ${formatRate(s.rate_down)}`;

    $("#activeConnections").textContent = String(s.active_connections || 0);
    if ($navConnBadge) $navConnBadge.textContent = String(s.active_connections || 0);
    const $overviewRateFoot = $("#overviewRateFoot");
    if ($overviewRateFoot) {
      $overviewRateFoot.textContent = `实时 ↑ ${formatRate(s.rate_up)} · ↓ ${formatRate(s.rate_down)} · 内存 ${formatBytes(s.memory)}`;
    }

    const directToday = (s.direct_today_up || 0) + (s.direct_today_down || 0);
    const proxyTodayRaw = (s.proxy_today_up || 0) + (s.proxy_today_down || 0);
    const proxyTodayBilledUp = s.proxy_today_billed_up ?? s.proxy_today_up ?? 0;
    const proxyTodayBilledDown = s.proxy_today_billed_down ?? s.proxy_today_down ?? 0;
    const proxyTodayBilled = proxyTodayBilledUp + proxyTodayBilledDown;
    const routeTotal = directToday + proxyTodayRaw;
    const directPct = routeTotal ? (directToday / routeTotal * 100).toFixed(1) : "0.0";
    const proxyPct = routeTotal ? (proxyTodayRaw / routeTotal * 100).toFixed(1) : "0.0";

    $("#todayDirect").textContent = formatBytes(directToday);
    $("#todayDirectSplit").textContent = `↑ ${formatBytes(s.direct_today_up)} · ↓ ${formatBytes(s.direct_today_down)} · 占实际 ${directPct}%`;

    const billedMode = state.metric === "billed";
    const $proxyLabel = $("#todayProxyLabel");
    if ($proxyLabel) {
      $proxyLabel.textContent = billedMode ? "今日代理 · 计费消耗" : "今日代理 · 实际流量";
    }
    const hasDiff = Math.abs(proxyTodayBilled - proxyTodayRaw) > 0;
    if (billedMode) {
      $("#todayProxy").textContent = formatBytes(proxyTodayBilled);
      $("#todayProxySplit").textContent = hasDiff
        ? `实际 ${formatBytes(proxyTodayRaw)} · ↑ ${formatBytes(proxyTodayBilledUp)} · ↓ ${formatBytes(proxyTodayBilledDown)}`
        : `↑ ${formatBytes(proxyTodayBilledUp)} · ↓ ${formatBytes(proxyTodayBilledDown)} · 占比 ${proxyPct}%`;
    } else {
      $("#todayProxy").textContent = formatBytes(proxyTodayRaw);
      $("#todayProxySplit").textContent = hasDiff
        ? `计费 ${formatBytes(proxyTodayBilled)} · ↑ ${formatBytes(s.proxy_today_up)} · ↓ ${formatBytes(s.proxy_today_down)}`
        : `↑ ${formatBytes(s.proxy_today_up)} · ↓ ${formatBytes(s.proxy_today_down)} · 占比 ${proxyPct}%`;
    }

    const $allProxyLabel = $("#allProxyLabel");
    if ($allProxyLabel) {
      $allProxyLabel.textContent = billedMode ? "累计代理 · 计费" : "累计代理 · 实际";
    }
    const allRaw = (s.all_up || 0) + (s.all_down || 0);
    const proxyAllUp = billedMode ? (s.proxy_all_billed_up ?? s.proxy_all_up ?? 0) : (s.proxy_all_up ?? 0);
    const proxyAllDown = billedMode ? (s.proxy_all_billed_down ?? s.proxy_all_down ?? 0) : (s.proxy_all_down ?? 0);
    const proxyAllTotal = proxyAllUp + proxyAllDown;
    const allTotalDisplay = proxyAllTotal > 0 || allRaw === 0 ? proxyAllTotal : allRaw;
    $("#allTotal").textContent = formatBytes(allTotalDisplay);
    $("#allSplit").textContent = allRaw > 0
      ? `含直连总计 ${formatBytes(allRaw)} · ↑ ${formatBytes(proxyAllUp)} · ↓ ${formatBytes(proxyAllDown)}`
      : `↑ ${formatBytes(proxyAllUp)} · ↓ ${formatBytes(proxyAllDown)}`;

    document.title = `↑ ${formatRate(s.rate_up)}  ↓ ${formatRate(s.rate_down)} · Clash Verge Monitor`;
  }

  async function refreshSummary() {
    try {
      const s = await fetchJSON("/api/summary");
      state.summary = s;
      renderSummary();
    } catch (err) {
      $statusDot.className = "dot offline";
      $statusText.textContent = String(err.message || err);
    }
  }

  function sortConnections(list) {
    const key = state.sortKey === "total" && state.metric === "billed" ? "billed_total" : state.sortKey;
    return [...list].sort((a, b) => (Number(b[key]) || 0) - (Number(a[key]) || 0));
  }

  function filteredConnections() {
    const q = state.search.trim().toLowerCase();
    let rows = state.connections;
    if (state.connFlow === "proxy") {
      rows = rows.filter((c) => c.route === "代理");
    } else if (state.connFlow === "direct") {
      rows = rows.filter((c) => c.route === "直连");
    }
    if (q) {
      rows = rows.filter((c) => {
        const hay = [
          c.app, c.process, c.process_path, c.host, c.domain, c.destination,
          c.destination_ip, c.rule, c.rule_payload, c.proxy, c.node, c.subscription, c.route,
          c.chain_text, c.asn, c.geo, c.inbound,
        ].join(" ").toLowerCase();
        return hay.includes(q);
      });
    }
    return sortConnections(rows);
  }

  function renderConnections() {
    const rows = filteredConnections();
    if (state.selectedId && !rows.some((c) => c.id === state.selectedId)) {
      state.selectedId = null;
    }
    $connCount.textContent = rows.length === state.connections.length
      ? String(rows.length)
      : `${rows.length}/${state.connections.length}`;
    if (!rows.length) {
      $connBody.innerHTML = '<tr><td colspan="7"><div class="empty">没有匹配的活动连接</div></td></tr>';
      renderDetail(null);
      return;
    }
    const max = 400;
    const billedMode = state.metric === "billed";
    const showRouteTag = state.connFlow === "all";
    const multiSub = (state.summary && state.summary.subscription_count > 1);
    $connBody.innerHTML = rows.slice(0, max).map((c) => {
      const mult = Number(c.multiplier ?? 1);
      const isDiff = Math.abs(mult - 1) > 1e-6;
      const totalVal = billedMode ? (c.billed_total ?? c.total) : c.total;
      const upVal = billedMode ? (c.billed_upload ?? c.upload) : c.upload;
      const downVal = billedMode ? (c.billed_download ?? c.download) : c.download;
      const totalSub = isDiff
        ? `${billedMode ? "实际" : "计费"} ${formatBytes(billedMode ? c.total : (c.billed_total ?? c.total))}`
        : `↑ ${formatBytes(upVal)} · ↓ ${formatBytes(downVal)}`;
      const badge = c.route === "代理" ? multiplierBadgeHtml(mult, c.multiplier_source) : "";
      const routeTag = showRouteTag
        ? `<span class="${routeClass(c.route)}">${escapeHtml(c.route || "—")}</span>`
        : "";
      const subLine = multiSub && c.route === "代理" && c.subscription && c.subscription !== "未知订阅"
        ? `<div class="cell-sub" title="${escapeHtml(c.subscription)}">${escapeHtml(c.subscription)}</div>`
        : "";
      const destSub = [c.destination, c.geo].filter(Boolean).join(" · ") || "—";
      const ruleText = c.rule_payload ? `${c.rule || ""} · ${c.rule_payload}` : (c.rule || "—");
      const hasRate = (Number(c.up_rate) || 0) >= 1 || (Number(c.down_rate) || 0) >= 1;
      const rateHtml = hasRate
        ? `<span class="rate-up-line">↑ ${formatRate(c.up_rate)}</span><br><span class="rate-active">↓ ${formatRate(c.down_rate)}</span>`
        : `<span class="rate-idle">—</span>`;
      return `
        <tr data-id="${escapeHtml(c.id)}" class="${c.id === state.selectedId ? "selected" : ""}">
          <td>
            <div class="cell-main" title="${escapeHtml(c.app)}">${escapeHtml(c.app)}</div>
            <div class="cell-sub" title="${escapeHtml(c.process || c.process_path || "")}">${escapeHtml(c.process || "—")}</div>
          </td>
          <td>
            <div class="cell-main" title="${escapeHtml(c.host || c.domain)}">${escapeHtml(c.host || c.domain || "—")}</div>
            <div class="cell-sub" title="${escapeHtml(destSub)}">${escapeHtml(destSub)}</div>
          </td>
          <td>
            <div class="node-cell">${routeTag}<span class="${pillClass(c.node || c.proxy, c.route)}" title="${escapeHtml(c.chain_text)}">${escapeHtml(c.node || c.proxy || "—")}</span>${badge}</div>
            ${subLine}
          </td>
          <td><span class="pill rule-cell" title="${escapeHtml(ruleText)}">${escapeHtml(ruleText)}</span></td>
          <td class="num">
            <div class="cell-main">${formatBytes(totalVal)}</div>
            <div class="cell-sub">${escapeHtml(totalSub)}</div>
          </td>
          <td class="num">${rateHtml}</td>
          <td class="num">${formatDuration(c.duration_sec)}</td>
        </tr>
      `;
    }).join("");
    if (rows.length > max) {
      $connBody.insertAdjacentHTML("beforeend", `<tr><td colspan="7"><div class="empty">仅显示前 ${max} 条，使用搜索缩小范围</div></td></tr>`);
    }
    const selected = state.selectedId ? rows.find((c) => c.id === state.selectedId) : null;
    renderDetail(selected || null);
  }

  function renderDetail(c) {
    if (!c) {
      if ($detailPanel) $detailPanel.classList.add("hidden");
      $detail.innerHTML = "";
      return;
    }
    if ($detailPanel) $detailPanel.classList.remove("hidden");
    const mult = Number(c.multiplier ?? 1);
    const billedUp = c.billed_upload ?? c.upload;
    const billedDown = c.billed_download ?? c.download;
    const billedTotal = c.billed_total ?? (billedUp + billedDown);

    const groups = [
      {
        title: "连接与目标",
        items: [
          { label: "域名 / Host", value: c.host || c.domain || "—", copy: true },
          { label: "目标地址", value: c.destination || "—", copy: true },
          { label: "源地址", value: c.source || "—" },
          { label: "ASN / GeoIP", value: [c.asn, c.geo].filter(Boolean).join(" · ") || "—" },
        ],
      },
      {
        title: "代理与计费",
        items: [
          { label: "流量类型 · 订阅", value: `${c.route || "—"} · ${c.subscription || "—"}` },
          { label: "节点与倍率", value: `${c.node || c.proxy || "—"}（${formatMultiplier(mult)} · ${multiplierSourceText(c.multiplier_source)}）` },
          { label: "命中规则", value: c.rule_payload ? `${c.rule || "—"} · ${c.rule_payload}` : (c.rule || "—") },
          { label: "出口链路", value: c.chain_text || c.proxy || "—" },
          { label: "计费消耗 / 实际流量", value: `${formatBytes(billedTotal)}（↑ ${formatBytes(billedUp)} / ↓ ${formatBytes(billedDown)}） · 实 ${formatBytes(c.total)}` },
        ],
      },
      {
        title: "进程与协议",
        items: [
          { label: "进程名", value: c.process || "—" },
          { label: "进程路径", value: c.process_path || "—", copy: true },
          { label: "网络 / 入站 / DNS", value: `${(c.network || "—").toUpperCase()} · ${c.inbound || "—"} · ${c.dns_mode || "—"}` },
          { label: "开始 / 持续 / 速率", value: `${c.start || "—"} · ${formatDuration(c.duration_sec)} · ↑ ${formatRate(c.up_rate)} ↓ ${formatRate(c.down_rate)}` },
        ],
      },
    ];

    $detail.innerHTML = `
      <div class="detail-head-main">
        <div class="detail-title">${escapeHtml(c.app || "未知应用")}</div>
        <div class="detail-sub">${escapeHtml(c.host || c.domain || c.destination || "—")}</div>
      </div>
      <div class="detail-groups">
        ${groups.map((g) => `
          <div class="detail-group">
            <div class="detail-group-title">${escapeHtml(g.title)}</div>
            <div class="detail-kv-list">
              ${g.items.map((item) => `
                <div class="kv">
                  <label>${escapeHtml(item.label)}</label>
                  <div class="kv-val${item.copy && item.value !== "—" ? " kv-copy" : ""}"${item.copy && item.value !== "—" ? ` data-copy="${escapeHtml(item.value)}" title="点击复制"` : ""}>${escapeHtml(item.value)}</div>
                </div>
              `).join("")}
            </div>
          </div>
        `).join("")}
      </div>
    `;
  }

  async function refreshConnections(force = false) {
    if (state.connPaused && !force) return;
    try {
      const data = await fetchJSON("/api/connections?limit=1000");
      state.connections = data.connections || [];
      renderConnections();
    } catch (err) {
      $connBody.innerHTML = `<tr><td colspan="7"><div class="empty">${escapeHtml(err.message || err)}</div></td></tr>`;
    }
  }

  function renderTop() {
    const rows = state.tops[state.topDim] || [];
    if (!rows.length) {
      $topList.innerHTML = '<div class="empty">暂无排行数据，采集几秒后再看</div>';
      return;
    }
    const billedMode = state.metric === "billed";
    const totalOf = (r) => billedMode ? (r.billed_total ?? r.total ?? 0) : (r.total ?? 0);
    const max = Math.max(...rows.map((r) => totalOf(r)), 1);
    const sumAll = Math.max(rows.reduce((acc, r) => acc + totalOf(r), 0), 1);
    $topList.innerHTML = rows.map((r, i) => {
      const primaryTotal = totalOf(r);
      const primaryUp = billedMode ? (r.billed_up ?? r.up ?? 0) : (r.up ?? 0);
      const primaryDown = billedMode ? (r.billed_down ?? r.down ?? 0) : (r.down ?? 0);
      const otherTotal = billedMode ? (r.total ?? 0) : (r.billed_total ?? r.total ?? 0);
      const hasDiff = Math.abs((r.billed_total ?? r.total ?? 0) - (r.total ?? 0)) > 0;
      const pct = Math.max(1.5, (primaryTotal / max) * 100);
      const sharePct = (primaryTotal / sumAll * 100);
      const shareStr = `${sharePct < 10 && sharePct > 0 ? sharePct.toFixed(1) : sharePct.toFixed(0)}%`;
      const isNodeDim = state.topDim === "node" && String(r.key || "").toUpperCase() !== "DIRECT";
      const badge = isNodeDim
        ? multiplierBadgeHtml(r.multiplier ?? 1, r.multiplier_source, {
            showOne: true,
            clickable: true,
            node: r.key,
          })
        : "";
      const rankCls = i < 3 ? `rank-no top-${i + 1}` : "rank-no";
      const subParts = [
        hasDiff ? `${billedMode ? "实际" : "计费"} ${formatBytes(otherTotal)}` : "",
        `↑ ${formatBytes(primaryUp)} · ↓ ${formatBytes(primaryDown)}`,
        `${Number(r.connections) || 0} 次连接`,
      ].filter(Boolean);
      return `
        <div class="rank-row">
          <div class="${rankCls}">${i + 1}</div>
          <div class="rank-main">
            <div class="rank-key-row">
              <div class="rank-key" title="${escapeHtml(r.key)}">${escapeHtml(r.key || "未知")}</div>
              ${badge}
            </div>
            <div class="rank-bar"><span style="width:${pct}%"></span></div>
          </div>
          <div class="rank-usage">
            <div class="rank-usage-top">
              <strong>${formatBytes(primaryTotal)}</strong>
              <span class="rank-share">${shareStr}</span>
            </div>
            <div class="rank-usage-sub">${escapeHtml(subParts.join(" · "))}</div>
          </div>
        </div>
      `;
    }).join("");
  }

  async function refreshTops() {
    if ($rankingTitle) {
      $rankingTitle.textContent = TOP_HOUR_TITLES[String(state.topHours)] || "近 24 小时排行";
    }
    try {
      const data = await fetchJSON(`/api/tops?hours=${encodeURIComponent(state.topHours)}&limit=25&flow=${state.topFlow}&metric=${state.metric}`);
      state.tops = data;
      renderTop();
    } catch (err) {
      $topList.innerHTML = `<div class="empty">${escapeHtml(err.message || err)}</div>`;
    }
  }

  function setupCanvas(canvas) {
    if (!canvas || canvas.offsetParent === null) return null;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return null;
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(120, Math.floor(rect.width));
    const h = Math.max(54, Math.floor(rect.height));
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function drawChart(canvas, points, options) {
    const setup = setupCanvas(canvas);
    if (!setup) return;
    const { ctx, w, h } = setup;
    const pal = chartPalette();
    ctx.clearRect(0, 0, w, h);
    const compact = w < 220;
    if (!points || points.length < 2) {
      ctx.fillStyle = pal.label;
      ctx.font = compact ? '10px -apple-system, "PingFang SC", sans-serif' : '12px -apple-system, "PingFang SC", sans-serif';
      ctx.textAlign = "center";
      ctx.fillText("等待采样…", w / 2, h / 2);
      return;
    }
    const upKey = options.upKey || "up_rate";
    const downKey = options.downKey || "down_rate";
    const rawMax = Math.max(0, ...points.map((p) => Math.max(Number(p[upKey]) || 0, Number(p[downKey]) || 0)));
    const tickCount = compact ? 2 : (h < 140 ? 3 : 4);
    const scale = niceAxisTicks(rawMax, tickCount, true);
    const maxVal = scale.max || 1;

    ctx.font = compact ? '9px -apple-system, "PingFang SC", sans-serif' : '10px -apple-system, "PingFang SC", sans-serif';
    let pad;
    if (compact) {
      pad = { l: 3, r: 3, t: 14, b: 14 };
    } else {
      const maxLabelW = Math.max(...scale.ticks.map((t) => ctx.measureText(t.label).width), 24);
      pad = { l: Math.ceil(maxLabelW) + 14, r: 10, t: 10, b: 20 };
    }
    const chartW = w - pad.l - pad.r;
    const chartH = h - pad.t - pad.b;
    const x = (i) => pad.l + (i / (points.length - 1)) * chartW;
    const y = (v) => pad.t + chartH - Math.min(1, (Number(v) || 0) / maxVal) * chartH;

    for (let i = 0; i <= tickCount; i++) {
      const tick = scale.ticks[tickCount - i];
      const yy = pad.t + chartH * i / tickCount;
      ctx.save();
      ctx.strokeStyle = pal.grid;
      ctx.lineWidth = 1;
      if (i < tickCount) ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(pad.l, yy);
      ctx.lineTo(w - pad.r, yy);
      ctx.stroke();
      ctx.restore();
      if (!compact) {
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillStyle = pal.label;
        ctx.fillText(tick.label, pad.l - 8, yy);
      }
    }
    if (compact) {
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillStyle = pal.label;
      ctx.fillText(`峰值 ${scale.ticks[tickCount].label}`, pad.l + 1, 1);
    }

    function drawSeries(key, color, fill) {
      const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + chartH);
      grad.addColorStop(0, fill);
      grad.addColorStop(1, "rgba(0,0,0,0)");
      ctx.beginPath();
      points.forEach((p, i) => {
        const xx = x(i), yy = y(p[key]);
        if (i === 0) ctx.moveTo(xx, yy);
        else ctx.lineTo(xx, yy);
      });
      ctx.lineTo(x(points.length - 1), pad.t + chartH);
      ctx.lineTo(x(0), pad.t + chartH);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();

      ctx.beginPath();
      points.forEach((p, i) => {
        const xx = x(i), yy = y(p[key]);
        if (i === 0) ctx.moveTo(xx, yy);
        else ctx.lineTo(xx, yy);
      });
      ctx.strokeStyle = color;
      ctx.lineWidth = compact ? 1.4 : 1.7;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.stroke();
    }

    drawSeries(upKey, pal.up, pal.upFill);
    drawSeries(downKey, pal.down, pal.downFill);

    ctx.fillStyle = pal.label;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(formatClock(points[0].ts), pad.l, h - (compact ? 2 : 5));
    ctx.textAlign = "right";
    ctx.fillText(formatClock(points[points.length - 1].ts), w - pad.r, h - (compact ? 2 : 5));
  }

  async function refreshLiveHistory() {
    try {
      const data = await fetchJSON("/api/history?minutes=2&bucket=2");
      state.liveHistory = data.points || [];
      drawChart($("#liveChart"), state.liveHistory, { upKey: "up_rate", downKey: "down_rate" });
    } catch (_) {}
  }

  function usageMetricTotal(obj) {
    const billedMode = state.metric === "billed";
    if (!obj) return 0;
    return Number(billedMode ? (obj.billed_total ?? obj.total ?? ((obj.billed_up ?? obj.up ?? 0) + (obj.billed_down ?? obj.down ?? 0))) : (obj.total ?? ((obj.up ?? 0) + (obj.down ?? 0)))) || 0;
  }

  function usageSegmentValues(p) {
    const segs = Array.isArray(p.segments) && p.segments.length ? p.segments : null;
    if (segs) {
      return segs.map((s) => usageMetricTotal(s));
    }
    const billedMode = state.metric === "billed";
    const down = Number(billedMode ? (p.billed_down ?? p.down) : p.down) || 0;
    const up = Number(billedMode ? (p.billed_up ?? p.up) : p.up) || 0;
    return [down, up];
  }

  function drawUsageChart(canvas, points, hoverIndex = -1) {
    const setup = setupCanvas(canvas);
    if (!setup) return;
    const { ctx, w, h } = setup;
    const pal = chartPalette();
    ctx.clearRect(0, 0, w, h);
    state.usageLayout = null;
    if (!points || !points.length) {
      ctx.fillStyle = pal.label;
      ctx.font = '12px -apple-system, "PingFang SC", sans-serif';
      ctx.textAlign = "center";
      ctx.fillText("等待用量采样数据…", w / 2, h / 2);
      return;
    }

    const split = (state.usageMeta && state.usageMeta.split) || state.usageSplit;
    const seriesList = state.usageSeries || [];
    const highlightIdx = state.usageHighlightSeries;
    const chartType = state.usageChartType;

    let rawMax = 0;
    if (chartType === "line" && seriesList.length) {
      points.forEach((p) => {
        const vals = usageSegmentValues(p);
        vals.forEach((v, idx) => {
          if (highlightIdx >= 0 && idx !== highlightIdx) return;
          if (v > rawMax) rawMax = v;
        });
      });
    } else {
      points.forEach((p) => {
        const vals = usageSegmentValues(p);
        const sum = vals.reduce((a, b) => a + b, 0);
        if (sum > rawMax) rawMax = sum;
      });
    }

    const tickCount = 4;
    const scale = niceAxisTicks(rawMax, tickCount, false);
    const maxVal = scale.max || 1;

    ctx.font = '10px -apple-system, "PingFang SC", sans-serif';
    const maxLabelW = Math.max(...scale.ticks.map((t) => ctx.measureText(t.label).width), 24);
    const pad = { l: Math.ceil(maxLabelW) + 14, r: 12, t: 14, b: 26 };
    const chartW = w - pad.l - pad.r;
    const chartH = h - pad.t - pad.b;
    const slot = chartW / points.length;
    const barW = Math.min(26, Math.max(5, slot * 0.56));

    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= tickCount; i++) {
      const tick = scale.ticks[tickCount - i];
      const yy = pad.t + chartH * i / tickCount;
      ctx.save();
      ctx.strokeStyle = pal.grid;
      ctx.lineWidth = 1;
      ctx.setLineDash(i < tickCount ? [2, 3] : []);
      ctx.beginPath();
      ctx.moveTo(pad.l, yy);
      ctx.lineTo(w - pad.r, yy);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = pal.label;
      ctx.fillText(tick.label, pad.l - 8, yy);
    }

    if (chartType === "line") {
      const nSeries = Math.max(seriesList.length, usageSegmentValues(points[0]).length);
      const xPos = (i) => pad.l + i * slot + slot / 2;
      const yPos = (v) => pad.t + chartH - Math.min(1, (v || 0) / maxVal) * chartH;

      if (hoverIndex >= 0 && hoverIndex < points.length) {
        const hx = xPos(hoverIndex);
        ctx.save();
        ctx.fillStyle = pal.hoverBg;
        ctx.fillRect(pad.l + hoverIndex * slot, pad.t, slot, chartH);
        ctx.strokeStyle = pal.grid;
        ctx.setLineDash([2, 2]);
        ctx.beginPath();
        ctx.moveTo(hx, pad.t);
        ctx.lineTo(hx, pad.t + chartH);
        ctx.stroke();
        ctx.restore();
      }

      for (let sIdx = nSeries - 1; sIdx >= 0; sIdx--) {
        const meta = seriesList[sIdx] || {};
        const color = seriesColor(sIdx, Boolean(meta.is_other), split, pal);
        const dimmed = highlightIdx >= 0 && highlightIdx !== sIdx;
        ctx.save();
        ctx.globalAlpha = dimmed ? 0.18 : 1;
        ctx.beginPath();
        points.forEach((p, i) => {
          const vals = usageSegmentValues(p);
          const xx = xPos(i);
          const yy = yPos(vals[sIdx] || 0);
          if (i === 0) ctx.moveTo(xx, yy);
          else ctx.lineTo(xx, yy);
        });
        ctx.strokeStyle = color;
        ctx.lineWidth = highlightIdx === sIdx ? 2.4 : 1.8;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.stroke();

        if (hoverIndex >= 0 && hoverIndex < points.length) {
          const vals = usageSegmentValues(points[hoverIndex]);
          const val = vals[sIdx] || 0;
          if (val > 0) {
            ctx.beginPath();
            ctx.arc(xPos(hoverIndex), yPos(val), 3.4, 0, Math.PI * 2);
            ctx.fillStyle = color;
            ctx.fill();
            ctx.lineWidth = 1.4;
            ctx.strokeStyle = "#fff";
            ctx.stroke();
          }
        }
        ctx.restore();
      }
    } else {
      points.forEach((p, i) => {
        const vals = usageSegmentValues(p);
        const x = pad.l + i * slot + (slot - barW) / 2;
        if (i === hoverIndex) {
          ctx.fillStyle = pal.hoverBg;
          ctx.fillRect(pad.l + i * slot, pad.t, slot, chartH);
        }
        let accY = pad.t + chartH;
        const nonZeroIndices = [];
        vals.forEach((v, sIdx) => {
          if (v > 0) nonZeroIndices.push(sIdx);
        });
        nonZeroIndices.forEach((sIdx, pos) => {
          const v = vals[sIdx];
          const rawH = (v / maxVal) * chartH;
          if (rawH < 0.4) return;
          const gap = pos > 0 ? 1.5 : 0;
          const segH = Math.max(2, rawH - gap);
          const segY = Math.max(pad.t, accY - gap - segH);
          const actualH = Math.max(1, accY - gap - segY);
          const meta = seriesList[sIdx] || {};
          const color = seriesColor(sIdx, Boolean(meta.is_other), split, pal);
          const dimmed = highlightIdx >= 0 && highlightIdx !== sIdx;
          ctx.save();
          ctx.globalAlpha = dimmed ? 0.18 : 1;
          ctx.fillStyle = color;
          roundRectPath(ctx, x, segY, barW, actualH, 2.5);
          ctx.fill();
          ctx.restore();
          accY = segY;
        });
      });
    }

    const labelStep = Math.max(1, Math.ceil(points.length / 6));
    ctx.fillStyle = pal.label;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    points.forEach((p, i) => {
      if (i % labelStep !== 0 && i !== points.length - 1) return;
      ctx.fillText(p.label || "", pad.l + i * slot + slot / 2, h - 7);
    });
    state.usageLayout = { pad, chartW, chartH, slot, barW, count: points.length };
  }

  function renderUsageBreakdown() {
    if (!$usageBreakdown) return;
    const series = state.usageSeries || [];
    if (!series.length) {
      $usageBreakdown.innerHTML = '<div class="empty">当前时间范围暂无流量明细</div>';
      return;
    }
    const pal = chartPalette();
    const billedMode = state.metric === "billed";
    const split = (state.usageMeta && state.usageMeta.split) || state.usageSplit;
    const hl = state.usageHighlightSeries;
    $usageBreakdown.innerHTML = series.map((item, idx) => {
      const color = seriesColor(idx, Boolean(item.is_other), split, pal);
      const val = billedMode ? (item.billed_total ?? item.total ?? 0) : (item.total ?? 0);
      const up = billedMode ? (item.billed_up ?? item.up ?? 0) : (item.up ?? 0);
      const down = billedMode ? (item.billed_down ?? item.down ?? 0) : (item.down ?? 0);
      const otherVal = billedMode ? (item.total ?? 0) : (item.billed_total ?? item.total ?? 0);
      const hasDiff = Math.abs((item.billed_total ?? item.total ?? 0) - (item.total ?? 0)) > 0;
      const share = Number(billedMode ? (item.share_billed ?? item.share_raw ?? 0) : (item.share_raw ?? 0)) || 0;
      const barPct = val > 0 ? Math.max(1.8, Math.min(100, share)) : 0;

      const metaParts = [];
      if (split !== "direction") {
        metaParts.push(`${Number(item.connections || 0).toLocaleString()} 次连接`);
        metaParts.push(`↑ ${formatBytes(up)}`);
        metaParts.push(`↓ ${formatBytes(down)}`);
      } else {
        metaParts.push(`${Number(item.connections || 0).toLocaleString()} 次连接`);
      }
      if (hasDiff) {
        metaParts.push(`${billedMode ? "实际" : "计费"} ${formatBytes(otherVal)}`);
      }
      metaParts.push(`${share.toFixed(share < 10 && share > 0 ? 1 : 0)}%`);

      let multHtml = "";
      let accentPart = "";
      if (split === "node" && !item.is_other) {
        const mult = Number(item.multiplier ?? 1);
        multHtml = multiplierBadgeHtml(mult, item.multiplier_source, {
          showOne: false,
          clickable: true,
          node: item.key,
        });
        if (Math.abs(mult - 1) > 1e-6) {
          accentPart = ` · <span class="ub-accent">${formatMultiplier(mult)} 倍率</span>`;
        }
      }

      const cls = hl === idx ? "ub-item active" : (hl >= 0 ? "ub-item dimmed" : "ub-item");
      return `
        <div class="${cls}" data-series-idx="${idx}">
          <div class="ub-head">
            <div class="ub-name-wrap">
              <span class="ub-dot" style="background:${color}"></span>
              <span class="ub-name" title="${escapeHtml(item.key)}">${escapeHtml(item.key)}</span>
              ${multHtml}
            </div>
            <span class="ub-value">${formatBytes(val)}</span>
          </div>
          <div class="ub-bar"><span style="width:${barPct}%;background:${color}"></span></div>
          <div class="ub-meta">${metaParts.map(escapeHtml).join(" · ")}${accentPart}</div>
        </div>
      `;
    }).join("");
  }

  function hideUsageTooltip() {
    if ($usageTooltip) $usageTooltip.style.display = "none";
    if (state.usageHover !== -1) {
      state.usageHover = -1;
      drawUsageChart($usageCanvas, state.usage, -1);
    }
  }

  function handleUsageHover(ev) {
    const layout = state.usageLayout;
    if (!layout || !state.usage.length) return;
    const rect = $usageCanvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const idx = Math.floor((x - layout.pad.l) / layout.slot);
    if (x < layout.pad.l || x > layout.pad.l + layout.chartW ||
        y < layout.pad.t || y > layout.pad.t + layout.chartH ||
        idx < 0 || idx >= layout.count) {
      hideUsageTooltip();
      return;
    }
    if (state.usageHover !== idx) {
      state.usageHover = idx;
      drawUsageChart($usageCanvas, state.usage, idx);
    }
    const p = state.usage[idx];
    const title = p.weekday
      ? `${escapeHtml(p.date)} ${escapeHtml(p.weekday)}`
      : (() => {
          const endHour = `${String((Number(p.label.slice(0, 2)) + 1) % 24).padStart(2, "0")}:00`;
          return `${escapeHtml(p.date)} ${escapeHtml(p.label)} – ${escapeHtml(endHour)}`;
        })();
    const pal = chartPalette();
    const split = (state.usageMeta && state.usageMeta.split) || state.usageSplit;
    const seriesList = state.usageSeries || [];
    const billedMode = state.metric === "billed";
    const segs = Array.isArray(p.segments) ? p.segments : [];
    const segRows = segs
      .map((s, sIdx) => ({ s, sIdx, v: usageMetricTotal(s) }))
      .filter((x) => x.v > 0)
      .sort((a, b) => b.v - a.v)
      .map(({ s, sIdx, v }) => {
        const meta = seriesList[sIdx] || {};
        const color = seriesColor(sIdx, Boolean(meta.is_other), split, pal);
        return `
          <div class="ub-tip-row">
            <span class="ub-tip-name"><span class="ub-dot" style="background:${color}"></span>${escapeHtml(s.key)}</span>
            <b>${formatBytes(v)}</b>
          </div>
        `;
      }).join("");

    const rawTotal = Number(p.total ?? ((p.up || 0) + (p.down || 0))) || 0;
    const billedTotal = Number(p.billed_total ?? rawTotal) || 0;
    const primaryTotal = billedMode ? billedTotal : rawTotal;
    const altRow = Math.abs(billedTotal - rawTotal) > 0
      ? `<div class="ub-tip-row"><span>${billedMode ? "实际合计" : "计费合计"}</span><span>${formatBytes(billedMode ? rawTotal : billedTotal)}</span></div>`
      : "";
    $usageTooltip.innerHTML = `
      <strong>${title}</strong>
      ${segRows ? `${segRows}<div class="ub-tip-sep"></div>` : ""}
      <div class="ub-tip-row"><span>${billedMode ? "计费合计" : "实际合计"}</span><b>${formatBytes(primaryTotal)}</b></div>
      ${altRow}
      <div class="ub-tip-row"><span>连接数</span><span>${Number(p.connections ?? p.active_connections) || 0}</span></div>
    `;
    $usageTooltip.style.display = "block";
    const tipW = $usageTooltip.offsetWidth || 180;
    const tipH = $usageTooltip.offsetHeight || 120;
    const left = Math.max(8, Math.min(rect.width - tipW - 8, x + 14));
    const top = Math.max(8, Math.min(rect.height - tipH - 8, y - 12));
    $usageTooltip.style.left = `${left}px`;
    $usageTooltip.style.top = `${top}px`;
  }

  function updateUsageHeader() {
    const data = state.usageMeta;
    if (!data) return;
    const suffix = state.metric === "billed" ? "（计费）" : "（实际）";
    $("#usageTitle").textContent = (data.title || "流量用量") + suffix;
    const first = state.usage[0];
    const last = state.usage[state.usage.length - 1];
    $("#usageRange").textContent = first && last
      ? (data.bucket === "hour"
          ? `${first.date} ${first.label} – ${last.date} ${last.label}`
          : `${first.date} – ${last.date}`)
      : "";
  }

  async function refreshUsage() {
    try {
      const url = `/api/usage?range=${state.usageRangeMode}&flow=${state.usageFlow}&split=${state.usageSplit}&metric=${state.metric}`;
      const data = await fetchJSON(url);
      state.usageMeta = data;
      state.usage = data.buckets || [];
      state.usageSeries = data.series || [];
      state.usageHover = -1;
      state.usageHighlightSeries = -1;
      drawUsageChart($usageCanvas, state.usage, -1);
      renderUsageBreakdown();
      updateUsageHeader();
    } catch (err) {
      console.error("usage refresh failed", err);
      $("#usageRange").textContent = String(err && err.message ? err.message : err);
      state.usageSeries = [];
      drawUsageChart($usageCanvas, [], -1);
      renderUsageBreakdown();
    }
  }

  function filteredMultipliers() {
    const q = state.multSearch.trim().toLowerCase();
    let rows = state.multipliers || [];
    if (state.multFilter === "non1") {
      rows = rows.filter((r) => r.source === "manual" || Math.abs(Number(r.multiplier) - 1) > 1e-6);
    }
    if (q) {
      rows = rows.filter((r) => {
        const hay = `${r.node || ""} ${r.subscription || ""}`.toLowerCase();
        return hay.includes(q);
      });
    }
    return rows;
  }

  function updateMultiplierFilterCounts() {
    const allItems = state.multipliers || [];
    const total = allItems.length;
    const non1Count = allItems.filter((r) => r.source === "manual" || Math.abs(Number(r.multiplier) - 1) > 1e-6).length;
    const allBtn = document.querySelector('#multFilterTabs button[data-filter="all"]');
    const non1Btn = document.querySelector('#multFilterTabs button[data-filter="non1"]');
    if (allBtn) allBtn.textContent = `全部节点 (${total})`;
    if (non1Btn) non1Btn.textContent = `多倍 / 手动 (${non1Count})`;
  }

  function renderMultipliers() {
    if (!$multList) return;
    updateMultiplierFilterCounts();
    const rows = filteredMultipliers();
    if ($multCount) {
      const total = state.multipliers.length;
      $multCount.textContent = rows.length === total ? String(total) : `${rows.length}/${total}`;
    }
    if (!rows.length) {
      $multList.innerHTML = '<div class="empty">没有匹配的节点</div>';
      return;
    }
    $multList.innerHTML = rows.map((r) => {
      const isManual = r.source === "manual";
      const sourceCls = isManual ? "mult-source manual" : (r.source === "auto" ? "mult-source auto" : "mult-source");
      const highlight = state.multHighlightNode && state.multHighlightNode === r.node ? " highlight" : "";
      const usageHtml = (r.raw_total || r.billed_total)
        ? `<strong>计费 ${formatBytes(r.billed_total)}</strong>实际 ${formatBytes(r.raw_total)}`
        : `<span>暂无历史用量</span>`;
      const autoHint = isManual ? ` · 自动识别 ${formatMultiplier(r.auto_multiplier)}` : "";
      return `
        <div class="mult-row${highlight}" data-node="${escapeHtml(r.node)}" data-mult="${escapeHtml(String(r.multiplier))}">
          <div class="mult-node-main">
            <div class="mult-node-name">
              <span title="${escapeHtml(r.node)}">${escapeHtml(r.node)}</span>
              ${multiplierBadgeHtml(r.multiplier, r.source, { showOne: true })}
            </div>
            <div class="mult-node-sub">
              <span class="pill">${escapeHtml(r.subscription || "未知订阅")}</span>
              <span class="${sourceCls}">${multiplierSourceText(r.source)}</span>
              <span>${escapeHtml(autoHint)}</span>
            </div>
          </div>
          <div class="mult-usage">${usageHtml}</div>
          <div class="mult-editor">
            <input class="mult-input" type="number" step="0.1" min="0" max="1000" value="${escapeHtml(String(r.multiplier))}" aria-label="节点倍率" />
            <button class="btn" type="button" data-action="save-mult" disabled>保存</button>
            ${isManual ? '<button class="btn" type="button" data-action="reset-mult" title="恢复为节点名自动识别">恢复</button>' : ""}
          </div>
        </div>
      `;
    }).join("");
  }

  async function refreshMultipliers(forceRender = false) {
    if (!$multList) return;
    try {
      const data = await fetchJSON("/api/multipliers");
      state.multipliers = data.items || [];
      const editing = !forceRender && $multList.contains(document.activeElement);
      const hasDirty = !forceRender && Boolean($multList.querySelector(".mult-row.dirty"));
      if (editing || hasDirty) {
        updateMultiplierFilterCounts();
        return;
      }
      renderMultipliers();
    } catch (err) {
      $multList.innerHTML = `<div class="empty">${escapeHtml(err.message || err)}</div>`;
    }
  }

  async function saveNodeMultiplier(node, rawVal) {
    const val = Number(rawVal);
    if (!Number.isFinite(val) || val < 0 || val > 1000) {
      showToast("请输入 0 到 1000 之间的有效倍率数字", "error");
      return false;
    }
    await postJSON("/api/multipliers/save", { node, multiplier: val });
    showToast(`已将「${node}」设为 ${formatMultiplier(val)}`, "success");
    await Promise.all([
      refreshMultipliers(true),
      refreshSummary(),
      refreshTops(),
      refreshUsage(),
      refreshConnections(),
    ]);
    return true;
  }

  async function resetNodeMultiplier(node) {
    await postJSON("/api/multipliers/reset", { node });
    showToast(`已恢复「${node}」为自动识别倍率`, "success");
    await Promise.all([
      refreshMultipliers(true),
      refreshSummary(),
      refreshTops(),
      refreshUsage(),
      refreshConnections(),
    ]);
  }

  function normalizeView(raw) {
    const key = String(raw || "").replace(/^#/, "").trim().toLowerCase();
    if (key === "traffic") return "overview";
    return Object.prototype.hasOwnProperty.call(VIEW_TITLES, key) ? key : "overview";
  }

  function switchView(rawView, updateHash = true) {
    const view = normalizeView(rawView);
    state.view = view;
    document.querySelectorAll(".view[data-view]").forEach((el) => {
      el.classList.toggle("active", el.dataset.view === view);
    });
    document.querySelectorAll(".nav-item[data-view]").forEach((item) => {
      item.classList.toggle("active", item.dataset.view === view);
    });
    if ($pageTitle) $pageTitle.textContent = VIEW_TITLES[view] || "总览";

    const isTrafficView = view === "overview" || view === "ranking" || view === "connections";
    if ($metricTabsEl) $metricTabsEl.classList.toggle("hidden", !isTrafficView);
    if ($refreshBtn) $refreshBtn.classList.toggle("hidden", !isTrafficView);
    if ($exportBtn) $exportBtn.classList.toggle("hidden", view !== "ranking");
    if ($topbarLiveSubline && $topbarPageSubline) {
      const staticSub = VIEW_SUBTITLES[view];
      $topbarLiveSubline.classList.toggle("hidden", Boolean(staticSub));
      $topbarPageSubline.classList.toggle("hidden", !staticSub);
      if (staticSub) $topbarPageSubline.textContent = staticSub;
    }

    if (updateHash && window.location.hash !== `#${view}`) {
      history.replaceState(null, "", `#${view}`);
    }
    window.scrollTo({ top: 0, behavior: "instant" });
    if (view === "overview") {
      requestAnimationFrame(() => {
        drawChart($("#liveChart"), state.liveHistory, { upKey: "up_rate", downKey: "down_rate" });
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      });
    } else if (view === "ranking") {
      refreshTops();
    } else if (view === "connections") {
      refreshConnections();
    } else if (view === "multipliers") {
      refreshMultipliers();
    } else if (view === "checkin") {
      refreshCheckinAccounts();
    }
  }

  function focusMultiplierNode(node) {
    if (!node) return;
    state.multFilter = "all";
    state.multSearch = node;
    state.multHighlightNode = node;
    document.querySelectorAll("#multFilterTabs .range-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.filter === "all");
    });
    if ($multSearch) $multSearch.value = node;
    switchView("multipliers");
    renderMultipliers();
    setTimeout(() => {
      const row = $multList && Array.from($multList.querySelectorAll(".mult-row"))
        .find((el) => el.dataset.node === node);
      if (row) {
        row.scrollIntoView({ behavior: "smooth", block: "center" });
        const input = row.querySelector(".mult-input");
        if (input) {
          input.focus();
          input.select();
        }
      }
    }, 120);
  }

  function applyMetric(metric) {
    state.metric = metric === "raw" ? "raw" : "billed";
    localStorage.setItem("cvtm-metric", state.metric);
    document.querySelectorAll("#metricTabs .range-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.metric === state.metric);
    });
    renderSummary();
    renderConnections();
    refreshUsage();
    refreshTops();
  }

  function checkinStatusText(status) {
    return ({
      success: "签到成功",
      already: "今日已签到",
      failed: "签到失败",
      never: "未签到",
      pending: "今日未签到",
    })[status] || "未签到";
  }

  function formatCheckinTime(ts) {
    if (!ts) return "尚未尝试";
    return new Date(Number(ts) * 1000).toLocaleString("zh-CN", {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  }

  function setCheckinAuthMode(mode) {
    state.checkinAuthMode = mode === "password" ? "password" : "session";
    if ($checkinForm) $checkinForm.dataset.authMode = state.checkinAuthMode;
    document.querySelectorAll("#checkinAuthTabs .range-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.authTab === state.checkinAuthMode);
    });
    if ($checkinAuthTip) {
      $checkinAuthTip.textContent = state.checkinAuthMode === "session"
        ? "内置无痕窗口登录，支持验证码与同站多账号"
        : "使用账号密码自动登录并持久化到钥匙串";
    }
  }

  function renderCheckinAccounts() {
    const accounts = state.checkinAccounts || [];
    if ($checkinCount) $checkinCount.textContent = String(accounts.length);
    if (!accounts.length) {
      $checkinList.innerHTML = '<div class="empty">暂无订阅账号，点击右上角「添加订阅」即可配置</div>';
      return;
    }
    $checkinList.innerHTML = accounts.map((a) => {
      const status = a.last_status || "never";
      const authLabel = a.auth_mode === "session" ? "浏览器登录" : "密码";
      return `
        <div class="checkin-row" data-id="${escapeHtml(a.id)}">
          <div>
            <div class="checkin-title">
              ${escapeHtml(a.name || a.provider_name || "订阅账号")}
              <span class="pill">${escapeHtml(a.provider_name || a.provider || "未知")}</span>
              <span class="pill">${authLabel}</span>
              ${a.enabled ? "" : '<span class="pill">已停用</span>'}
            </div>
            <div class="checkin-sub" title="${escapeHtml(a.url || "")}">${escapeHtml(a.username || "—")} · ${escapeHtml(a.url || "—")}</div>
          </div>
          <div class="checkin-state">
            <span class="status ${escapeHtml(status)}">${checkinStatusText(status)}</span>
            <div class="checkin-message" title="${escapeHtml(a.last_message || "")}">${escapeHtml(a.last_message || "尚未签到")}</div>
            <div class="checkin-sub">${a.status_checked_at ? `状态更新 ${formatCheckinTime(a.status_checked_at)}` : formatCheckinTime(a.last_attempt_at)}</div>
          </div>
          <div class="checkin-actions">
            <label class="auto-switch" title="开启或关闭每日自动签到">
              <input type="checkbox" data-action="toggle" ${a.enabled ? "checked" : ""} />
              <span class="switch-track" aria-hidden="true"><span></span></span>
              <span>自动签到</span>
            </label>
            <div class="checkin-action-buttons">
              <button class="btn" type="button" data-action="status">刷新</button>
              <button class="btn" type="button" data-action="run">签到</button>
              <button class="btn" type="button" data-action="edit">编辑</button>
              <button class="btn danger" type="button" data-action="delete">删除</button>
            </div>
          </div>
        </div>
      `;
    }).join("");
  }

  async function refreshCheckinAccounts() {
    try {
      const data = await fetchJSON("/api/checkin/accounts");
      state.checkinAccounts = data.accounts || [];
      renderCheckinAccounts();
      if (!state.checkinStatusLoaded) {
        state.checkinStatusLoaded = true;
        refreshCheckinStatuses();
      }
    } catch (err) {
      $checkinList.innerHTML = `<div class="empty">${escapeHtml(err.message || err)}</div>`;
    }
  }

  async function refreshCheckinStatuses(id, triggerBtn = null) {
    const isRowBtn = Boolean(id && triggerBtn);
    const btn = isRowBtn ? triggerBtn : $("#refreshCheckinBtn");
    if (isRowBtn) {
      btn.disabled = true;
      btn.textContent = "刷新中…";
    } else {
      state.checkinRefreshPending += 1;
      if (btn) {
        btn.disabled = true;
        btn.textContent = "刷新中…";
      }
    }
    try {
      await postJSON("/api/checkin/status", id ? { id } : {}, 30000);
      await refreshCheckinAccounts();
    } catch (err) {
      console.error("check-in status refresh failed", err);
      if (isRowBtn) showToast(err.message || "状态刷新失败", "error");
    } finally {
      if (isRowBtn) {
        btn.disabled = false;
        btn.textContent = "刷新";
      } else {
        state.checkinRefreshPending = Math.max(0, state.checkinRefreshPending - 1);
        if (btn && state.checkinRefreshPending === 0) {
          btn.disabled = false;
          btn.textContent = "刷新状态";
        }
      }
    }
  }

  function openCheckinForm(account) {
    state.editingCheckinId = account ? account.id : null;
    $checkinForm.reset();
    const f = $checkinForm.elements;
    f.id.value = account ? account.id : "";
    f.url.value = account ? account.url || "" : "";
    f.name.value = account ? account.name || "" : "";
    f.username.value = account ? account.username || "" : "";
    f.password.value = "";
    f.enabled.checked = account ? Boolean(account.enabled) : true;
    f.checkin_url.value = account ? account.checkin_url || "" : "";
    if ($checkinFormTitle) {
      $checkinFormTitle.textContent = account ? "编辑订阅账号" : "添加订阅账号";
    }
    const mode = account && account.auth_mode === "password" ? "password" : "session";
    setCheckinAuthMode(mode);
    const advDetails = $("#checkinAdvDetails");
    if (advDetails) advDetails.open = Boolean(account && account.checkin_url);
    $checkinDetectResult.textContent = account ? `已识别：${account.provider_name || account.provider || "未知"}` : "";
    $checkinForm.classList.remove("hidden");
    $checkinForm.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function closeCheckinForm() {
    state.editingCheckinId = null;
    $checkinForm.reset();
    $checkinForm.classList.add("hidden");
    $checkinDetectResult.textContent = "";
    const advDetails = $("#checkinAdvDetails");
    if (advDetails) advDetails.open = false;
  }

  async function detectCheckinSite() {
    const url = $checkinForm.elements.url.value.trim();
    if (!url) {
      $checkinDetectResult.textContent = "请输入订阅网址";
      return;
    }
    $checkinDetectResult.textContent = "正在识别…";
    try {
      const data = await postJSON("/api/checkin/detect", { url });
      const provider = data.provider || {};
      $checkinDetectResult.textContent = `已识别：${provider.name || provider.provider || "未知"} · ${provider.host || ""}`;
      if (!$checkinForm.elements.name.value.trim() && provider.name) {
        $checkinForm.elements.name.value = provider.name;
      }
    } catch (err) {
      $checkinDetectResult.textContent = err.message || String(err);
    }
  }

  async function submitCheckinForm(ev) {
    ev.preventDefault();
    const f = $checkinForm.elements;
    const payload = {
      id: state.editingCheckinId || undefined,
      url: f.url.value.trim(),
      name: f.name.value.trim(),
      username: f.username.value.trim(),
      password: f.password.value,
      enabled: f.enabled.checked,
      checkin_url: f.checkin_url.value.trim(),
    };
    try {
      const saved = await postJSON("/api/checkin/save", payload);
      closeCheckinForm();
      showToast("已保存订阅账号", "success");
      await refreshCheckinAccounts();
      if (saved && saved.account && saved.account.id) {
        refreshCheckinStatuses(saved.account.id);
      }
    } catch (err) {
      $checkinDetectResult.textContent = err.message || String(err);
    }
  }

  async function runCheckinAccount(id, triggerBtn = null) {
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "签到中…";
    }
    try {
      const res = await postJSON("/api/checkin/run", { id });
      await refreshCheckinAccounts();
      const first = res && res.results && res.results[0];
      const r = first && first.result;
      if (r) {
        showToast(r.message || "操作完成", r.ok ? "success" : "error");
      }
    } catch (err) {
      showToast(err.message || String(err), "error");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = "签到";
      }
    }
  }

  async function toggleCheckinAccount(id, enabled, input) {
    input.disabled = true;
    try {
      await postJSON("/api/checkin/toggle", { id, enabled });
      const account = state.checkinAccounts.find((a) => a.id === id);
      if (account) account.enabled = enabled;
      showToast(enabled ? "已启用自动签到" : "已停用自动签到", "info");
    } catch (err) {
      input.checked = !enabled;
      showToast(err.message || String(err), "error");
    } finally {
      input.disabled = false;
      renderCheckinAccounts();
    }
  }

  function requestBrowserLogin() {
    const f = $checkinForm.elements;
    const url = f.url.value.trim();
    if (!url) {
      $checkinDetectResult.textContent = "请输入订阅网址";
      return;
    }
    if (!window.webkit || !window.webkit.messageHandlers || !window.webkit.messageHandlers.openLogin) {
      $checkinDetectResult.textContent = "请在 macOS App 内使用浏览器登录";
      return;
    }
    const requestId = `login-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    state.pendingCheckinLogin = requestId;
    $checkinDetectResult.textContent = "请在登录窗口中完成网页登录";
    window.webkit.messageHandlers.openLogin.postMessage({
      requestId,
      url,
      name: f.name.value.trim(),
      username: f.username.value.trim(),
      id: state.editingCheckinId || "",
      enabled: f.enabled.checked,
      checkin_url: f.checkin_url.value.trim(),
    });
  }

  window.cvtmCheckinLoginResult = function (requestId, rawResult) {
    if (state.pendingCheckinLogin !== requestId) return;
    state.pendingCheckinLogin = null;
    let result = rawResult;
    if (typeof rawResult === "string") {
      try { result = JSON.parse(rawResult); } catch (_) { result = { ok: false, error: rawResult }; }
    }
    if (result && result.ok) {
      closeCheckinForm();
      showToast("浏览器登录信息已保存", "success");
      refreshCheckinAccounts();
      refreshCheckinStatuses();
    } else {
      $checkinDetectResult.textContent = (result && result.error) || "浏览器登录失败";
    }
  };

  async function runAllCheckins() {
    const btn = $("#runAllCheckinBtn");
    btn.disabled = true;
    btn.textContent = "签到中…";
    try {
      const res = await postJSON("/api/checkin/run", {});
      await refreshCheckinAccounts();
      const count = (res && res.results && res.results.length) || 0;
      showToast(count ? `已完成 ${count} 个账号签到检查` : "没有需要签到的已启用账号", "success");
    } catch (err) {
      showToast(err.message || String(err), "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "全部签到";
    }
  }

  function bindEvents() {
    if ($themeToggle) {
      const currentTheme = document.documentElement.dataset.theme || "light";
      $themeToggle.title = currentTheme === "dark" ? "切换为浅色模式" : "切换为深色模式";
      $themeToggle.addEventListener("click", () => {
        const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
        applyTheme(next);
      });
    }
    $("#refreshBtn").addEventListener("click", () => {
      refreshAll(true);
      showToast("数据已刷新", "info");
    });
    $("#exportBtn").addEventListener("click", () => {
      window.location.href = `/api/export?dimension=${encodeURIComponent(state.topDim)}&hours=${encodeURIComponent(state.topHours)}&flow=${encodeURIComponent(state.topFlow)}&metric=${encodeURIComponent(state.metric)}`;
    });

    const $overviewConnCard = $("#overviewConnCard");
    if ($overviewConnCard) {
      $overviewConnCard.addEventListener("click", () => switchView("connections"));
      $overviewConnCard.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          switchView("connections");
        }
      });
    }

    const $metricTabs = $("#metricTabs");
    if ($metricTabs) {
      document.querySelectorAll("#metricTabs .range-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.metric === state.metric);
      });
      $metricTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-metric]");
        if (!btn || btn.dataset.metric === state.metric) return;
        applyMetric(btn.dataset.metric);
      });
    }

    const $topHoursTabs = $("#topHoursTabs");
    if ($topHoursTabs) {
      if (!Object.prototype.hasOwnProperty.call(TOP_HOUR_TITLES, String(state.topHours))) {
        state.topHours = "24";
      }
      document.querySelectorAll("#topHoursTabs .range-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.hours === String(state.topHours));
      });
      $topHoursTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-hours]");
        if (!btn || btn.dataset.hours === String(state.topHours)) return;
        state.topHours = btn.dataset.hours;
        localStorage.setItem("cvtm-top-hours", state.topHours);
        document.querySelectorAll("#topHoursTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
        refreshTops();
      });
    }

    $("#topTabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-dim]");
      if (!btn) return;
      state.topDim = btn.dataset.dim;
      document.querySelectorAll("#topTabs .tab").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.topDim === "route" && state.topFlow === "proxy") {
        state.topFlow = "all";
        document.querySelectorAll("#topFlowTabs .range-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.flow === "all");
        });
        refreshTops();
        return;
      }
      renderTop();
    });
    $topList.addEventListener("click", (ev) => {
      const badge = ev.target.closest("[data-edit-node]");
      if (!badge) return;
      focusMultiplierNode(badge.dataset.editNode);
    });

    const $usageTabs = $("#usageTabs");
    if ($usageTabs) {
      if (!["today", "24h", "7d", "30d"].includes(state.usageRangeMode)) {
        state.usageRangeMode = "24h";
      }
      document.querySelectorAll("#usageTabs .range-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.range === state.usageRangeMode);
      });
      $usageTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-range]");
        if (!btn || btn.dataset.range === state.usageRangeMode) return;
        state.usageRangeMode = btn.dataset.range;
        localStorage.setItem("cvtm-usage-range", state.usageRangeMode);
        document.querySelectorAll("#usageTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
        refreshUsage();
      });
    }
    $("#usageFlowTabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-flow]");
      if (!btn || btn.dataset.flow === state.usageFlow) return;
      state.usageFlow = btn.dataset.flow;
      document.querySelectorAll("#usageFlowTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
      refreshUsage();
    });
    const $usageSplitTabs = $("#usageSplitTabs");
    if ($usageSplitTabs) {
      if (!["app", "node", "subscription", "domain", "direction"].includes(state.usageSplit)) {
        state.usageSplit = "app";
      }
      document.querySelectorAll("#usageSplitTabs .range-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.split === state.usageSplit);
      });
      $usageSplitTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-split]");
        if (!btn || btn.dataset.split === state.usageSplit) return;
        state.usageSplit = btn.dataset.split;
        localStorage.setItem("cvtm-usage-split", state.usageSplit);
        document.querySelectorAll("#usageSplitTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
        refreshUsage();
      });
    }
    const $usageChartTypeTabs = $("#usageChartTypeTabs");
    if ($usageChartTypeTabs) {
      document.querySelectorAll("#usageChartTypeTabs .range-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.type === state.usageChartType);
      });
      $usageChartTypeTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-type]");
        if (!btn || btn.dataset.type === state.usageChartType) return;
        state.usageChartType = btn.dataset.type;
        localStorage.setItem("cvtm-usage-chart-type", state.usageChartType);
        document.querySelectorAll("#usageChartTypeTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      });
    }
    if ($usageBreakdown) {
      $usageBreakdown.addEventListener("mouseover", (ev) => {
        const row = ev.target.closest(".ub-item[data-series-idx]");
        const idx = row ? Number(row.dataset.seriesIdx) : -1;
        if (idx === state.usageHighlightSeries) return;
        state.usageHighlightSeries = idx;
        renderUsageBreakdown();
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      });
      $usageBreakdown.addEventListener("mouseleave", () => {
        if (state.usageHighlightSeries === -1) return;
        state.usageHighlightSeries = -1;
        renderUsageBreakdown();
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      });
      $usageBreakdown.addEventListener("click", (ev) => {
        const badge = ev.target.closest("[data-edit-node]");
        if (!badge) return;
        focusMultiplierNode(badge.dataset.editNode);
      });
    }

    $("#topFlowTabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-flow]");
      if (!btn || btn.dataset.flow === state.topFlow) return;
      state.topFlow = btn.dataset.flow;
      document.querySelectorAll("#topFlowTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
      refreshTops();
    });
    $("#connFlowTabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-flow]");
      if (!btn || btn.dataset.flow === state.connFlow) return;
      state.connFlow = btn.dataset.flow;
      document.querySelectorAll("#connFlowTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderConnections();
    });
    if ($pauseConnBtn) {
      $pauseConnBtn.addEventListener("click", () => {
        state.connPaused = !state.connPaused;
        $pauseConnBtn.textContent = state.connPaused ? "已暂停 · 继续" : "暂停";
        $pauseConnBtn.classList.toggle("active-toggle", state.connPaused);
        if (!state.connPaused) refreshConnections(true);
      });
    }

    $connBody.addEventListener("click", (ev) => {
      const tr = ev.target.closest("tr[data-id]");
      if (!tr) return;
      const id = tr.dataset.id;
      state.selectedId = state.selectedId === id ? null : id;
      renderConnections();
    });
    $detail.addEventListener("click", (ev) => {
      const target = ev.target.closest("[data-copy]");
      if (!target) return;
      copyText(target.dataset.copy);
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && state.view === "connections" && state.selectedId) {
        state.selectedId = null;
        renderConnections();
      }
    });

    const $multFilterTabs = $("#multFilterTabs");
    if ($multFilterTabs) {
      $multFilterTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-filter]");
        if (!btn || btn.dataset.filter === state.multFilter) return;
        state.multFilter = btn.dataset.filter;
        state.multHighlightNode = "";
        document.querySelectorAll("#multFilterTabs .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderMultipliers();
      });
    }
    if ($multSearch) {
      $multSearch.addEventListener("input", () => {
        state.multSearch = $multSearch.value;
        state.multHighlightNode = "";
        renderMultipliers();
      });
    }
    const $refreshMultBtn = $("#refreshMultBtn");
    if ($refreshMultBtn) $refreshMultBtn.addEventListener("click", () => refreshMultipliers(true));
    const $addMultBtn = $("#addMultBtn");
    if ($addMultBtn && $multCustomForm) {
      $addMultBtn.addEventListener("click", () => {
        $multCustomForm.classList.toggle("hidden");
        if (!$multCustomForm.classList.contains("hidden")) {
          $multCustomForm.elements.node.focus();
        }
      });
    }
    const $cancelMultCustomBtn = $("#cancelMultCustomBtn");
    if ($cancelMultCustomBtn && $multCustomForm) {
      $cancelMultCustomBtn.addEventListener("click", () => {
        $multCustomForm.reset();
        $multCustomForm.classList.add("hidden");
        if ($multCustomMsg) $multCustomMsg.textContent = "";
      });
    }
    if ($multCustomForm) {
      $multCustomForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const node = $multCustomForm.elements.node.value.trim();
        const rawVal = $multCustomForm.elements.multiplier.value;
        if (!node) {
          if ($multCustomMsg) $multCustomMsg.textContent = "请输入节点名称";
          return;
        }
        try {
          if ($multCustomMsg) $multCustomMsg.textContent = "保存中…";
          const ok = await saveNodeMultiplier(node, rawVal);
          if (ok) {
            $multCustomForm.reset();
            $multCustomForm.classList.add("hidden");
            if ($multCustomMsg) $multCustomMsg.textContent = "";
          }
        } catch (err) {
          if ($multCustomMsg) $multCustomMsg.textContent = err.message || String(err);
        }
      });
    }
    if ($multList) {
      $multList.addEventListener("input", (ev) => {
        const input = ev.target.closest(".mult-input");
        if (!input) return;
        const row = input.closest(".mult-row");
        if (!row) return;
        const saveBtn = row.querySelector('button[data-action="save-mult"]');
        if (!saveBtn) return;
        const orig = Number(row.dataset.mult);
        const curr = Number(input.value);
        const dirty = input.value.trim() !== "" && Number.isFinite(curr) && Math.abs(curr - orig) > 1e-6;
        row.classList.toggle("dirty", dirty);
        saveBtn.disabled = !dirty;
        saveBtn.classList.toggle("primary", dirty);
        saveBtn.textContent = dirty ? "保存修改" : "保存";
      });
      $multList.addEventListener("click", async (ev) => {
        const btn = ev.target.closest("button[data-action]");
        if (!btn) return;
        const row = btn.closest(".mult-row");
        if (!row) return;
        const node = row.dataset.node;
        const old = btn.textContent;
        btn.disabled = true;
        try {
          if (btn.dataset.action === "save-mult") {
            const input = row.querySelector(".mult-input");
            btn.textContent = "保存中…";
            await saveNodeMultiplier(node, input ? input.value : "");
          } else if (btn.dataset.action === "reset-mult") {
            btn.textContent = "恢复中…";
            await resetNodeMultiplier(node);
          }
        } catch (err) {
          showToast(err.message || String(err), "error");
        } finally {
          btn.disabled = false;
          btn.textContent = old;
        }
      });
      $multList.addEventListener("keydown", (ev) => {
        if (ev.key !== "Enter") return;
        const input = ev.target.closest(".mult-input");
        if (!input) return;
        ev.preventDefault();
        const row = input.closest(".mult-row");
        const saveBtn = row && row.querySelector('button[data-action="save-mult"]');
        if (saveBtn && !saveBtn.disabled) saveBtn.click();
      });
    }

    $("#addCheckinBtn").addEventListener("click", () => openCheckinForm(null));
    $("#cancelCheckinBtn").addEventListener("click", closeCheckinForm);
    const $closeCheckinFormBtn = $("#closeCheckinFormBtn");
    if ($closeCheckinFormBtn) $closeCheckinFormBtn.addEventListener("click", closeCheckinForm);
    const $checkinAuthTabs = $("#checkinAuthTabs");
    if ($checkinAuthTabs) {
      $checkinAuthTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-auth-tab]");
        if (!btn) return;
        setCheckinAuthMode(btn.dataset.authTab);
      });
    }
    $("#detectCheckinBtn").addEventListener("click", detectCheckinSite);
    $("#browserLoginBtn").addEventListener("click", requestBrowserLogin);
    $checkinForm.addEventListener("submit", submitCheckinForm);
    $("#runAllCheckinBtn").addEventListener("click", runAllCheckins);
    $("#refreshCheckinBtn").addEventListener("click", () => refreshCheckinStatuses());
    $checkinList.addEventListener("change", async (ev) => {
      const input = ev.target.closest('input[data-action="toggle"]');
      if (!input) return;
      const row = input.closest(".checkin-row");
      if (!row) return;
      await toggleCheckinAccount(row.dataset.id, input.checked, input);
    });
    $checkinList.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button[data-action]");
      if (!btn) return;
      const row = btn.closest(".checkin-row");
      if (!row) return;
      const id = row.dataset.id;
      const account = state.checkinAccounts.find((a) => a.id === id);
      if (!account) return;
      if (btn.dataset.action === "run") {
        await runCheckinAccount(id, btn);
      } else if (btn.dataset.action === "status") {
        await refreshCheckinStatuses(id, btn);
      } else if (btn.dataset.action === "edit") {
        openCheckinForm(account);
      } else if (btn.dataset.action === "delete") {
        if (btn.dataset.confirming !== "1") {
          btn.dataset.confirming = "1";
          btn.textContent = "确认删除";
          btn.classList.remove("danger");
          btn.classList.add("danger-solid");
          setTimeout(() => {
            if (btn.isConnected && btn.dataset.confirming === "1") {
              btn.dataset.confirming = "";
              btn.textContent = "删除";
              btn.classList.remove("danger-solid");
              btn.classList.add("danger");
            }
          }, 3500);
          return;
        }
        btn.disabled = true;
        btn.textContent = "删除中…";
        try {
          await postJSON("/api/checkin/delete", { id });
          showToast(`已删除「${account.name || account.username || "订阅账号"}」`, "success");
          await refreshCheckinAccounts();
        } catch (err) {
          showToast(err.message || String(err), "error");
          btn.disabled = false;
          btn.dataset.confirming = "";
          btn.textContent = "删除";
          btn.classList.remove("danger-solid");
          btn.classList.add("danger");
        }
      }
    });

    $search.addEventListener("input", () => {
      state.search = $search.value;
      renderConnections();
    });
    $sort.addEventListener("change", () => {
      state.sortKey = $sort.value;
      renderConnections();
    });
    $("#closeDetail").addEventListener("click", () => {
      state.selectedId = null;
      renderConnections();
    });
    if ($usageCanvas) {
      $usageCanvas.addEventListener("mousemove", handleUsageHover);
      $usageCanvas.addEventListener("mouseleave", hideUsageTooltip);
    }
    let resizeTimer = null;
    const redrawCharts = () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        drawChart($("#liveChart"), state.liveHistory, { upKey: "up_rate", downKey: "down_rate" });
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      }, 120);
    };
    const setSidebarCollapsed = (collapsed) => {
      const flag = Boolean(collapsed);
      document.documentElement.dataset.sidebar = flag ? "collapsed" : "open";
      localStorage.setItem("cvtm-sidebar", flag ? "collapsed" : "open");
      if ($sidebarToggleBtn) {
        $sidebarToggleBtn.title = flag ? "显示侧边栏 (⌘\\)" : "隐藏侧边栏 (⌘\\)";
        $sidebarToggleBtn.classList.toggle("active-toggle", flag);
      }
      requestAnimationFrame(() => {
        drawChart($("#liveChart"), state.liveHistory, { upKey: "up_rate", downKey: "down_rate" });
        drawUsageChart($usageCanvas, state.usage, state.usageHover);
      });
      setTimeout(redrawCharts, 210);
    };
    window.cvtmToggleSidebar = () => {
      setSidebarCollapsed(document.documentElement.dataset.sidebar !== "collapsed");
    };
    if ($sidebarToggleBtn) {
      setSidebarCollapsed(document.documentElement.dataset.sidebar === "collapsed");
      $sidebarToggleBtn.addEventListener("click", window.cvtmToggleSidebar);
    }
    const winCtrl = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.windowControl;
    const topbar = $(".topbar");
    if (winCtrl && topbar) {
      const interactiveSelector = "button, a, input, select, textarea, label, [role='button']";
      topbar.addEventListener("mousedown", (ev) => {
        if (ev.button !== 0 || ev.detail >= 2) return;
        if (ev.target && ev.target.closest(interactiveSelector)) return;
        ev.preventDefault();
        winCtrl.postMessage({ action: "drag" });
      });
      topbar.addEventListener("dblclick", (ev) => {
        if (ev.target && ev.target.closest(interactiveSelector)) return;
        winCtrl.postMessage({ action: "zoom" });
      });
    }
    document.addEventListener("keydown", (ev) => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key === "\\") {
        ev.preventDefault();
        window.cvtmToggleSidebar();
      }
    });
    window.addEventListener("resize", redrawCharts);
    if (typeof ResizeObserver !== "undefined" && $usageCanvas && $usageCanvas.parentElement) {
      new ResizeObserver(redrawCharts).observe($usageCanvas.parentElement);
    }

    document.querySelectorAll(".nav-item[data-view]").forEach((item) => {
      item.addEventListener("click", (ev) => {
        ev.preventDefault();
        switchView(item.dataset.view);
      });
    });
    const brand = $(".sidebar-brand");
    if (brand) {
      brand.addEventListener("click", (ev) => {
        ev.preventDefault();
        switchView("overview");
      });
    }
    window.addEventListener("hashchange", () => {
      switchView(window.location.hash, false);
    });
    switchView(window.location.hash || "overview", false);
  }

  async function loadConfig() {
    try {
      const c = await fetchJSON("/api/config");
      $("#dbText").textContent = `DB: ${c.db}`;
    } catch (_) {}
  }

  function refreshAll(force = false) {
    refreshSummary();
    refreshConnections(force);
    refreshTops();
    refreshLiveHistory();
    refreshUsage();
    refreshMultipliers(force);
    refreshCheckinAccounts();
  }

  bindEvents();
  loadConfig();
  refreshAll();

  setInterval(refreshSummary, 1000);
  setInterval(refreshConnections, 2000);
  setInterval(refreshLiveHistory, 3000);
  setInterval(refreshTops, 8000);
  setInterval(refreshUsage, 15000);
  setInterval(refreshMultipliers, 30000);
  setInterval(refreshCheckinAccounts, 30000);
})();
