/* ==========================================================================
   Werkatos PC Inspector — dashboard application
   Every value on screen comes from the local API. Where the backend reports
   "not supported", the UI says so; it never fills the gap with a placeholder
   number.
   ========================================================================== */
(function () {
  "use strict";

  const { icon, MODULE_ICONS, STATUS_ICONS, VERDICT_ICONS } = window.WerkatosIcons;
  const API = "/api/v1";

  const NAV = [
    { section: "Monitor" },
    { id: "overview", label: "Overview", icon: "overview" },
    { id: "hardware", label: "Hardware", icon: "hardware" },
    { id: "monitoring", label: "Monitoring", icon: "monitoring" },
    { section: "Diagnose" },
    { id: "advisor", label: "Advisor", icon: "activity" },
    { id: "diagnostics", label: "Diagnostics", icon: "tests" },
    { id: "tests", label: "Tests & Reports", icon: "reports" },
    { section: "System" },
    { id: "packages", label: "Packages", icon: "packages" },
    { id: "update", label: "Update Center", icon: "update" },
    { id: "recovery", label: "Recovery", icon: "recovery" },
    { id: "settings", label: "Settings", icon: "settings" },
  ];

  const TITLES = {
    overview: ["Overview", "Hardware intelligence & diagnostics"],
    hardware: ["Hardware", "Detected components and provenance"],
    monitoring: ["Monitoring", "Sensor history, live readings and audit trail"],
    advisor: ["Advisor", "Recommendations, evidence and what changed"],
    diagnostics: ["Diagnostics Center", "Run evidence-based tests per component"],
    tests: ["Tests & Reports", "Every run, its evidence and its fingerprint"],
    packages: ["Packages", "Open-source diagnostic tools and licenses"],
    update: ["Update Center", "Signed updates, online or from USB"],
    recovery: ["Recovery Center", "Maintenance and rescue operations"],
    settings: ["Settings", "Runtime, security model and versions"],
  };

  const state = {
    route: "overview",
    overview: null,
    verdict: null,
    alerts: [],
    processes: [],
    modules: [],
    advice: null,
    changes: null,
    pcie: null,
    power: null,
    tests: [],
    reports: [],
    packages: null,
    audit: [],
    history: [],
    activeTest: null,
    filter: "",
    openRuns: new Set(),
    series: { cpu: [], mem: [], temp: [], net: [] },
    online: false,
    es: null,
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const view = $("#view");

  /* ----------------------------------------------------------- utilities */
  function esc(value) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function fmtBytes(bytes, decimals) {
    if (bytes === null || bytes === undefined || isNaN(bytes)) return "—";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let value = Number(bytes);
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return value.toFixed(decimals === undefined ? (index >= 3 ? 2 : 1) : decimals) + " " + units[index];
  }

  function fmtRate(bps) {
    if (bps === null || bps === undefined) return "—";
    return fmtBytes(bps, 2) + "/s";
  }

  function fmtNumber(value, digits) {
    if (value === null || value === undefined) return "—";
    return Number(value).toFixed(digits === undefined ? 1 : digits).replace(/\.0+$/, "");
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    const date = new Date(iso);
    if (isNaN(date.getTime())) return iso;
    return date.toLocaleString(undefined, {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    });
  }

  function relTime(iso) {
    if (!iso) return "—";
    const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
    if (isNaN(seconds)) return "—";
    if (seconds < 60) return "just now";
    if (seconds < 3600) return Math.round(seconds / 60) + "m ago";
    if (seconds < 86400) return Math.round(seconds / 3600) + "h ago";
    return Math.round(seconds / 86400) + "d ago";
  }

  function fmtUptime(seconds) {
    if (!seconds && seconds !== 0) return "—";
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (days) return days + "d " + hours + "h";
    if (hours) return hours + "h " + minutes + "m";
    return minutes + "m";
  }

  async function api(path, options) {
    const response = await fetch(API + path, Object.assign({ headers: { Accept: "application/json" } }, options || {}));
    const text = await response.text();
    let payload = null;
    if (text) {
      try { payload = JSON.parse(text); } catch (error) { payload = null; }
    }
    if (!response.ok) {
      const message = (payload && payload.error && payload.error.message) || ("HTTP " + response.status);
      const failure = new Error(message);
      failure.payload = payload;
      throw failure;
    }
    return payload;
  }

  function toast(tone, title, message) {
    const stack = $("#toasts");
    const node = document.createElement("div");
    node.className = "toast";
    node.dataset.tone = tone;
    const map = { ok: "check-circle", warn: "alert-triangle", error: "x-circle", info: "info" };
    node.innerHTML = icon(map[tone] || "info") + "<div><strong>" + esc(title) + "</strong><p>" + esc(message) + "</p></div>";
    stack.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      node.style.transform = "translateY(8px)";
      node.style.transition = "opacity 200ms, transform 200ms";
      setTimeout(() => node.remove(), 220);
    }, 5200);
  }

  function badge(status, label) {
    const text = label || {
      ok: "OK", attention: "Attention", fail: "Fail",
      not_supported: "Not Supported", not_tested: "Not Tested",
      live: "Live",
    }[status] || status;
    return '<span class="badge" data-status="' + esc(status) + '">' +
      icon(STATUS_ICONS[status] || "dot") + esc(text) + "</span>";
  }

  function verdictBadge(verdict) {
    const mapping = { PASS: "ok", WARNING: "attention", FAIL: "fail" };
    const tone = mapping[verdict] || "not_supported";
    const label = { PASS: "PASS", WARNING: "WARNING", FAIL: "FAIL", NOT_SUPPORTED: "NOT SUPPORTED", NOT_TESTED: "NOT TESTED" }[verdict] || verdict;
    return badge(tone, label);
  }

  function chip(label, value, unit) {
    if (value === null || value === undefined || value === "") return "";
    return '<span class="chip">' + esc(label) + ' <b>' + esc(value) + (unit ? esc(unit) : "") + "</b></span>";
  }

  function sectionHead(title, hint, right) {
    return '<div class="section-head"><h2>' + esc(title) + "</h2>" +
      (hint ? '<span class="hint">' + esc(hint) + "</span>" : "") +
      (right ? '<span class="spacer"></span>' + right : "") + "</div>";
  }

  function sparkline(values, tone) {
    const width = 240;
    const height = 40;
    const points = values.filter((v) => v !== null && v !== undefined && !isNaN(v));
    if (points.length < 2) {
      return '<div class="kpi-spark"><svg class="sparkline" viewBox="0 0 ' + width + " " + height + '" preserveAspectRatio="none">' +
        '<line x1="0" y1="' + (height - 4) + '" x2="' + width + '" y2="' + (height - 4) +
        '" stroke="rgba(120,152,205,0.25)" stroke-width="1" stroke-dasharray="3 4"/></svg></div>';
    }
    const max = Math.max.apply(null, points);
    const min = Math.min.apply(null, points);
    const span = max - min || 1;
    const step = width / (points.length - 1);
    const coords = points.map((value, index) => {
      const x = index * step;
      const y = height - 3 - ((value - min) / span) * (height - 10);
      return x.toFixed(1) + "," + y.toFixed(1);
    });
    const line = "M" + coords.join(" L");
    const area = line + " L" + width + "," + height + " L0," + height + " Z";
    const stroke = tone === "warn" ? "#f59e0b" : tone === "danger" ? "#ef4444" : "#38bdf8";
    return '<div class="kpi-spark"><svg class="sparkline" viewBox="0 0 ' + width + " " + height + '" preserveAspectRatio="none">' +
      '<defs><linearGradient id="sparkGradient" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + stroke + '" stop-opacity="0.35"/>' +
      '<stop offset="100%" stop-color="' + stroke + '" stop-opacity="0"/></linearGradient></defs>' +
      '<path class="spark-area" d="' + area + '"/>' +
      '<path class="spark-path" d="' + line + '" style="stroke:' + stroke + '"/></svg></div>';
  }

  function meter(percent, tone) {
    const width = Math.max(0, Math.min(100, Number(percent) || 0));
    return '<div class="meter"><div class="meter-fill" data-tone="' +
      (tone || (width >= 92 ? "danger" : width >= 80 ? "warn" : "")) + '" style="width:' + width.toFixed(1) + '%"></div></div>';
  }

  function empty(iconName, title, message) {
    return '<div class="empty">' + icon(iconName) + "<strong>" + esc(title) + "</strong><p>" + esc(message) + "</p></div>";
  }

  function pushSeries(key, value, limit) {
    if (value === null || value === undefined || isNaN(value)) return;
    const series = state.series[key];
    series.push(Number(value));
    while (series.length > (limit || 40)) series.shift();
  }

  /* --------------------------------------------------------------- router */
  function buildNav() {
    const nav = $("#nav");
    nav.innerHTML = NAV.map((entry) => {
      if (entry.section) return '<div class="nav-section">' + esc(entry.section) + "</div>";
      const count = entry.id === "tests" && state.tests.length ? state.tests.length : "";
      return '<button class="nav-item" data-route="' + entry.id + '"' +
        (state.route === entry.id ? ' aria-current="page"' : "") + ">" +
        '<span class="nav-icon">' + icon(entry.icon) + "</span>" +
        "<span>" + esc(entry.label) + "</span>" +
        (count ? '<span class="nav-count">' + count + "</span>" : "") + "</button>";
    }).join("");
  }

  function setRoute(route, options) {
    if (!TITLES[route]) route = "overview";
    state.route = route;
    const [title, subtitle] = TITLES[route];
    $("#breadcrumb").textContent = title;
    $("#topbar-sub").textContent = subtitle;
    buildNav();
    if ($("#sidebar").dataset.open === "true") $("#sidebar").dataset.open = "false";
    render(options);
    if (location.hash !== "#" + route) history.replaceState(null, "", "#" + route);
  }

  /* ------------------------------------------------------------- overview */
  async function loadOverview() {
    const [overview, verdict, alerts, processes] = await Promise.all([
      api("/system/overview"),
      api("/health/verdict"),
      api("/alerts").catch(() => ({ alerts: [] })),
      api("/system/processes").catch(() => ({ processes: [] })),
    ]);
    state.overview = overview;
    state.verdict = verdict;
    state.alerts = alerts.alerts || [];
    state.processes = processes.processes || [];

    const cpu = overview.cpu || {};
    const memory = overview.memory || {};
    const sensors = overview.sensors || {};
    const rates = overview.network_rates || {};
    pushSeries("cpu", cpu.usage_percent);
    pushSeries("mem", memory.usage_percent);
    pushSeries("temp", sensors.hottest_celsius);
    pushSeries("net", rates.rx_bps ? rates.rx_bps / 1024 : null);
  }

  function renderOverview() {
    const overview = state.overview;
    const verdict = state.verdict;
    if (!overview || !verdict) {
      return skeleton();
    }

    const cpu = overview.cpu || {};
    const memory = overview.memory || {};
    const sensors = overview.sensors || {};
    const rates = overview.network_rates || {};
    const system = overview.system || {};
    const battery = overview.battery || {};
    const storage = overview.storage || {};

    return verdictBanner(verdict) + kpiStrip(cpu, memory, sensors, rates, system) +
      '<div class="columns">' +
        '<div class="stack">' + healthSection(verdict) + "</div>" +
        '<div class="stack">' + networkCard(rates, overview.network) + storageCard(storage) +
          batteryCard(battery) + alertsCard() + recentTestsCard() + processesCard() + "</div>" +
      "</div>";
  }

  function verdictBanner(verdict) {
    const percent = Number(verdict.coverage_percent) || 0;
    const circumference = 2 * Math.PI * 54;
    const offset = circumference * (1 - percent / 100);
    const counts = verdict.counts || {};
    const missing = (verdict.components || []).filter((c) => c.status === "not_tested");

    return '<section class="verdict" data-state="' + esc(verdict.state) + '">' +
      '<div class="verdict-main">' +
        '<div class="verdict-eyebrow">' + icon("shield-check") + "System health verdict</div>" +
        '<div class="verdict-headline">' +
          '<span class="verdict-icon" data-state="' + esc(verdict.state) + '">' + icon(VERDICT_ICONS[verdict.state] || "info") + "</span>" +
          "<span>" + esc(verdict.headline) + "</span>" +
        "</div>" +
        '<p class="verdict-detail">' + esc(verdict.detail) + "</p>" +
        (verdict.next_action
          ? '<p class="verdict-next">' + icon("info") + esc(verdict.next_action) + "</p>"
          : "") +
        '<div class="verdict-counts">' +
          chip("Verified", counts.ok || 0) + chip("Attention", counts.attention || 0) +
          chip("Failed", counts.fail || 0) + chip("Untested", counts.not_tested || 0) +
          chip("Not supported", counts.not_supported || 0) +
        "</div>" +
        '<div class="verdict-actions">' +
          (missing.length
            ? '<button class="btn btn-primary" id="btn-run-missing">' + icon("play") + "Run full diagnostic (" + missing.length + " left)</button>"
            : '<button class="btn btn-ghost" id="btn-run-all">' + icon("play") + "Re-run full diagnostic</button>") +
          '<button class="btn btn-ghost" id="btn-download-report">' + icon("download") + "Download health report</button>" +
        "</div>" +
      "</div>" +
      '<div class="verdict-gauge">' +
        '<div class="gauge"><svg viewBox="0 0 120 120">' +
          '<defs><linearGradient id="gaugeGradient" x1="0" y1="0" x2="1" y2="1">' +
          '<stop offset="0%" stop-color="#38bdf8"/><stop offset="100%" stop-color="#22d3ee"/></linearGradient></defs>' +
          '<circle class="gauge-track" cx="60" cy="60" r="54"/>' +
          '<circle class="gauge-value" cx="60" cy="60" r="54" stroke-dasharray="' + circumference.toFixed(1) +
            '" stroke-dashoffset="' + offset.toFixed(1) + '"/>' +
        "</svg><div class=\"gauge-label\"><div><strong>" + Math.round(percent) + "%</strong><span>verified</span></div></div></div>" +
        '<div class="gauge-caption">' + (verdict.verified_count || 0) + " of " + (verdict.testable_count || 0) +
          " testable components have real test evidence</div>" +
      "</div>" +
    "</section>";
  }

  function kpiStrip(cpu, memory, sensors, rates, system) {
    const cpuPercent = cpu.usage_percent;
    const perCore = cpu.per_core_percent || [];
    const cores = perCore.length
      ? '<div class="core-bars">' + perCore.map((value) =>
          '<span class="core-bar" style="height:' + Math.max(6, Math.min(100, value)) + '%" title="' + fmtNumber(value) + '%"></span>'
        ).join("") + "</div>"
      : "";

    const memPercent = memory.usage_percent;
    const temp = sensors.hottest_celsius;

    return '<div class="kpi-strip">' +
      '<div class="kpi">' +
        '<div class="kpi-head"><span class="kpi-icon" data-tone="cpu">' + icon("cpu") + "</span>" +
          '<span class="kpi-title">CPU load</span><span class="kpi-badge">' + badge("live") + "</span></div>" +
        '<div class="kpi-value"><strong id="kpi-cpu">' + (cpuPercent === null ? "—" : fmtNumber(cpuPercent)) + "</strong><span>%</span></div>" +
        meter(cpuPercent) + cores +
        '<div class="kpi-foot" id="kpi-cpu-foot">' + esc(cpu.model || "CPU not reported") +
          (cpu.current_mhz ? " · " + fmtNumber(cpu.current_mhz, 0) + " MHz" : "") + "</div>" +
        sparkline(state.series.cpu) +
      "</div>" +
      '<div class="kpi">' +
        '<div class="kpi-head"><span class="kpi-icon" data-tone="mem">' + icon("memory") + "</span>" +
          '<span class="kpi-title">Memory</span></div>' +
        '<div class="kpi-value"><strong id="kpi-mem">' + (memPercent === null ? "—" : fmtNumber(memPercent)) + "</strong><span>% used</span></div>" +
        meter(memPercent) +
        '<div class="kpi-foot" id="kpi-mem-foot">' + fmtBytes(memory.used_bytes) + " of " + fmtBytes(memory.total_bytes) + "</div>" +
        sparkline(state.series.mem) +
      "</div>" +
      '<div class="kpi">' +
        '<div class="kpi-head"><span class="kpi-icon" data-tone="temp">' + icon("cooling") + "</span>" +
          '<span class="kpi-title">Temperature</span></div>' +
        '<div class="kpi-value"><strong id="kpi-temp">' + (temp === null || temp === undefined ? "—" : fmtNumber(temp)) + "</strong><span>°C</span></div>" +
        meter(temp === null ? 0 : Math.min(100, (temp / 100) * 100),
              temp >= 90 ? "danger" : temp >= 80 ? "warn" : "") +
        '<div class="kpi-foot" id="kpi-temp-foot">' +
          (sensors.supported ? esc(sensors.hottest_label || "hottest sensor") : "No sensor exposed by this machine") + "</div>" +
        sparkline(state.series.temp, temp >= 90 ? "danger" : "") +
      "</div>" +
      '<div class="kpi">' +
        '<div class="kpi-head"><span class="kpi-icon" data-tone="net">' + icon("network") + "</span>" +
          '<span class="kpi-title">Network</span></div>' +
        '<div class="kpi-value"><strong id="kpi-net">' + (rates.rx_bps === null || rates.rx_bps === undefined ? "—" : fmtBytes(rates.rx_bps / 1024, 1)) + "</strong><span id=\"kpi-net-unit\">KB/s</span></div>" +
        '<div class="kpi-foot" id="kpi-net-foot">' + (rates.tx_bps === null || rates.tx_bps === undefined ? "measuring…" : "↑ " + fmtRate(rates.tx_bps)) + "</div>" +
        sparkline(state.series.net) +
        '<div class="kpi-foot">' + esc(system.os_name || "") .slice(0, 44) + "</div>" +
      "</div>" +
    "</div>";
  }

  function healthSection(verdict) {
    const components = (verdict.components || []).filter((component) => {
      if (!state.filter) return true;
      const haystack = (component.component + " " + component.label + " " + component.summary).toLowerCase();
      return haystack.indexOf(state.filter.toLowerCase()) !== -1;
    });

    const cards = components.map((component) => {
      const last = component.last_test;
      const chips = (last && last.chips ? last.chips : []).map((entry) =>
        chip(entry.label, entry.value, entry.unit)).join("");
      const meta = last
        ? "Last test " + relTime(last.created_at) + " · " + esc(last.profile || "—") +
          " · " + (last.checks_passed || 0) + "/" + (last.checks_total || 0) + " checks"
        : component.supported ? "No test evidence yet" : "No evidence source on this machine";

      return '<article class="health-card" data-status="' + esc(component.status) + '" data-name="' +
        esc(component.label.toLowerCase()) + '">' +
        '<div class="health-top"><span class="health-icon">' + icon(MODULE_ICONS[component.component] || "dot") + "</span>" +
          '<span class="health-name">' + esc(component.label) + "</span>" +
          '<span class="health-badge">' + badge(component.status) + "</span></div>" +
        '<div class="health-meta">' + meta + "</div>" +
        '<p class="health-detail">' + esc(component.summary) + "</p>" +
        (chips ? '<div class="health-chips">' + chips + "</div>" : "") +
      "</article>";
    }).join("");

    return '<section>' + sectionHead("Component health", "OK only after a real test passes — detection alone never counts",
      '<button class="btn btn-ghost btn-sm" data-route="diagnostics">Open diagnostics</button>') +
      '<div class="health-grid" style="margin-top:12px">' +
      (cards || empty("search", "No components match", "Clear the search box to see every component on this machine.")) +
      "</div></section>";
  }

  function networkCard(rates, network) {
    const interfaces = (network && network.interfaces) || [];
    const up = interfaces.filter((iface) => iface.up);
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("network") + "Live network" +
        '<span class="spacer"></span><span class="rail-sub">' + up.length + " up</span></div>" +
      '<div class="rail-big"><strong id="rail-net-rx">' + fmtRate(rates.rx_bps) + '</strong><span>down</span></div>' +
      '<div class="rail-big"><strong id="rail-net-tx">' + fmtRate(rates.tx_bps) + '</strong><span>up</span></div>' +
      (interfaces.length
        ? interfaces.slice(0, 4).map((iface) =>
            '<div class="flow-row"><span class="flow-icon">' + icon(iface.wireless ? "network" : "pci") + "</span>" +
            '<span class="flow-label">' + esc(iface.name) + "</span>" +
            '<span class="flow-value">' + esc(iface.operstate || "unknown") +
            (iface.speed_mbps ? " · " + iface.speed_mbps + " Mb/s" : "") + "</span></div>").join("")
        : '<div class="rail-empty">No network interface exposed.</div>') +
      "</section>";
  }

  function storageCard(storage) {
    const devices = storage.devices || [];
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("storage") + "Storage" +
        '<span class="spacer"></span><span class="rail-sub">' + (storage.device_count || 0) + " device(s)</span></div>" +
      (devices.length
        ? devices.slice(0, 3).map((device) =>
            '<div class="flow-row"><span class="flow-icon">' + icon("storage") + "</span>" +
            '<span class="flow-label">' + esc(device.path) + "</span>" +
            '<span class="flow-value">' + esc(device.size_human || "—") + " · " + esc(device.type) + "</span></div>").join("") +
          '<div class="rail-sub">Detection only — health needs a storage test or SMART.</div>'
        : '<div class="rail-empty">No block device exposed.</div>') +
      "</section>";
  }

  function batteryCard(battery) {
    if (!battery || !battery.detected) {
      return '<section class="panel rail-card">' +
        '<div class="rail-title">' + icon("battery") + "Battery" + '<span class="spacer"></span><span class="rail-sub">not present</span></div>' +
        '<div class="rail-empty">' + esc(battery && battery.reason ? battery.reason : "No battery on this machine.") + "</div></section>";
    }
    const wear = battery.wear_percent;
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("battery") + "Battery" +
        '<span class="spacer"></span><span class="rail-sub">' + esc(battery.status || "") + "</span></div>" +
      '<div class="rail-big"><strong>' + (battery.capacity_percent === null ? "—" : battery.capacity_percent) + "</strong><span>% charge</span></div>" +
      meter(battery.capacity_percent) +
      '<div class="flow-row"><span class="flow-label">Wear</span><span class="flow-value">' +
        (wear === null || wear === undefined ? "not reported" : fmtNumber(wear) + "%") + "</span></div>" +
      '<div class="flow-row"><span class="flow-label">Cycles</span><span class="flow-value">' +
        (battery.cycle_count === null || battery.cycle_count === undefined ? "—" : battery.cycle_count) + "</span></div>" +
      "</section>";
  }

  function alertsCard() {
    const alerts = state.alerts || [];
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("alert-triangle") + "Alerts" +
        '<span class="spacer"></span><span class="rail-sub">' + alerts.length + " recent</span></div>" +
      (alerts.length
        ? alerts.slice(0, 3).map((alert) =>
            '<div class="list-row"><div class="row-main">' +
            '<span class="row-title">' + esc(alert.component) + "</span>" +
            '<span class="row-sub">' + esc(alert.message) + "</span></div>" +
            '<span class="row-end">' + badge(alert.severity === "critical" ? "fail" : "attention") + "</span></div>").join("")
        : '<div class="rail-empty">No alerts recorded. Temperature watch: ≥90 °C warns, ≥95 °C is critical.</div>') +
      "</section>";
  }

  function recentTestsCard() {
    const tests = (state.overview && state.overview.recent_tests) || [];
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("reports") + "Recent tests" +
        '<span class="spacer"></span><button class="btn btn-ghost btn-sm" data-route="tests">All runs</button></div>' +
      (tests.length
        ? tests.slice(0, 5).map((test) =>
            '<div class="list-row"><div class="row-main">' +
            '<span class="row-title">' + esc(test.module) + " · " + esc(test.profile) + "</span>" +
            '<span class="row-sub">' + fmtTime(test.created_at) + "</span></div>" +
            '<span class="row-end">' + verdictBadge(test.verdict) + "</span></div>").join("")
        : '<div class="rail-empty">No tests have run yet. Open Diagnostics to start one.</div>') +
      "</section>";
  }

  function processesCard() {
    const processes = state.processes || [];
    return '<section class="panel rail-card">' +
      '<div class="rail-title">' + icon("activity") + "Top processes" +
        '<span class="spacer"></span><span class="rail-sub">by CPU</span></div>' +
      (processes.length
        ? processes.slice(0, 5).map((proc) =>
            '<div class="list-row"><div class="row-main">' +
            '<span class="row-title">' + esc(proc.name) + "</span>" +
            '<span class="row-sub">PID ' + proc.pid + " · " + esc(proc.rss_human || "") + "</span></div>" +
            '<span class="row-end" style="display:flex;align-items:center;gap:6px">' +
            '<span class="proc-bar"><i style="width:' + Math.min(100, proc.cpu_percent) + '%"></i></span>' +
            '<span class="run-meta">' + fmtNumber(proc.cpu_percent) + "%</span></span></div>").join("")
        : '<div class="rail-empty">Process sampling unavailable.</div>') +
      "</section>";
  }

  /* ------------------------------------------------------------- hardware */
  function renderHardware() {
    const overview = state.overview;
    if (!overview) return skeleton();
    const coverage = overview.coverage || {};
    const blocks = [
      ["System", overview.system, ["hostname", "os_name", "kernel", "architecture", "boot_mode"]],
      ["CPU", overview.cpu, ["model", "vendor", "logical_cores", "physical_cores", "current_mhz", "temperature_c"]],
      ["GPU", overview.gpu, ["model", "vendor_name", "driver", "controller_count", "display_connected"]],
      ["Memory", overview.memory, ["total_bytes", "used_bytes", "available_bytes", "swap_total_bytes"]],
      ["Storage", overview.storage, ["device_count", "total_bytes"]],
      ["Battery", overview.battery, ["capacity_percent", "status", "wear_percent", "cycle_count", "eta_seconds"]],
      ["Motherboard", overview.motherboard, ["system_vendor", "product_name", "board_vendor", "board_name"]],
      ["Firmware", overview.firmware, ["boot_mode", "secure_boot", "efi_vars_present"]],
      ["Network", overview.network, ["interface_count", "interfaces_up"]],
      ["Cooling", overview.sensors, ["supported", "hottest_celsius", "hottest_label"]],
      ["Audio", overview.audio, ["card_count"]],
      ["Display", overview.display, ["connector_count", "connected_count"]],
      ["Input", overview.input, ["device_count", "keyboards", "pointers"]],
    ];

    const cards = blocks.map(([name, data]) => {
      const component = (state.verdict && state.verdict.components || []).find((c) => c.label === name);
      const supported = data && (data.supported !== undefined ? data.supported : data.detected);
      const rows = (blocks.find((b) => b[0] === name)[2] || []).map((key) => {
        let value = data ? data[key] : undefined;
        if (value === undefined || value === null) return "";
        if (typeof value === "number" && /bytes$/.test(key)) value = fmtBytes(value);
        if (typeof value === "boolean") value = value ? "yes" : "no";
        return '<div class="flow-row"><span class="flow-label">' + esc(key.replace(/_/g, " ")) + "</span>" +
          '<span class="flow-value">' + esc(value) + "</span></div>";
      }).join("");

      return '<article class="panel rail-card">' +
        '<div class="rail-title">' + icon(MODULE_ICONS[(component && component.component) || name.toLowerCase()] || "hardware") +
          esc(name) + '<span class="spacer"></span>' +
          (supported ? badge("ok", "Detected") : badge("not_supported")) + "</div>" +
        (supported ? (rows || '<div class="rail-empty">Detected without detail fields.</div>')
                   : '<div class="rail-empty">' + esc((data && data.reason) || "Not exposed by this machine.") + "</div>") +
        (data && data.source ? '<div class="rail-sub" style="font-family:var(--mono);font-size:10px">' + esc(data.source) + "</div>" : "") +
        "</article>";
    }).join("");

    return '<section class="panel" style="padding:16px">' +
      '<div class="section-head"><h2>Detection coverage</h2>' +
      '<span class="hint">' + (coverage.detected || 0) + " of " + (coverage.total || 0) + " component classes exposed by this machine</span>" +
      '<span class="spacer"></span><button class="btn btn-ghost btn-sm" id="btn-export-inventory">' + icon("download") + "Export inventory JSON</button></div>" +
      meter(coverage.percent || 0, "") +
      (coverage.not_supported && coverage.not_supported.length
        ? '<p class="rail-sub" style="margin-top:10px">Not exposed here: ' + esc(coverage.not_supported.join(", ")) +
          ". These are honest gaps, not failures — a virtual machine will never expose a battery or a GPU sensor.</p>"
        : "") +
      "</section>" +
      '<div class="module-grid">' + cards + "</div>" +
      pciePanel() + powerPanel();
  }



  function pciePanel() {
    const pcie = state.pcie;
    if (!pcie) return "";
    if (!pcie.supported) {
      return '<section class="panel" style="padding:16px">' +
        sectionHead("PCIe links", "Negotiated width and generation per device") +
        empty("pci", "No PCI topology exposed", pcie.reason || "This machine does not expose /sys/bus/pci/devices.") +
        "</section>";
    }
    const rows = (pcie.devices || []).map((device) =>
      "<tr><td>" + esc(device.bdf) + "</td><td>" + esc(device.class_label) + "</td>" +
      "<td>" + esc(device.driver || "—") + "</td>" +
      "<td>" + esc(device.current_link_speed || "—") + " x" + esc(device.current_link_width) + "</td>" +
      "<td>" + esc(device.max_link_speed || "—") + " x" + esc(device.max_link_width) + "</td>" +
      "<td>" + (device.width_downgraded ? badge("attention", "Narrowed")
                : device.speed_downgraded ? badge("not_supported", "Downshifted") : badge("ok", "Full")) + "</td>" +
      "<td>" + esc(device.aer_correctable === null || device.aer_correctable === undefined ? "—" : device.aer_correctable) + "</td></tr>").join("");

    return '<section class="panel" style="padding:16px">' +
      sectionHead("PCIe links", pcie.device_count + " link(s) negotiated") +
      '<table class="table"><thead><tr><th>Device</th><th>Class</th><th>Driver</th><th>Current</th>' +
      "<th>Maximum</th><th>State</th><th>AER</th></tr></thead><tbody>" + rows + "</tbody></table>" +
      '<p class="rail-sub" style="margin-top:10px">' + esc(pcie.note || "") + "</p></section>";
  }

  function powerPanel() {
    const power = state.power;
    if (!power) return "";
    if (!power.supported) {
      return '<section class="panel" style="padding:16px">' +
        sectionHead("Power", "Package watts, battery draw and CPU power policy") +
        empty("zap", "No power telemetry", power.reason || "This platform exposes no energy counter.") +
        "</section>";
    }
    const zones = (power.rapl && power.rapl.zones) || [];
    const zoneRows = zones.map((zone) =>
      '<div class="flow-row"><span class="flow-label">' + esc(zone.zone) + "</span>" +
      '<span class="flow-value">' + (zone.watts === null || zone.watts === undefined ? "warming up" : fmtNumber(zone.watts, 2) + " W") + "</span></div>").join("");
    const battery = power.battery || {};
    const policy = power.cpu_policy || {};

    return '<section class="panel" style="padding:16px">' +
      sectionHead("Power", "Package watts, battery draw and CPU power policy") +
      '<div class="health-chips">' +
        chip("Package", power.rapl && power.rapl.total_watts !== null && power.rapl.total_watts !== undefined
          ? fmtNumber(power.rapl.total_watts, 2) : null, " W") +
        chip("Battery draw", battery.power_w !== undefined && battery.power_w !== null ? fmtNumber(battery.power_w, 2) : null, " W") +
        chip("Governor", policy.governor || null) +
        chip("Platform profile", policy.platform_profile || null) +
      "</div>" +
      (zoneRows ? '<div style="margin-top:12px">' + zoneRows + "</div>" : "") +
      '<p class="rail-sub" style="margin-top:10px">Watts are computed from two energy-counter samples, so the ' +
        "first read after start-up reports nothing rather than zero.</p></section>";
  }

  /* --------------------------------------------------------------- advisor */
  async function loadAdvisor() {
    const [advice, changes] = await Promise.all([
      api("/advice").catch(() => ({ items: [], counts: {} })),
      api("/system/changes").catch(() => ({ available: false })),
    ]);
    state.advice = advice;
    state.changes = changes;
  }

  async function loadTopology() {
    const [pcie, power] = await Promise.all([
      api("/system/pcie").catch(() => ({ supported: false })),
      api("/system/power").catch(() => ({ supported: false })),
    ]);
    state.pcie = pcie;
    state.power = power;
  }

  function severityTone(severity) {
    return severity === "critical" ? "fail" : severity === "warning" ? "attention" : "not_supported";
  }

  function adviceCard(item) {
    const evidence = item.evidence || {};
    const facts = ["component", "metric", "value", "source"]
      .filter((key) => evidence[key] !== undefined && evidence[key] !== null)
      .map((key) => '<span class="chip">' + esc(key) + " <b>" + esc(evidence[key]) + "</b></span>")
      .join("");
    const actions = (item.actions || []).map((action) => "<li>" + esc(action) + "</li>").join("");
    return '<article class="panel rail-card" data-severity="' + esc(item.severity) + '">' +
      '<div class="rail-title">' + icon(STATUS_ICONS[severityTone(item.severity)] || "info") +
        esc(item.title) + '<span class="spacer"></span>' +
        badge(severityTone(item.severity), item.severity.toUpperCase()) + "</div>" +
      '<p class="rail-sub">' + esc(item.rationale) + "</p>" +
      (actions ? '<ul class="advice-actions">' + actions + "</ul>" : "") +
      '<div class="health-chips">' + facts + "</div>" +
      '<div class="rail-sub" style="margin-top:10px">Confidence: <b>' + esc(item.confidence) +
        "</b> · applied automatically: <b>" + (item.automatically_applied ? "yes" : "no") + "</b></div>" +
      "</article>";
  }

  function changesPanel() {
    const changes = state.changes || {};
    if (!changes.available) {
      return '<section class="panel" style="padding:16px">' +
        sectionHead("What changed", "Hardware snapshots compared structurally") +
        empty("clock", "Nothing to compare yet", changes.reason ||
          "A second snapshot is needed before anything can be compared.") + "</section>";
    }

    const timeline = changes.timeline || [];
    const rows = timeline.map((entry) => {
      const items = (entry.entries || []).slice(0, 8).map((change) =>
        '<div class="flow-row"><span class="flow-label" style="font-family:var(--mono);font-size:11px">' +
          esc(change.path) + '</span><span class="flow-value">' +
          (change.kind === "changed"
            ? esc(change.previous) + " → " + esc(change.current)
            : (change.kind === "added" ? "added: " : "removed: ") + esc(change.kind === "added" ? change.current : change.previous)) +
          "</span></div>").join("");
      return '<div class="panel" style="padding:14px;margin-bottom:12px">' +
        '<div class="rail-title">' + icon("clock") + esc(relTime(entry.to && entry.to.created_at)) +
          '<span class="spacer"></span>' + badge(entry.by_severity.high ? "attention" : "ok", entry.total + " change(s)") + "</div>" +
        '<div class="rail-sub">' + esc(entry.headline) + "</div>" + items + "</div>";
    }).join("");

    return '<section class="panel" style="padding:16px">' +
      sectionHead("What changed", "Hardware snapshots compared structurally") +
      '<p class="rail-sub">' + esc((changes.latest && changes.latest.headline) || "") + "</p>" +
      (rows || empty("clock", "No changes", "The last snapshots are identical.")) + "</section>";
  }

  function renderAdvisor() {
    const advice = state.advice;
    if (!advice) return skeleton();
    const counts = advice.counts || {};
    const items = advice.items || [];

    const summary = '<section class="panel" style="padding:16px">' +
      sectionHead("Recommendations", advice.headline || "") +
      '<div class="health-chips">' +
        badge("fail", counts.critical + " critical") +
        badge("attention", counts.warning + " warning") +
        badge("not_supported", counts.info + " info") +
        chip("Mode", (advice.policy || {}).mode || "deterministic-rules") +
        chip("Network required", (advice.policy || {}).network_required ? "yes" : "no") +
      "</div>" +
      '<p class="rail-sub" style="margin-top:12px">Every item below is produced by a rule that compares a ' +
        "measured value with a documented threshold. Nothing is executed automatically, and nothing leaves this machine.</p>" +
      "</section>";

    const cards = items.length
      ? '<div class="module-grid">' + items.map(adviceCard).join("") + "</div>"
      : empty("ok", "No findings", advice.headline || "Nothing measured crossed a threshold.");

    return summary + changesPanel() + cards;
  }

  /* ----------------------------------------------------------- monitoring */
  async function loadMonitoring() {
    const [sensors, history, audit] = await Promise.all([
      api("/system/sensors").catch(() => ({})),
      api("/system/sensors/history?limit=240").catch(() => ({ readings: [] })),
      api("/system/audit-log?limit=40").catch(() => ({ entries: [] })),
    ]);
    state.sensors = sensors;
    state.history = history.readings || [];
    state.audit = audit.entries || [];
  }

  function renderMonitoring() {
    const sensors = state.sensors || {};
    const history = state.history || [];
    const audit = state.audit || [];

    const temperatures = (sensors.temperatures || []);
    const byLabel = new Map();
    history.forEach((reading) => {
      if (reading.kind !== "temperature" || reading.value === null) return;
      const key = reading.label || reading.chip || "sensor";
      if (!byLabel.has(key)) byLabel.set(key, []);
      byLabel.get(key).push(reading.value);
    });

    const charts = Array.from(byLabel.entries()).slice(0, 3).map(([label, values]) =>
      '<div class="panel rail-card">' +
      '<div class="rail-title">' + icon("cooling") + esc(label) +
      '<span class="spacer"></span><span class="rail-sub">' + values.length + " samples</span></div>" +
      sparkline(values, "danger") +
      '<div class="rail-sub">min ' + fmtNumber(Math.min.apply(null, values)) + " °C · max " +
      fmtNumber(Math.max.apply(null, values)) + " °C</div></div>").join("");

    const latest = temperatures.length
      ? '<table class="table"><thead><tr><th>Chip</th><th>Channel</th><th>Reading</th></tr></thead><tbody>' +
        temperatures.slice(0, 24).map((entry) =>
          "<tr><td class='mono'>" + esc(entry.chip || "—") + "</td><td>" + esc(entry.label || entry.channel) +
          "</td><td class='strong'>" + fmtNumber(entry.value) + " °C</td></tr>").join("") +
        "</tbody></table>"
      : empty("cooling", "No thermal channels on this machine",
              "hwmon exposed no readable temperature. This is normal in a VM; on real hardware the platform driver supplies these.");

    const auditRows = audit.length
      ? '<table class="table"><thead><tr><th>Time</th><th>Method</th><th>Path</th><th>Status</th></tr></thead><tbody>' +
        audit.map((entry) =>
          "<tr><td class='mono'>" + esc(entry.created_at) + "</td><td>" + esc(entry.method) +
          "</td><td class='mono'>" + esc(entry.path) + "</td><td>" +
          '<span class="badge" data-status="' + (entry.status < 400 ? "ok" : "fail") + '">' + entry.status + "</span></td></tr>").join("") +
        "</tbody></table>"
      : empty("file", "No API calls recorded yet", "The audit log fills as the dashboard talks to the backend.");

    return '<div class="kpi-strip" style="grid-template-columns:repeat(3,minmax(0,1fr))">' +
      '<div class="kpi"><div class="kpi-head"><span class="kpi-icon" data-tone="temp">' + icon("cooling") + "</span>" +
      '<span class="kpi-title">Hottest channel</span></div><div class="kpi-value"><strong>' +
      (sensors.hottest_celsius === null || sensors.hottest_celsius === undefined ? "—" : fmtNumber(sensors.hottest_celsius)) +
      '</strong><span>°C</span></div><div class="kpi-foot">' + esc(sensors.hottest_label || "no sensor exposed") + "</div></div>" +
      '<div class="kpi"><div class="kpi-head"><span class="kpi-icon" data-tone="cpu">' + icon("activity") + "</span>" +
      '<span class="kpi-title">CPU</span></div><div class="kpi-value"><strong>' +
      (sensors.cpu_usage_percent === null || sensors.cpu_usage_percent === undefined ? "—" : fmtNumber(sensors.cpu_usage_percent)) +
      '</strong><span>%</span></div><div class="kpi-foot">' + (sensors.cpu_mhz ? sensors.cpu_mhz + " MHz" : "") + "</div></div>" +
      '<div class="kpi"><div class="kpi-head"><span class="kpi-icon" data-tone="net">' + icon("database") + "</span>" +
      '<span class="kpi-title">Stored samples</span></div><div class="kpi-value"><strong>' + history.length +
      '</strong><span>rows</span></div><div class="kpi-foot">SQLite sensor_readings</div></div>' +
      "</div>" +
      sectionHead("Temperature history", "Sampled every few seconds into SQLite") +
      '<div class="module-grid">' + (charts || empty("cooling", "No history yet",
        "Once thermal channels report, they are stored automatically and plotted here.")) + "</div>" +
      sectionHead("Latest readings", "Direct from /sys/class/hwmon") +
      '<section class="panel" style="padding:6px 10px">' + latest + "</section>" +
      sectionHead("API audit trail", "Every request the dashboard made") +
      '<section class="panel" style="padding:6px 10px">' + auditRows + "</section>";
  }

  /* ---------------------------------------------------------- diagnostics */
  async function loadModules() {
    const payload = await api("/diagnostics/modules");
    state.modules = payload.modules || [];
    state.tests = (await api("/tests?limit=20")).tests || [];
  }

  function renderDiagnostics() {
    const modules = state.modules || [];
    if (!modules.length) return skeleton();

    const active = state.activeTest;
    const activeStrip = active
      ? '<section class="panel rail-card" id="active-test" data-test="' + esc(active.id) + '">' +
        '<div class="rail-title">' + icon("activity") + "Running: " + esc(active.module) + " · " + esc(active.profile) +
        '<span class="spacer"></span><span class="rail-sub" id="active-status">' + esc(active.status || "queued") + "</span></div>" +
        '<div class="progress" data-state="running"><i id="active-progress" style="width:' + (active.progress_percent || 0) + '%"></i></div>' +
        '<div class="run-strip"><span class="run-check" id="active-check">' + esc(active.current_check || "waiting for worker…") + "</span>" +
        '<span class="spacer"></span><span id="active-percent">' + (active.progress_percent || 0) + "%</span></div>" +
        '<div class="run-actions">' +
        '<button class="btn btn-ghost btn-sm" data-test-action="pause">' + icon("pause") + "Pause</button>" +
        '<button class="btn btn-ghost btn-sm" data-test-action="resume">' + icon("play") + "Resume</button>" +
        '<button class="btn btn-danger btn-sm" data-test-action="stop">' + icon("stop") + "Stop</button>" +
        "</div></section>"
      : "";

    const cards = modules.map((module) => {
      const disabled = !module.supported;
      const id = "mod-" + module.module;
      return '<article class="panel module-card">' +
        '<div class="module-head"><span class="module-icon">' + icon(MODULE_ICONS[module.module] || "dot") + "</span>" +
        '<span class="module-title"><strong>' + esc(module.label) + "</strong><span>" + module.profiles.join(" · ") + "</span></span>" +
        '<span style="margin-left:auto">' + (module.supported ? badge("ok", "Available") : badge("not_supported")) + "</span></div>" +
        (module.supported
          ? '<div class="module-controls">' +
              '<div class="field-row">' +
                '<div class="field"><label for="' + id + '-profile">Profile</label>' +
                '<select id="' + id + '-profile"><option value="quick">Quick</option>' +
                '<option value="standard" selected>Standard</option><option value="deep">Deep (stress)</option></select></div>' +
                '<div class="field"><label for="' + id + '-duration">Duration (s)</label>' +
                '<input id="' + id + '-duration" type="number" min="1" max="' + module.max_duration_seconds + '" value="10" /></div>' +
              "</div>" +
              '<label class="toggle"><input type="checkbox" id="' + id + '-stress" /> Allow stress load (required for Deep)</label>' +
              '<button class="btn btn-primary btn-sm" data-start="' + esc(module.module) + '" id="' + id + '-start">' +
                icon("play") + "Start " + esc(module.label) + " test</button>" +
            "</div>"
          : '<p class="module-reason">' + esc(module.reason || "This machine does not expose this component.") + "</p>") +
        "</article>";
    }).join("");

    return '<section class="panel" style="padding:14px 16px">' +
      '<div class="section-head"><h2>Safety policy</h2><span class="hint">Enforced by the backend, not the UI</span></div>' +
      '<div class="verdict-counts" style="margin-top:8px">' +
        chip("One test at a time", "enforced") + chip("Deep needs consent", "allow_stress") +
        chip("Thermal abort", "95 °C") + chip("Destructive", "never") +
        chip("Max duration", "300 s") +
      "</div></section>" +
      activeStrip +
      sectionHead("Diagnostic modules", "Quick = identity, Standard = measured, Deep = stress with thermal guard") +
      '<div class="module-grid">' + cards + "</div>";
  }

  /* --------------------------------------------------------------- tests */
  function renderTests() {
    const results = state.results || [];
    if (!results.length) {
      return sectionHead("Test runs", "Nothing has been tested yet") +
        '<section class="panel">' + empty("tests", "No test runs stored",
          "Open the Diagnostics Center and start a Quick or Standard test. Every run is stored in SQLite with a fingerprint.") + "</section>";
    }

    const rows = results.map((result) => {
      const open = state.openRuns.has(result.session_id);
      const evidence = result.evidence || {};
      const checks = (evidence.checks || []).map((check) =>
        '<div class="check-row"><span class="check-mark" data-passed="' + check.passed + '">' +
        icon(check.passed ? "check-circle" : "alert-triangle") + "</span><div>" +
        '<div class="check-name">' + esc(check.name) + "</div>" +
        '<div class="check-detail">' + esc(check.detail) + "</div></div></div>").join("");
      const metrics = Object.entries(evidence.metrics || {})
        .filter(([, value]) => value !== null && value !== undefined)
        .map(([key, value]) => chip(key.replace(/_/g, " "), value)).join("");

      return '<article class="run" data-open="' + open + '" data-session="' + esc(result.session_id) + '">' +
        '<button class="run-summary" data-toggle-run="' + esc(result.session_id) + '">' +
          '<span class="run-module">' + icon(MODULE_ICONS[result.module] || "dot") + esc(result.module) + "</span>" +
          '<span class="run-meta mid">' + fmtTime(result.created_at) + " · " + esc(result.profile) + "</span>" +
          '<span class="run-meta">' + (result.checks_passed || 0) + "/" + (result.checks_total || 0) + " checks</span>" +
          "<span>" + verdictBadge(result.verdict) + "</span>" +
          '<span class="run-chevron">' + icon("chevron") + "</span>" +
        "</button>" +
        '<div class="run-body">' +
          (checks || '<p class="check-detail">No individual checks recorded for this run.</p>') +
          (metrics ? '<div class="metric-grid">' + metrics + "</div>" : "") +
          '<div class="run-actions">' +
            '<button class="btn btn-ghost btn-sm" data-pdf="' + esc(result.session_id) + '">' + icon("download") + "PDF report</button>" +
            '<button class="btn btn-ghost btn-sm" data-json="' + esc(result.session_id) + '">' + icon("file") + "JSON evidence</button>" +
            '<span class="run-meta" style="margin-left:auto;font-family:var(--mono)">sha256 ' +
              esc((result.fingerprint || "").slice(0, 16)) + "…</span>" +
          "</div>" +
        "</div></article>";
    }).join("");

    return sectionHead("Test runs", results.length + " stored runs — click a row to inspect evidence") +
      '<section class="stack">' + rows + "</section>";
  }

  /* ------------------------------------------------------------ packages */
  async function loadPackages() {
    state.packages = await api("/packages");
  }

  function renderPackages() {
    const payload = state.packages;
    if (!payload) return skeleton();
    const rows = (payload.packages || []).map((entry) =>
      "<tr><td class='strong'>" + esc(entry.name) + "</td><td>" + esc(entry.purpose) + "</td>" +
      "<td class='mono'>" + esc(entry.license) + "</td>" +
      "<td>" + (entry.installed ? badge("ok", "Installed") : badge("not_tested", "Phase " + entry.phase)) + "</td>" +
      "<td class='mono'>" + esc(entry.version || "—") + "</td></tr>").join("");

    return '<section class="panel" style="padding:16px">' +
      '<div class="section-head"><h2>Diagnostic toolchain</h2>' +
      '<span class="hint">' + (payload.installed_count || 0) + " of " + payload.total + " installed on this image</span></div>" +
      '<div class="progress" style="margin:10px 0 4px"><i style="width:' +
      ((payload.installed_count / Math.max(1, payload.total)) * 100) + '%"></i></div>' +
      '<p class="rail-sub">Adapters are only active for the phase they belong to. A package listed as "Phase 3" is part of the plan, ' +
      "not something this build pretends to run.</p></section>" +
      '<section class="panel" style="padding:6px 10px">' +
      "<table class='table'><thead><tr><th>Package</th><th>Purpose</th><th>License</th><th>Status</th><th>Version</th></tr></thead>" +
      "<tbody>" + rows + "</tbody></table></section>";
  }

  /* ------------------------------------------------------- update/recovery */
  function renderUpdate() {
    return sectionHead("Update Center", "Phase 6 — designed now, implemented in the roadmap") +
      '<section class="panel" style="padding:18px">' +
      '<div class="verdict-counts" style="margin-bottom:12px">' + badge("not_tested", "Not active in this build") + "</div>" +
      '<p class="rail-sub" style="max-width:80ch">The update manager is deliberately not stubbed with fake progress. ' +
      "When Phase 6 lands it will verify a detached signature against a public key baked into the image — " +
      "never a GitHub token — and support both an online channel and a USB bundle with rollback.</p>" +
      '<table class="table" style="margin-top:14px"><thead><tr><th>Capability</th><th>State</th></tr></thead><tbody>' +
      "<tr><td class='strong'>Online channel (signed releases)</td><td>" + badge("not_supported") + "</td></tr>" +
      "<tr><td class='strong'>USB offline bundle</td><td>" + badge("not_supported") + "</td></tr>" +
      "<tr><td class='strong'>Signature verification</td><td>" + badge("not_supported") + "</td></tr>" +
      "<tr><td class='strong'>A/B rollback</td><td>" + badge("not_supported") + "</td></tr>" +
      "</tbody></table></section>";
  }

  function renderRecovery() {
    const actions = [
      ["Filesystem check (fsck)", "Repair a failing root filesystem from the live environment."],
      ["Bootloader reinstall", "Reinstall GRUB/sd-boot on an unbootable machine."],
      ["Data rescue (ddrescue)", "Image a failing drive before attempting repairs."],
      ["Partition recovery (TestDisk)", "Restore lost partitions and boot sectors."],
    ];
    return sectionHead("Recovery Center", "Phase 6 — privileged and gated by design") +
      '<section class="panel" style="padding:18px"><p class="rail-sub">Every action here is destructive or privileged, ' +
      "so none is wired to a button before the safety model exists. Recovery runs from a separate boot entry, " +
      "not from the dashboard session.</p>" +
      '<table class="table" style="margin-top:14px"><thead><tr><th>Action</th><th>Purpose</th><th>State</th></tr></thead><tbody>' +
      actions.map(([name, purpose]) =>
        "<tr><td class='strong'>" + esc(name) + "</td><td>" + esc(purpose) + "</td><td>" + badge("not_supported") + "</td></tr>").join("") +
      "</tbody></table></section>";
  }

  /* -------------------------------------------------------------- settings */
  function renderSettings() {
    const overview = state.overview || {};
    const system = overview.system || {};
    return '<div class="columns">' +
      '<div class="stack">' +
        '<section class="panel rail-card">' +
          '<div class="rail-title">' + icon("shield-check") + "Security model</div>" +
          '<div class="flow-row"><span class="flow-label">API binding</span><span class="flow-value">127.0.0.1 only</span></div>' +
          '<div class="flow-row"><span class="flow-label">Shell execution from UI</span><span class="flow-value">never</span></div>' +
          '<div class="flow-row"><span class="flow-label">Destructive operations</span><span class="flow-value">rejected (400)</span></div>' +
          '<div class="flow-row"><span class="flow-label">Stress tests</span><span class="flow-value">explicit consent</span></div>' +
          '<div class="flow-row"><span class="flow-label">Thermal abort</span><span class="flow-value">95 °C</span></div>' +
          '<div class="flow-row"><span class="flow-label">Bearer token</span><span class="flow-value">optional (--token)</span></div>' +
          '<div class="rail-sub" style="margin-top:8px">No cloud service, no telemetry, no account. ' +
          "Everything on this screen is served by a process bound to loopback.</div>" +
        "</section>" +
        '<section class="panel rail-card">' +
          '<div class="rail-title">' + icon("board") + "This machine</div>" +
          '<div class="flow-row"><span class="flow-label">Hostname</span><span class="flow-value">' + esc(system.hostname || "—") + "</span></div>" +
          '<div class="flow-row"><span class="flow-label">Operating system</span><span class="flow-value">' + esc(system.os_name || "—") + "</span></div>" +
          '<div class="flow-row"><span class="flow-label">Kernel</span><span class="flow-value">' + esc(system.kernel || "—") + "</span></div>" +
          '<div class="flow-row"><span class="flow-label">Boot mode</span><span class="flow-value">' + esc(system.boot_mode || "—") + "</span></div>" +
          '<div class="flow-row"><span class="flow-label">Uptime</span><span class="flow-value">' + fmtUptime(system.uptime_seconds) + "</span></div>" +
        "</section>" +
      "</div>" +
      '<div class="stack">' +
        '<section class="panel rail-card">' +
          '<div class="rail-title">' + icon("info") + "Build information</div>" +
          '<div class="flow-row"><span class="flow-label">Frontend</span><span class="flow-value">0.1.0-phase1 (web reference)</span></div>' +
          '<div class="flow-row"><span class="flow-label">Backend</span><span class="flow-value">werkatos-core · reference</span></div>' +
          '<div class="flow-row"><span class="flow-label">Architecture target</span><span class="flow-value">Rust + Axum · Qt 6 / QML</span></div>' +
          '<div class="flow-row"><span class="flow-label">Storage</span><span class="flow-value">SQLite (local)</span></div>' +
          '<div class="flow-row"><span class="flow-label">Network requirement</span><span class="flow-value">none</span></div>' +
        "</section>" +
        '<section class="panel rail-card">' +
          '<div class="rail-title">' + icon("file") + "API surface</div>" +
          '<div class="rail-sub" style="font-family:var(--mono);line-height:1.9">' +
          ["GET  /api/v1/health", "GET  /api/v1/system/overview", "GET  /api/v1/hardware",
           "GET  /api/v1/health/verdict", "GET  /api/v1/diagnostics/modules", "POST /api/v1/tests",
           "GET  /api/v1/tests", "POST /api/v1/tests/{id}/stop", "GET  /api/v1/reports",
           "GET  /api/v1/packages", "GET  /api/v1/system/update", "GET  /api/v1/events (SSE)"]
            .map(esc).join("<br>") + "</div>" +
        "</section>" +
      "</div>" +
    "</div>";
  }

  function skeleton() {
    return '<div class="kpi-strip">' + Array.from({ length: 4 }).map(() =>
      '<div class="panel" style="padding:16px"><div class="skeleton skel-line" style="width:40%"></div>' +
      '<div class="skeleton" style="height:26px;width:55%;margin-bottom:10px"></div>' +
      '<div class="skeleton" style="height:34px"></div></div>').join("") + "</div>" +
      '<div class="skeleton" style="height:132px;border-radius:16px"></div>' +
      '<div class="columns"><div class="health-grid">' +
      Array.from({ length: 4 }).map(() => '<div class="skeleton skel-card"></div>').join("") +
      "</div><div class=\"stack\">" +
      Array.from({ length: 3 }).map(() => '<div class="skeleton" style="height:96px;border-radius:12px"></div>').join("") +
      "</div></div>";
  }

  /* ---------------------------------------------------------------- render */
  function render() {
    let html = "";
    if (state.route === "overview") html = renderOverview();
    else if (state.route === "hardware") html = renderHardware();
    else if (state.route === "monitoring") html = renderMonitoring();
    else if (state.route === "advisor") html = renderAdvisor();
    else if (state.route === "diagnostics") html = renderDiagnostics();
    else if (state.route === "tests") html = renderTests();
    else if (state.route === "packages") html = renderPackages();
    else if (state.route === "update") html = renderUpdate();
    else if (state.route === "recovery") html = renderRecovery();
    else if (state.route === "settings") html = renderSettings();

    view.innerHTML = html;
    wire();
  }

  function wire() {
    view.querySelectorAll("[data-route]").forEach((node) => {
      node.addEventListener("click", () => setRoute(node.dataset.route));
    });

    const runMissing = $("#btn-run-missing");
    if (runMissing) runMissing.addEventListener("click", runMissingTests);
    const runAll = $("#btn-run-all");
    if (runAll) runAll.addEventListener("click", () => runSweep(standardModules()));
    const download = $("#btn-download-report");
    if (download) download.addEventListener("click", downloadHealthReport);
    const exportInventory = $("#btn-export-inventory");
    if (exportInventory) exportInventory.addEventListener("click", exportInventoryJson);

    view.querySelectorAll("[data-start]").forEach((button) => {
      button.addEventListener("click", () => startTest(button.dataset.start));
    });

    view.querySelectorAll("[data-test-action]").forEach((button) => {
      button.addEventListener("click", () => testAction(button.dataset.testAction));
    });

    view.querySelectorAll("[data-toggle-run]").forEach((button) => {
      button.addEventListener("click", () => {
        const id = button.dataset.toggleRun;
        if (state.openRuns.has(id)) state.openRuns.delete(id);
        else state.openRuns.add(id);
        const card = view.querySelector('[data-session="' + id + '"]');
        if (card) card.dataset.open = state.openRuns.has(id) ? "true" : "false";
      });
    });

    view.querySelectorAll("[data-pdf]").forEach((button) => {
      button.addEventListener("click", () => {
        window.open(API + "/reports/" + button.dataset.pdf + ".pdf", "_blank");
      });
    });
    view.querySelectorAll("[data-json]").forEach((button) => {
      button.addEventListener("click", async () => {
        const payload = await api("/reports/" + button.dataset.json);
        downloadJson(payload, "werkatos-evidence-" + button.dataset.json.slice(0, 8) + ".json");
      });
    });
  }

  /* --------------------------------------------------------------- actions */
  /* --------------------------------------------------------------- suites */
  // The suite lives on the backend. The dashboard used to decide which modules
  // were runnable from `state.modules`, which was only loaded on the Diagnostics
  // page — so the button on the Overview did nothing and the verdict stayed
  // "Not Fully Tested" forever. The server now owns that answer.
  async function runSuite(options) {
    const config = options || {};
    const profile = config.profile || "standard";
    const onlyMissing = config.onlyMissing === true;

    try {
      const suite = await api("/tests/suite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile: profile, only_missing: onlyMissing, options: {} }),
      });

      if (!suite.queued_count) {
        const skipped = (suite.skipped || []).slice(0, 2)
          .map((entry) => entry.module + ": " + entry.reason).join(" · ");
        toast("info", "Nothing to queue", skipped || suite.message);
        return suite;
      }

      toast("info", suite.queued_count + " test(s) queued",
        "They run one at a time; the verdict updates when the queue is empty.");
      state.suite = suite;
      pollSuite(suite);
      return suite;
    } catch (error) {
      toast("error", "Could not start the diagnostic", error.message);
      return null;
    }
  }

  /* Reflect the queue on the banner button itself: the only honest progress
     signal is what the backend says is running right now. */
  function markSuiteBusy(running) {
    const button = $("#btn-run-missing") || $("#btn-run-all");
    if (!button) return;
    button.disabled = true;
    button.classList.add("is-busy");
    button.innerHTML = icon("activity") +
      (running ? "Running: " + esc(running.module) : "Queueing…");
  }

  function pollSuite(suite) {
    const started = Date.now();
    const timer = setInterval(async () => {
      try {
        const tests = (await api("/tests?limit=40")).tests || [];
        const ids = new Set((suite.queued || []).map((entry) => entry.session_id));
        const done = tests.filter((test) => ids.has(test.id) &&
          (test.status === "finished" || test.status === "cancelled" || test.status === "failed"));
        const running = tests.find((test) => ids.has(test.id) && test.status === "running");

        state.activeTest = running || null;
        markSuiteBusy(running);

        if (done.length >= ids.size) {
          clearInterval(timer);
          state.activeTest = null;
          await refresh(true);
          const verdict = state.verdict || {};
          toast("info", "Diagnostic finished", (verdict.headline || "Verdict updated") + " — " +
            (verdict.next_action || ""));
          return;
        }

        if (Date.now() - started > 15 * 60 * 1000) {
          clearInterval(timer);
        }
      } catch (error) {
        clearInterval(timer);
      }
    }, 1500);
  }

  /* Kept for the Diagnostics page, which needs the module catalogue locally. */
  function standardModules() {
    const seen = new Set();
    return (state.modules || [])
      .filter((module) => module.supported)
      .map((module) => module.module)
      .filter((name) => (seen.has(name) ? false : seen.add(name)));
  }

  async function runMissingTests() {
    const missing = ((state.verdict || {}).untested_components || []).length;
    return runSuite({ profile: "standard", onlyMissing: missing > 0 });
  }

  async function runSweep(modules) {
    // Kept for callers that pass an explicit list; the suite is the default.
    if (!modules || !modules.length) return runSuite({ profile: "standard" });
    toast("info", "Queueing tests", modules.length + " standard test(s) queued — they run one at a time.");
    for (const module of modules) {
      try {
        await api("/tests", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ module: module, profile: "standard", options: {} }),
        });
      } catch (error) {
        toast("error", "Could not queue " + module, error.message);
      }
    }
    setTimeout(() => refresh(true), 1200);
  }

  async function startTest(module) {
    const profileSelect = document.getElementById("mod-" + module + "-profile");
    const durationInput = document.getElementById("mod-" + module + "-duration");
    const stressInput = document.getElementById("mod-" + module + "-stress");
    const profile = profileSelect ? profileSelect.value : "standard";
    const duration = durationInput ? parseInt(durationInput.value, 10) || 10 : 10;
    const allowStress = stressInput ? stressInput.checked : false;

    if (profile === "deep" && !allowStress) {
      toast("warn", "Consent required", "Deep runs a stress load. Enable 'Allow stress load' first.");
      return;
    }

    try {
      const session = await api("/tests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          module: module,
          profile: profile,
          allow_stress: allowStress,
          duration_seconds: duration,
          options: { allow_stress: allowStress, duration_seconds: duration },
        }),
      });
      state.activeTest = session;
      toast("info", "Test queued", module + " · " + profile);
      if (state.route === "diagnostics") render();
      pollTest(session.id);
    } catch (error) {
      toast("error", "Rejected by safety policy", error.message);
    }
  }

  async function pollTest(id) {
    const tick = async () => {
      let session;
      try {
        session = await api("/tests/" + id);
      } catch (error) {
        return;
      }
      if (!session) return;
      state.activeTest = session;
      updateActiveStrip(session);

      if (["finished", "cancelled", "failed"].indexOf(session.status) !== -1) {
        state.activeTest = null;
        const tone = session.verdict === "PASS" ? "ok" : session.verdict === "FAIL" ? "error" : "warn";
        toast(tone, session.module + " · " + (session.verdict || session.status),
          session.summary || "Test finished.");
        await refresh(true);
        return;
      }
      setTimeout(tick, 700);
    };
    tick();
  }

  function updateActiveStrip(session) {
    const strip = document.getElementById("active-test");
    if (!strip) return;
    const bar = document.getElementById("active-progress");
    if (bar) bar.style.width = (session.progress_percent || 0) + "%";
    const check = document.getElementById("active-check");
    if (check) check.textContent = session.current_check || "waiting for worker…";
    const percent = document.getElementById("active-percent");
    if (percent) percent.textContent = (session.progress_percent || 0) + "%";
    const status = document.getElementById("active-status");
    if (status) status.textContent = session.status;
  }

  async function testAction(action) {
    const active = state.activeTest;
    if (!active) return;
    try {
      await api("/tests/" + active.id + "/" + action, { method: "POST" });
      toast("info", action + " accepted", "Test " + active.id.slice(0, 8));
      pollTest(active.id);
    } catch (error) {
      toast("error", "Cannot " + action, error.message);
    }
  }

  function downloadJson(payload, filename) {
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }

  function downloadHealthReport() {
    if (!state.verdict) return;
    downloadJson({
      generated_at: new Date().toISOString(),
      verdict: state.verdict,
      overview: state.overview,
    }, "werkatos-health-report.json");
    toast("ok", "Report downloaded", "The JSON contains the verdict plus its inventory evidence.");
  }

  function exportInventoryJson() {
    if (!state.overview) return;
    downloadJson(state.overview, "werkatos-inventory.json");
    toast("ok", "Inventory exported", "Full detection payload, including provenance.");
  }

  /* ------------------------------------------------------------- live feed */
  function connectEvents() {
    if (state.es) state.es.close();
    const source = new EventSource(API + "/events");
    state.es = source;

    source.addEventListener("snapshot", (event) => {
      const data = JSON.parse(event.data);
      applyLive(data);
    });

    ["test_queued", "test_started", "test_check", "test_progress", "test_completed", "test_paused", "test_resumed", "test_cancelled"]
      .forEach((name) => {
        source.addEventListener(name, () => {
          if (state.route === "tests" || state.route === "overview") refresh(true);
        });
      });

    source.onerror = () => {
      setOnline(false);
      source.close();
      setTimeout(connectEvents, 4000);
    };
    source.onopen = () => setOnline(true);
  }

  function applyLive(data) {
    setOnline(true);
    pushSeries("cpu", data.cpu_usage_percent);
    if (data.network && data.network.rx_bps !== null) pushSeries("net", data.network.rx_bps / 1024);
    if (data.hottest_celsius !== null && data.hottest_celsius !== undefined) pushSeries("temp", data.hottest_celsius);

    if (state.route !== "overview") return;
    const cpuNode = $("#kpi-cpu");
    if (cpuNode && data.cpu_usage_percent !== null && data.cpu_usage_percent !== undefined) {
      cpuNode.textContent = fmtNumber(data.cpu_usage_percent);
    }
    if (data.per_core_percent && data.per_core_percent.length) {
      const bars = view.querySelectorAll(".core-bar");
      data.per_core_percent.forEach((value, index) => {
        if (bars[index]) bars[index].style.height = Math.max(6, Math.min(100, value)) + "%";
      });
    }
    const tempNode = $("#kpi-temp");
    if (tempNode && data.hottest_celsius !== null && data.hottest_celsius !== undefined) {
      tempNode.textContent = fmtNumber(data.hottest_celsius);
    }
    if (data.network) {
      const rx = $("#rail-net-rx");
      if (rx) rx.textContent = fmtRate(data.network.rx_bps);
      const tx = $("#rail-net-tx");
      if (tx) tx.textContent = fmtRate(data.network.tx_bps);
      const net = $("#kpi-net");
      if (net && data.network.rx_bps !== null) net.textContent = fmtBytes(data.network.rx_bps / 1024, 1);
    }
  }

  function setOnline(online) {
    state.online = online;
    const dot = $("#backend-status .status-dot");
    const text = $("#backend-status .status-text");
    if (dot) dot.dataset.state = online ? "online" : "offline";
    if (text) text.textContent = online ? "Backend connected" : "Backend unreachable";
  }

  /* ------------------------------------------------------------- bootstrap */
  async function refresh(quiet) {
    if (!quiet) {
      if (state.route === "overview") view.innerHTML = skeleton();
    }
    try {
      if (state.route === "overview" || state.route === "hardware" || state.route === "settings") {
        await loadOverview();
      }
      if (state.route === "hardware") await loadTopology();
      if (state.route === "diagnostics") {
        await loadOverview().catch(() => {});
        await loadModules();
      }
      if (state.route === "tests") {
        const payload = await api("/reports");
        state.results = (payload.results || []).concat([]);
      }
      if (state.route === "advisor") await loadAdvisor();
      if (state.route === "packages") await loadPackages();
      if (state.route === "monitoring") await loadMonitoring();
      setOnline(true);
    } catch (error) {
      setOnline(false);
      toast("error", "Backend error", error.message);
    }
    render();
  }

  function boot() {
    buildNav();
    $("#nav").addEventListener("click", (event) => {
      const button = event.target.closest("[data-route]");
      if (button) setRoute(button.dataset.route);
    });
    $("#menu-toggle").addEventListener("click", () => {
      const sidebar = $("#sidebar");
      sidebar.dataset.open = sidebar.dataset.open === "true" ? "false" : "true";
    });
    $("#btn-refresh").addEventListener("click", () => refresh(false));
    $("#search").addEventListener("input", (event) => {
      state.filter = event.target.value.trim();
      if (state.route !== "overview" && state.filter) setRoute("overview");
      else if (state.route === "overview") render();
    });

    window.addEventListener("hashchange", () => {
      setRoute(location.hash.replace("#", "") || "overview");
    });

    const initial = location.hash.replace("#", "") || "overview";
    state.route = TITLES[initial] ? initial : "overview";
    refresh(false);
    connectEvents();

    api("/health")
      .then((health) => {
        setOnline(true);
        const version = $("#version-label");
        if (version) version.textContent = "v" + (health.version || "0.1.0");
        const mid = $("#status-mid");
        if (mid) mid.textContent = "Local API · 127.0.0.1 · schema v" + (health.schema_version || "1");
      })
      .catch(() => setOnline(false));

    setInterval(() => {
      if (state.route === "overview" || state.route === "hardware") {
        loadOverview().then(() => { if (state.route === "overview") render(); }).catch(() => {});
      }
    }, 12000);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
