/* ==========================================================================
   Werkatos icon set — 24×24 grid, 1.7 stroke, duotone accent fills.
   One vocabulary shared by the web dashboard and the Qt/QML frontend so the
   product reads the same everywhere. Never use emoji as an icon.
   ========================================================================== */
(function (global) {
  "use strict";

  const DUO = 'fill="currentColor" stroke="none" opacity="0.14"';

  const ICONS = {
    /* navigation */
    overview:
      `<path ${DUO} d="M3 4.5h7.2v6.2H3zM13.8 4.5H21v6.2h-7.2zM3 13.3h7.2v6.2H3zM13.8 13.3H21v6.2h-7.2z"/>` +
      `<rect x="3" y="4.5" width="7.2" height="6.2" rx="1.6"/><rect x="13.8" y="4.5" width="7.2" height="6.2" rx="1.6"/>` +
      `<rect x="3" y="13.3" width="7.2" height="6.2" rx="1.6"/><rect x="13.8" y="13.3" width="7.2" height="6.2" rx="1.6"/>`,

    hardware:
      `<path ${DUO} d="M9 9h6v6H9z"/>` +
      `<rect x="6.5" y="6.5" width="11" height="11" rx="2.2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/>` +
      `<path d="M10 3v3.5M14 3v3.5M10 17.5V21M14 17.5V21M3 10h3.5M3 14h3.5M17.5 10H21M17.5 14H21"/>`,

    cpu:
      `<rect x="6.5" y="6.5" width="11" height="11" rx="2.2" ${DUO}/>` +
      `<rect x="6.5" y="6.5" width="11" height="11" rx="2.2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/>` +
      `<path d="M10 3v3.5M14 3v3.5M10 17.5V21M14 17.5V21M3 10h3.5M3 14h3.5M17.5 10H21M17.5 14H21"/>`,

    gpu:
      `<path ${DUO} d="M2.5 7.5h19v9h-19z"/>` +
      `<rect x="2.5" y="7.5" width="19" height="9" rx="1.8"/>` +
      `<circle cx="7.6" cy="12" r="2.4"/><circle cx="7.6" cy="12" r="0.7"/>` +
      `<path d="M12.4 9.6h6.2v4.8h-6.2zM5 16.5v2.6M8.6 16.5v2.6M16.6 16.5v2.6"/>`,

    memory:
      `<path ${DUO} d="M3 8h18v7H3z"/>` +
      `<rect x="2.6" y="8" width="18.8" height="7" rx="1.6"/>` +
      `<path d="M6.4 8v7M10.2 8v7M14 8v7M17.8 8v7M5.4 15v3.4M9.2 15v3.4M13 15v3.4M16.8 15v3.4M20.6 15v3.4"/>`,

    storage:
      `<path ${DUO} d="M3.5 6.5h17v11h-17z"/>` +
      `<rect x="3.5" y="6.5" width="17" height="11" rx="2"/>` +
      `<circle cx="8" cy="12" r="2.4"/><circle cx="8" cy="12" r="0.8"/>` +
      `<path d="M13 10h5M13 12.2h5M13 14.4h3.4"/>`,

    battery:
      `<path ${DUO} d="M4 8h13v8H4z"/>` +
      `<rect x="2.5" y="8" width="16.5" height="8" rx="2"/><path d="M21.5 11v2"/>` +
      `<path d="M6.4 10.8v2.4M9.4 10.8v2.4M12.4 10.8v2.4"/>`,

    board:
      `<path ${DUO} d="M3.5 5.5h17v13h-17z"/>` +
      `<rect x="3.5" y="5.5" width="17" height="13" rx="2"/>` +
      `<rect x="9" y="9.4" width="6" height="5.2" rx="1.2"/>` +
      `<path d="M6 9h1.6M6 12h1.6M6 15h1.6M16.4 9H18M16.4 12H18M16.4 15H18M11 6v1.4M13 6v1.4M11 16.6V18M13 16.6V18"/>`,

    firmware:
      `<path ${DUO} d="M7 3.5h10v17H7z"/>` +
      `<rect x="7" y="3.5" width="10" height="17" rx="2"/>` +
      `<rect x="9.4" y="6.6" width="5.2" height="4" rx="0.9"/>` +
      `<path d="M9.6 14h4.8M9.6 16.4h3.2"/>`,

    network:
      `<path ${DUO} d="M12 4.5l3.5 6h-7z"/>` +
      `<circle cx="12" cy="4.6" r="1.9"/><circle cx="6" cy="18.4" r="1.9"/><circle cx="18" cy="18.4" r="1.9"/>` +
      `<path d="M11 6.6L7.2 16.8M13 6.6l3.8 10.2M8 18.4h8"/>`,

    usb:
      `<path ${DUO} d="M12 4v6"/>` +
      `<circle cx="12" cy="3.4" r="1.5"/>` +
      `<path d="M12 5.4v13M12 9l-3.6 2.4M12 11.6l3.6 2.2M12 18.6v.2"/>` +
      `<rect x="10.6" y="17.6" width="2.8" height="3" rx="0.8"/>` +
      `<circle cx="8.4" cy="12.4" r="1.1"/><rect x="14.6" y="13.2" width="2.6" height="2.6" rx="0.6"/>`,

    audio:
      `<path ${DUO} d="M4 9h3l5-4v14l-5-4H4z"/>` +
      `<path d="M4 9h3l5-4v14l-5-4H4zM15.6 8.6a4.6 4.6 0 0 1 0 6.8M18.2 6.4a8 8 0 0 1 0 11.2"/>`,

    display:
      `<path ${DUO} d="M3 4.5h18v11H3z"/>` +
      `<rect x="3" y="4.5" width="18" height="11" rx="1.8"/><path d="M8 19h8M12 15.5V19"/>`,

    cooling:
      `<circle cx="12" cy="12" r="2.2"/>` +
      `<path d="M12 9.8V6.2a2.4 2.4 0 0 1 2.4-2.4 2.4 2.4 0 0 1 .4 4.8L12 12"/>` +
      `<path d="M13.9 13.1l3.1 1.8a2.4 2.4 0 0 1-2.4 4.2 2.4 2.4 0 0 1-2.1-4.3"/>` +
      `<path d="M10.1 13.1l-3.1 1.8a2.4 2.4 0 1 0 2.4 4.2 2.4 2.4 0 0 0 2.1-4.3"/>`,

    input:
      `<path ${DUO} d="M2.5 8.5h19v7h-19z"/>` +
      `<rect x="2.5" y="8.5" width="19" height="7" rx="1.8"/>` +
      `<path d="M5.6 11h.01M8.4 11h.01M11.2 11h.01M14 11h.01M16.8 11h.01M19 11h.01M5.6 13.4h.01M19 13.4h.01M8.4 13.4h6.4"/>`,

    pci:
      `<path ${DUO} d="M3 8h13v8H3z"/>` +
      `<rect x="3" y="8" width="13" height="8" rx="1.4"/>` +
      `<path d="M16 10h2.4M16 14h2.4M5.6 16v3M9 16v3M12.4 16v3M8 11h4"/>`,

    tests:
      `<path ${DUO} d="M9 3.5h6v4H9z"/>` +
      `<path d="M9 3.5h6v4H9zM15 5.5h2.6a1.6 1.6 0 0 1 1.6 1.6v11.8a1.6 1.6 0 0 1-1.6 1.6H6.4a1.6 1.6 0 0 1-1.6-1.6V7.1a1.6 1.6 0 0 1 1.6-1.6H9"/>` +
      `<path d="M8.4 12.4l1.9 1.9 4-4"/>`,

    reports:
      `<path ${DUO} d="M6 3.5h7.5L19 9v11.5H6z"/>` +
      `<path d="M6 3.5h7.5L19 9v11.5H6zM13.5 3.5V9H19"/>` +
      `<path d="M9 13h7M9 16h5"/>`,

    packages:
      `<path ${DUO} d="M12 2.8l8.4 4.4v9.6L12 21.2 3.6 16.8V7.2z"/>` +
      `<path d="M12 2.8l8.4 4.4v9.6L12 21.2 3.6 16.8V7.2zM3.6 7.2L12 11.6l8.4-4.4M12 11.6v9.6"/>`,

    update:
      `<path ${DUO} d="M12 4.5a7.5 7.5 0 1 1-7.2 5.4"/>` +
      `<path d="M20 8.5V4l-2.2 2.2A7.5 7.5 0 1 0 19.5 14"/><path d="M12 8.6v5l3 1.6"/>`,

    recovery:
      `<path ${DUO} d="M12 3.6l7.4 3.2v5.4c0 4.3-3 7.1-7.4 8.6-4.4-1.5-7.4-4.3-7.4-8.6V6.8z"/>` +
      `<path d="M12 3.6l7.4 3.2v5.4c0 4.3-3 7.1-7.4 8.6-4.4-1.5-7.4-4.3-7.4-8.6V6.8z"/>` +
      `<path d="M9 12l2.2 2.2L15.2 10"/>`,

    settings:
      `<circle cx="12" cy="12" r="2.8" ${DUO}/>` +
      `<circle cx="12" cy="12" r="2.8"/>` +
      `<path d="M19.4 14.4a1.5 1.5 0 0 0 .3 1.7l.1.1a1.8 1.8 0 1 1-2.6 2.6l-.1-.1a1.5 1.5 0 0 0-2.5 1v.3a1.8 1.8 0 1 1-3.6 0v-.2a1.5 1.5 0 0 0-1-1.4 1.5 1.5 0 0 0-1.6.3l-.1.1a1.8 1.8 0 1 1-2.6-2.6l.1-.1a1.5 1.5 0 0 0-1-2.5H4a1.8 1.8 0 1 1 0-3.6h.2a1.5 1.5 0 0 0 1.4-1 1.5 1.5 0 0 0-.3-1.6l-.1-.1a1.8 1.8 0 1 1 2.6-2.6l.1.1a1.5 1.5 0 0 0 1.7.3h.1a1.5 1.5 0 0 0 .9-1.4V4a1.8 1.8 0 1 1 3.6 0v.2a1.5 1.5 0 0 0 2.5 1l.1-.1a1.8 1.8 0 1 1 2.6 2.6l-.1.1a1.5 1.5 0 0 0-.3 1.7v.1a1.5 1.5 0 0 0 1.4.9h.3a1.8 1.8 0 1 1 0 3.6h-.2a1.5 1.5 0 0 0-1.4.9z"/>`,

    monitoring:
      `<path ${DUO} d="M3 3.5h18v13H3z"/>` +
      `<rect x="3" y="3.5" width="18" height="13" rx="1.8"/><path d="M6.5 12.5l3-4 2.4 3 2-2.4 3.6 3.4M9 19.5h6"/>`,

    /* status */
    "shield-check":
      `<path ${DUO} d="M12 3.2l7.6 3.3v5.6c0 4.4-3.1 7.4-7.6 8.9-4.5-1.5-7.6-4.5-7.6-8.9V6.5z"/>` +
      `<path d="M12 3.2l7.6 3.3v5.6c0 4.4-3.1 7.4-7.6 8.9-4.5-1.5-7.6-4.5-7.6-8.9V6.5z"/>` +
      `<path d="M8.7 12.1l2.3 2.3 4.3-4.3"/>`,

    "check-circle": `<circle cx="12" cy="12" r="8.4"/><path d="M8.4 12.2l2.4 2.4 4.8-4.9"/>`,
    "x-circle": `<circle cx="12" cy="12" r="8.4"/><path d="M9.2 9.2l5.6 5.6M14.8 9.2l-5.6 5.6"/>`,
    "alert-triangle": `<path d="M12 3.9l8.6 15H3.4z"/><path d="M12 9.4v4.2M12 16.6h.01"/>`,
    "minus-circle": `<circle cx="12" cy="12" r="8.4"/><path d="M8.2 12h7.6"/>`,
    gauge: `<path d="M4.2 17.6a8.6 8.6 0 1 1 15.6 0"/><path d="M12 17.6l3.6-5.2"/><circle cx="12" cy="17.8" r="1.2"/>`,
    activity: `<path d="M3 13h3.4l2.4-5.6 3.4 10.2 2.6-6.2 1.8 1.6H21"/>`,
    zap: `<path d="M13.2 2.6L5.4 13.4h5l-1.6 8 8-11h-5z"/>`,
    clock: `<circle cx="12" cy="12" r="8.4"/><path d="M12 7.8V12l3 1.8"/>`,
    download: `<path d="M12 4.2v9.4M8.6 10.4L12 13.8l3.4-3.4"/><path d="M4.6 16.2v2.2a1.6 1.6 0 0 0 1.6 1.6h11.6a1.6 1.6 0 0 0 1.6-1.6v-2.2"/>`,
    play: `<path d="M8.2 5.4l10.2 6.6-10.2 6.6z"/>`,
    pause: `<path d="M9 5.4v13.2M15 5.4v13.2"/>`,
    stop: `<rect x="6.4" y="6.4" width="11.2" height="11.2" rx="1.6"/>`,
    search: `<circle cx="10.8" cy="10.8" r="6.6"/><path d="M15.8 15.8L20.4 20.4"/>`,
    refresh: `<path d="M20 11.4a8 8 0 1 0-2.4 5.8"/><path d="M20 5.4v6h-6"/>`,
    chevron: `<path d="M9.4 6.2l5.6 5.8-5.6 5.8"/>`,
    database: `<ellipse cx="12" cy="6.2" rx="7.4" ry="2.8"/><path d="M4.6 6.2v11.6c0 1.6 3.3 2.8 7.4 2.8s7.4-1.2 7.4-2.8V6.2"/><path d="M4.6 12c0 1.6 3.3 2.8 7.4 2.8s7.4-1.2 7.4-2.8"/>`,
    file: `<path d="M6.4 3.6h7.2L18.6 8.6v11.8H6.4z"/><path d="M13.6 3.6v5h5"/>`,
    info: `<circle cx="12" cy="12" r="8.4"/><path d="M12 11v5.4M12 7.9h.01"/>`,
    dot: `<circle cx="12" cy="12" r="3"/>`,
  };

  function icon(name, extraClass) {
    const body = ICONS[name] || ICONS.dot;
    const cls = extraClass ? ' class="' + extraClass + '"' : "";
    return '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"' + cls + ">" + body + "</svg>";
  }

  // Which icon represents each hardware component / module.
  const MODULE_ICONS = {
    system: "overview",
    cpu: "cpu",
    gpu: "gpu",
    memory: "memory",
    storage: "storage",
    battery: "battery",
    motherboard: "board",
    firmware: "firmware",
    network: "network",
    usb: "usb",
    audio: "audio",
    display: "display",
    cooling: "cooling",
    input: "input",
    pci: "pci",
    pcie: "pci",
    power: "zap",
  };

  const STATUS_ICONS = {
    ok: "check-circle",
    attention: "alert-triangle",
    fail: "x-circle",
    not_supported: "minus-circle",
    not_tested: "minus-circle",
  };

  const VERDICT_ICONS = {
    no_problems_detected: "shield-check",
    attention_needed: "alert-triangle",
    problem_found: "x-circle",
    not_fully_tested: "info",
  };

  global.WerkatosIcons = { icon, ICONS, MODULE_ICONS, STATUS_ICONS, VERDICT_ICONS };
})(window);
