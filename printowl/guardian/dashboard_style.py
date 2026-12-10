"""Styles for the loopback printowl dashboard."""

CSS = """
:root {
    color-scheme: dark;
    --paper: #27282a;
    --gradient-start: #333436;
    --chrome: #292a2c;
    --surface: #303134;
    --surface-raised: #38393d;
    --surface-inset: #242527;
    --line: #46474d;
    --control-border: #7e7c87;
    --ink: #faf9fc;
    --muted: #c1bec8;
    --accent: #9955ff;
    --accent-strong: #d5b0ff;
    --accent-soft: #30243d;
    --accent-border: #6d4d92;
    --accent-button: #6638b3;
    --accent-button-hover: #7546c5;
    --focus: #c9a1ff;
    --progress-track: #24212a;
    --warn-ink: #ffd18a;
    --warn-wash: #393025;
    --warn-border: #826035;
    --bad-ink: #ffabb6;
    --bad-wash: #3d282e;
    --bad-border: #91535f;
    --radius: 16px;
    --sidebar: 214px;
    font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic",
        "Noto Sans KR", sans-serif;
    color: var(--ink);
    background: var(--paper);
}

*, *::before, *::after { box-sizing: border-box; }
body { margin: 0; min-width: 0; font-size: 15px; line-height: 1.6; word-break: keep-all; overflow-wrap: anywhere; }
button, select, textarea, input { font: inherit; }
a { color: var(--accent-strong); text-underline-offset: 3px; }
h1, h2, h3, p, dl, dd, ul { margin: 0; }
p + p { margin-top: 8px; }
[hidden] { display: none !important; }
:focus-visible { outline: 3px solid var(--focus); outline-offset: 3px; }
.skip-link { position: fixed; inset: 12px auto auto 12px; z-index: 5; padding: 10px 15px; background: var(--surface); border-radius: 8px; transform: translateY(-180%); }
.skip-link:focus { transform: translateY(0); }

.app-shell { display: grid; min-height: 100vh; grid-template-columns: var(--sidebar) minmax(0, 1fr); }
.sidebar {
    position: sticky;
    inset-block-start: 0;
    display: flex;
    flex-direction: column;
    gap: 30px;
    min-height: 100vh;
    max-height: 100vh;
    padding: 26px 16px 20px;
    align-self: start;
    background: var(--chrome);
    border-inline-end: 1px solid var(--line);
    overflow-y: auto;
}
.brand { display: flex; align-items: center; gap: 10px; padding: 0 7px; color: var(--ink); text-decoration: none; }
.brand strong { font-size: 23px; font-weight: 750; letter-spacing: -.04em; line-height: 1.1; }
.brand-owl {
    display: block;
    width: 40px;
    height: 40px;
    flex: 0 0 auto;
    border-radius: 9px;
}
.side-nav ul { display: grid; gap: 4px; padding: 0; list-style: none; }
.nav-link {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 43px;
    padding: 8px 11px;
    border-radius: 9px;
    color: var(--muted);
    text-decoration: none;
    font-weight: 620;
    white-space: nowrap;
}
.nav-link:hover { color: var(--ink); background: var(--surface-raised); }
.nav-link[aria-current="page"] { background: var(--accent-soft); color: var(--accent-strong); font-weight: 720; }
.nav-link[aria-current="page"] .nav-icon { color: var(--accent); }
.nav-icon { display: grid; place-items: center; width: 20px; height: 20px; flex: 0 0 20px; font-size: 16px; line-height: 1; }

.workspace { min-width: 0; background: linear-gradient(155deg, var(--gradient-start), var(--paper) 76%); }
.topbar {
    min-height: 67px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px clamp(20px, 4vw, 48px);
    background: var(--chrome);
    border-block-end: 1px solid var(--line);
}
.topbar-context { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 12px; min-width: 0; font-weight: 650; }
.topbar-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; min-width: 0; max-width: 100%; }
.topbar-actions form { margin: 0; }
.source-control { display: flex; align-items: center; gap: 8px; max-width: 100%; }
.source-control label { color: var(--muted); font-size: 13px; font-weight: 620; white-space: nowrap; }
.source-control select { min-width: 0; max-width: min(27ch, 100%); }
.source-control button { flex-shrink: 0; }

.content { width: min(100%, 1352px); min-width: 0; margin-inline: auto; padding: 32px clamp(20px, 4vw, 48px) 44px; }
.page-heading { display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 9px 18px; margin-bottom: 23px; }
.page-title { color: var(--ink); font-size: clamp(27px, 3.15vw, 37px); font-weight: 760; line-height: 1.16; letter-spacing: -.035em; }
.dashboard-primary, .dashboard-support, .view-grid { display: grid; gap: 16px; min-width: 0; }
.dashboard-primary { grid-template-columns: minmax(0, 1.55fr) minmax(275px, 1fr); align-items: stretch; }
.dashboard-support { grid-template-columns: repeat(4, minmax(0, 1fr)); margin-top: 16px; }
.view-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }
.content > :is(.view-grid, .dashboard-support, .panel, .details-panel) + :is(.view-grid, .panel, .details-panel) { margin-top: 16px; }
.wide { grid-column: 1 / -1; }

.panel, .metric-card, .view-grid > section, .content > section.wide, .details-panel {
    min-width: 0;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 20px;
    box-shadow: 0 3px 8px #0002;
}
.job-hero-top { display: flex; justify-content: space-between; gap: 10px 14px; }
.panel-title, .view-grid h2, #lan-panel h2 { font-size: 17px; font-weight: 710; line-height: 1.4; letter-spacing: -.02em; }
.view-grid h2, #lan-panel h2 { margin-bottom: 13px; }
.panel-subtitle { color: var(--muted); font-size: 13px; margin-top: 3px; }
.panel h3, .view-grid h3 { font-size: 14px; margin-top: 15px; margin-bottom: 6px; }
.status-pill, .badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 8px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 660;
    line-height: 1.4;
}
.status-pill {
    background: var(--tone-wash, var(--accent-soft));
    color: var(--tone-ink, var(--accent-strong));
    border: 1px solid var(--tone-border, var(--accent-border));
    flex: 0 0 auto;
}
.pill-dot, .status-pill.tone-ok:not(:has(.pill-dot))::before {
    display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: currentColor;
}
.tone-ok { --tone-ink: var(--accent-strong); --tone-wash: var(--accent-soft); --tone-border: var(--accent-border); }
.tone-ok .pill-dot { color: var(--accent); }
.status-pill.tone-ok:not(:has(.pill-dot))::before { content: ""; color: var(--accent); }
.tone-warn { --tone-ink: var(--warn-ink); --tone-wash: var(--warn-wash); --tone-border: var(--warn-border); }
.tone-bad { --tone-ink: var(--bad-ink); --tone-wash: var(--bad-wash); --tone-border: var(--bad-border); }
.tone-neutral { --tone-ink: var(--muted); --tone-wash: var(--surface-inset); --tone-border: var(--line); }

.job-hero {
    padding: clamp(21px, 3.15vw, 33px);
    background: radial-gradient(ellipse at 92% 0%, #3d3547, transparent 68%), var(--surface);
}
.job-hero-top { flex-wrap: wrap; align-items: center; }
.job-hero-top .panel-title { font-size: 19px; }
.progress-line { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 8px; margin-block: 27px 10px; }
.progress-caption { margin-top: 7px; color: var(--muted); font-size: 12px; }
.progress-number {
    color: var(--ink);
    font-size: clamp(43px, 6vw, 70px);
    font-variant-numeric: tabular-nums;
    font-weight: 770;
    line-height: .98;
    letter-spacing: -.06em;
}
.progress-unit { color: var(--ink); font-size: clamp(21px, 3.6vw, 30px); font-weight: 670; line-height: 1; }
:is(.progress-track, .print-bar) {
    display: block; appearance: none; -webkit-appearance: none;
    width: 100%; height: 9px; background: var(--progress-track);
    color: var(--accent); border: 1px solid var(--line); border-radius: 999px; overflow: hidden;
}
:is(.progress-track, .print-bar)::-webkit-progress-bar { background: var(--progress-track); border-radius: 999px; }
:is(.progress-track, .print-bar)::-webkit-progress-value { background: var(--accent); border-radius: 999px; }
:is(.progress-track, .print-bar)::-moz-progress-bar { background: var(--accent); border-radius: 999px; }
.job-stats {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 106px), 1fr));
    gap: 12px;
    margin-top: 24px;
    padding-top: 17px;
    border-top: 1px solid var(--line);
}
.job-stat { min-width: 0; }
.job-stat dt, .metric-label { color: var(--muted); font-size: 13px; font-weight: 610; }
.job-stat dd { margin-top: 4px; font-size: 15px; font-weight: 690; font-variant-numeric: tabular-nums; }

.alert-card { display: flex; flex-direction: column; padding: clamp(19px, 2.4vw, 25px); }
.alert-card > .panel-heading { margin-bottom: 14px; }
.alert-body {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-items: start;
    gap: 10px 12px;
    border-radius: 11px;
    padding: 15px;
    background: var(--tone-wash, var(--surface-inset));
    border: 1px solid var(--tone-border, var(--line));
}
.alert-icon {
    display: grid;
    place-items: center;
    width: 29px;
    height: 29px;
    color: var(--tone-ink, var(--accent-strong));
    background: #ffffff0d;
    border-radius: 8px;
    font-weight: 750;
    line-height: 1;
}
.alert-title { color: var(--tone-ink, var(--ink)); font-size: 15px; font-weight: 730; margin-top: 2px; }
.alert-detail { color: var(--muted); font-size: 14px; margin-top: 4px; }

.metric-card { padding: 15px 18px; }
.metric-label { display: block; }
.metric-value { display: block; margin-block: 4px; font-size: clamp(18px, 2vw, 25px); font-weight: 730; line-height: 1.22; letter-spacing: -.035em; font-variant-numeric: tabular-nums; }
.metric-card:is(.tone-ok, .tone-warn, .tone-bad) .metric-value { color: var(--tone-ink); }

.badge { background: var(--surface-inset); color: var(--muted); }
.b-ok, .b-info { color: var(--accent-strong); background: var(--accent-soft); }
.b-warn { color: var(--warn-ink); background: var(--warn-wash); }
.b-bad { color: var(--bad-ink); background: var(--bad-wash); }
.note { color: var(--muted); font-size: 13px; margin-block: 9px; }
.banner { padding: 10px 13px; margin-block: 0 14px; border: 1px solid var(--accent-border); border-radius: 9px; background: var(--accent-soft); color: var(--accent-strong); font-size: 13px; }
.banner[role="alert"], .banner.warn { background: var(--bad-wash); color: var(--bad-ink); border-color: var(--bad-border); }
.banner[role="status"]:empty { display: none; }
#refresh-feedback { margin-block: 12px 0; }
.details-panel { margin-top: 16px; padding: 0; }
.details-panel > summary { padding: 14px 20px; border-radius: inherit; }
.details-panel[open] > summary { margin-bottom: 0; }
details + details { margin-top: 10px; }
summary { cursor: pointer; color: var(--ink); font-weight: 680; }
summary:hover { color: var(--accent-strong); }
details[open] > summary { margin-bottom: 12px; }
.detail-stack { display: grid; grid-template-columns: minmax(0, 1fr); gap: 17px; padding: 0 20px 20px; }
.detail-stack > section + section { border-top: 1px solid var(--line); padding-top: 17px; }
.detail-stack h2 { margin-bottom: 10px; font-size: 16px; }
.detail-stack h3 { margin-block: 12px 5px; font-size: 14px; }
:is(.view-grid, .detail-stack) p { max-width: 86ch; }
.kv { display: grid; grid-template-columns: clamp(13ch, 28%, 28ch) minmax(0, 1fr); gap: 8px 16px; font-size: 14px; }
.kv dt { color: var(--muted); }
.kv dd { min-width: 0; }
ul.checks { padding: 0; list-style: none; font-size: 14px; }
ul.checks li { padding: 3px 0; }
ul.checks li::before { content: "✓ "; color: var(--accent-strong); }
ul.checks li.fail::before { content: "✗ "; color: var(--bad-ink); }

.table-scroll { max-width: 100%; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; color: var(--ink); font-size: 14px; }
th, td { padding: 10px 8px; text-align: start; vertical-align: top; border-block-end: 1px solid var(--line); overflow-wrap: anywhere; }
th { color: var(--muted); font-size: 13px; font-weight: 680; }
tr:last-child > :is(th, td) { border-block-end: 0; }
thead th { background: var(--surface-inset); }
code { padding: 2px 4px; border-radius: 4px; color: var(--ink); background: var(--surface-inset); font-size: 12px; font-family: ui-monospace, Menlo, monospace; }

button, .button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    min-height: 38px;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 7px 12px;
    background: var(--accent-button);
    color: var(--ink);
    font-size: 13px;
    font-weight: 670;
    text-decoration: none;
    text-align: center;
    cursor: pointer;
}
button:hover, .button:hover { background: var(--accent-button-hover); color: var(--ink); }
button.sec, .button.secondary, .topbar-actions button { color: var(--accent-strong); background: var(--surface); border-color: var(--control-border); }
button.sec:hover, .button.secondary:hover, .topbar-actions button:hover { color: var(--accent-strong); background: var(--accent-soft); }
button:disabled { opacity: .58; cursor: not-allowed; }
input:not([type="hidden"]), select, textarea { min-height: 37px; min-width: 0; padding: 7px 9px; border: 1px solid var(--control-border); border-radius: 7px; background: var(--surface-inset); color: var(--ink); font-size: 14px; }
textarea { min-height: 90px; resize: vertical; font-family: ui-monospace, Menlo, monospace; }
input::placeholder, textarea::placeholder { color: var(--muted); }
form.inline { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 156px), 1fr)); align-items: end; gap: 11px; margin-top: 13px; }
form.inline label { display: grid; gap: 4px; color: var(--muted); font-size: 13px; font-weight: 620; min-width: 0; }
form.inline :is(input, select, textarea) { width: 100%; }
form.inline input[type="hidden"] { display: none; }
form.inline > div { align-self: end; }
form.inline + form { margin-top: 12px; }

@media (max-width: 1024px) {
    :root { --sidebar: 184px; }
    .dashboard-primary { grid-template-columns: minmax(0, 1fr) minmax(0, .82fr); }
    .job-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 800px) {
    .app-shell { display: block; }
    .sidebar { position: static; min-height: 0; max-height: none; gap: 10px; padding: 13px 16px 10px; border-inline-end: 0; border-block-end: 1px solid var(--line); }
    .brand { align-self: flex-start; padding: 0 2px; }
    .brand strong { font-size: 21px; }
    .brand-owl { width: 32px; height: 32px; border-radius: 7px; }
    .side-nav ul { display: flex; flex-wrap: wrap; gap: 5px; }
    .nav-link { min-height: 36px; gap: 5px; padding: 6px 9px; font-size: 13px; }
    .nav-icon { width: 16px; height: 16px; flex-basis: 16px; }
    .topbar { min-height: 55px; padding: 8px 16px; }
    .content { padding: 23px 16px 32px; }
    .page-heading { margin-bottom: 17px; }
    .dashboard-primary, .view-grid { grid-template-columns: minmax(0, 1fr); }
    .dashboard-primary, .dashboard-support, .view-grid { gap: 12px; }
    .dashboard-support { margin-top: 12px; }
    .panel, .metric-card, .view-grid > section { padding: 16px; }
    .job-hero { padding: 22px; }
    :is(.view-grid, .detail-stack) section > table { display: block; max-width: 100%; overflow-x: auto; }
    :is(.view-grid, .detail-stack) table :is(th, td) { min-width: 9ch; }
}
@media (max-width: 700px) {
    .dashboard-support { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 480px) {
    .nav-icon { display: none; }
    .topbar { flex-wrap: wrap; }
    .topbar-actions { justify-content: flex-start; }
    .topbar-context { font-size: 13px; }
    .source-control select { max-width: 100%; }
    .progress-line { margin-top: 20px; }
    .job-stats { margin-top: 18px; }
    .details-panel > summary { padding-inline: 16px; }
    .detail-stack { padding-inline: 16px; }
    .kv { grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr); gap: 8px 12px; }
}
@media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration: .01ms !important; scroll-behavior: auto !important; transition-duration: .01ms !important; }
}
"""
