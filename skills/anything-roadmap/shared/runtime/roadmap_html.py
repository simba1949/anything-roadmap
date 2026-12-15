"""Build and read the single-file learning map page.

The page is a static, offline document: no remote assets, no raw HTML from the
Markdown body, and the exact Markdown bytes travel as non-executable Base64
data so the export can restore them byte for byte.  Every node, Claim and
dependency carries a data attribute so verify_render can prove coverage.
"""

from __future__ import annotations

import base64
from bisect import bisect_right
import hashlib
import html
from io import BytesIO
import json
import re
from urllib.parse import urlsplit
from zipfile import ZipFile, ZipInfo

from roadmap_document import ClaimBlock, MapDocument, NodeEntry
from roadmap_markdown import (
    collect_table_blocks as _collect_table_blocks,
    is_table_separator as _is_table_separator,
    parse_inline as _parse_inline,
    render_inline_tokens as _render_inline_tokens,
    split_table_row as _split_table_row,
    valid_https_host as _valid_https_host,
)
from roadmap_runtime import FEATURES, InputError
from web_evidence import _ordered_children_map, root_module_map

HTML_FEATURES = FEATURES

LEGACY_RUNTIME_SCRIPT_SHA256 = "881D2A28FD00F6433E6616A0F55A4478132AB2E2AAE6F0960D1123CCE7D9D5C9"
HISTORICAL_RUNTIME_SCRIPT_HASHES = frozenset(
    {
        "C0AA252580057E962885E473E670413CB8E6B541D636C53522DA019AB81CD1F5",
        "6AF580AD555621C3650AFB2DA43FA4ECD4AB57D52F8F05F29C519CA651A7E0AE",
        "EEB32F5C6137570F586C286C0E1C63301FA62BFED613EB77E9C1F1E335B9CAC2",
        "315DC9E97EE9A51A13A5E1CD0B62DE97DD03F2419754ACDF830E2A77A1512138",
        "E146B6DE3CC4B1F09E5914D065D2F50F7CED75B3FE44595D5C81393D045E196F",
        "1F4CC86CFBF30B7CFCDD522ACD07EFA958C2F59C8BA5FA52CA4BFA26FEEF31BC",
    }
)


def csp_for_script_hex(digest_hex: str) -> str:
    b64 = base64.b64encode(bytes.fromhex(digest_hex)).decode("ascii")
    return (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
        "script-src 'sha256-%s'; base-uri 'none'; form-action 'none'"
        % b64
    )

LEGACY_CSP = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

STYLE = """
:root,
:root[data-theme="dark"] {
  color-scheme: dark;
  --canvas: #0b0f14;
  --surface: #111720;
  --surface-raised: #161e29;
  --surface-muted: #1c2635;
  --ink: #edf2f7;
  --ink-soft: #c0ccdc;
  --muted: #8496ad;
  --line: #222e3f;
  --line-strong: #32435b;
  --accent: #38d9a9;
  --accent-strong: #63e6be;
  --accent-soft: rgba(56, 217, 169, .12);
  --accent-border: rgba(56, 217, 169, .30);
  --btn-ink: #071310;
  --success: #4ade80;
  --warn: #fbbf24;
  --danger: #f87171;
  --shadow: 0 20px 55px rgba(0, 0, 0, .48);
  --shadow-soft: 0 10px 28px rgba(0, 0, 0, .28);
  --radius-sm: 7px;
  --radius-md: 11px;
  --page-width: 84rem;
  --page-gutter: clamp(1rem, 4vw, 3.5rem);
  --display: "Aptos Display", "Segoe UI Variable Display", "Noto Sans SC",
             "Source Han Sans SC", "PingFang SC", "Microsoft YaHei",
             system-ui, sans-serif;
  --sans: "Aptos", "Segoe UI Variable", "Noto Sans SC", "Source Han Sans SC",
          "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  --mono: "Cascadia Code", "SFMono-Regular", Consolas, "Liberation Mono", monospace;
}
:root[data-theme="light"] {
  color-scheme: light;
  --canvas: #f5f6f3;
  --surface: #fcfcfa;
  --surface-raised: #ffffff;
  --surface-muted: #ebefe9;
  --ink: #162026;
  --ink-soft: #37464f;
  --muted: #596964;
  --line: #d6dfd7;
  --line-strong: #9aa8a0;
  --accent: #0b6e5f;
  --accent-strong: #075347;
  --accent-soft: rgba(11, 110, 95, .09);
  --accent-border: rgba(11, 110, 95, .26);
  --btn-ink: #ffffff;
  --success: #1f7a5c;
  --warn: #b45309;
  --danger: #b24331;
  --shadow: 0 18px 45px rgba(23, 36, 39, .11);
  --shadow-soft: 0 8px 24px rgba(23, 36, 39, .07);
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  min-width: 0;
  background: var(--canvas);
  color: var(--ink);
  font: 1rem/1.72 var(--sans);
  overflow-wrap: break-word;
}
::selection { background: var(--accent-soft); color: var(--ink); }
a { color: var(--accent); text-decoration-thickness: .08em; text-underline-offset: .18em; }
a:hover { color: var(--accent-strong); }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 3px; }
button, input { font: inherit; }
button {
  min-height: 40px;
  padding: .46rem .85rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  color: var(--ink);
  font-size: .84rem;
  font-weight: 560;
  cursor: pointer;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease, transform .16s ease;
}
button:hover { border-color: var(--accent-border); background: var(--accent-soft); color: var(--accent-strong); }
button:active { transform: translateY(1px); }
.skip {
  position: fixed;
  left: -999px;
  top: .75rem;
  z-index: 80;
  padding: .7rem 1rem;
  background: var(--surface-raised);
  color: var(--ink);
  box-shadow: var(--shadow);
}
.skip:focus { left: .75rem; }

header#overview {
  border-bottom: 1px solid var(--line);
  background:
    radial-gradient(ellipse 68% 48% at 14% 0%, color-mix(in srgb, var(--accent) 9%, transparent), transparent 68%),
    var(--canvas);
}
[data-roadmap-view="home"] body,
[data-roadmap-view="study"] body {
  display: flex;
  flex-direction: column;
  min-height: 100dvh;
}
[data-roadmap-view="home"] #overview {
  flex: 1;
  display: grid;
  align-content: center;
}
[data-roadmap-view="study"] .layout {
  flex: 1;
  width: 100%;
  align-items: stretch;
}
html[data-roadmap-view="home"] :is(.layout, footer, #location, #search, #drawer-open),
[data-roadmap-view="study"] #overview { display: none; }
[hidden] { display: none !important; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 5;
  background: color-mix(in srgb, var(--surface) 92%, transparent);
  backdrop-filter: blur(12px);
  display: flex;
  min-height: 58px;
  padding: .45rem max(var(--page-gutter), calc((100% - var(--page-width)) / 2 + var(--page-gutter)));
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  border-bottom: 1px solid var(--line);
}
.topbar-location {
  display: flex;
  align-items: center;
  gap: .75rem;
  max-width: min(48%, 34rem);
  min-width: 0;
}
.brand {
  flex: 0 1 auto;
  min-width: 0;
  color: var(--ink);
  font-size: 1rem;
  font-weight: 760;
  letter-spacing: -.015em;
  text-decoration: none;
  overflow-wrap: anywhere;
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: .55rem;
  flex-wrap: wrap;
}
#location {
  min-width: 0;
  overflow: hidden;
  padding-left: .75rem;
  border-left: 1px solid var(--line-strong);
  color: var(--muted);
  font-size: .8rem;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.topbar > .toolbar { flex: 0 1 31rem; }
#drawer-open { display: none; }
#export-open, #drawer-open, #theme-toggle { min-height: 44px; }
#overview, #domain-map, #content, #learning-path, #dependencies, .node { scroll-margin-top: 7.5rem; }
#progress-summary {
  padding-top: .75rem;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font: 600 .76rem/1.4 var(--mono);
}
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1.24fr) minmax(20rem, 1fr);
  grid-template-areas: "intro index" "stats index" "details index";
  grid-template-rows: auto auto auto;
  align-items: start;
  gap: 1.45rem clamp(2rem, 5vw, 4.5rem);
  padding: clamp(1.8rem, 3.6vw, 3.2rem) var(--page-gutter);
  width: 100%;
  max-width: var(--page-width);
  margin: 0 auto;
}
.hero > * { min-width: 0; }
.hero-copy { grid-area: intro; }
.hero-label, .section-kicker, .node-kind {
  margin: 0 0 .7rem;
  color: var(--accent);
  font: 700 .73rem/1.35 var(--mono);
  letter-spacing: .12em;
  text-transform: uppercase;
}
h1 {
  margin: 0;
  font: 760 clamp(2.55rem, 4.8vw, 4.15rem)/1.05 var(--display);
  letter-spacing: -.045em;
  text-wrap: balance;
  overflow-wrap: anywhere;
}
.hero-edition {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: .5rem .75rem;
  margin: .75rem 0 0;
  color: var(--muted);
  font: 600 .75rem/1.45 var(--mono);
}
.hero-edition span {
  padding: .12rem .55rem;
  border: 1px solid var(--accent-border);
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.hero-goal {
  max-width: 58ch;
  margin: 1.15rem 0 0;
  color: var(--ink-soft);
  font-size: .98rem;
  line-height: 1.72;
  text-wrap: pretty;
}
.hero-goal p { margin: 0 0 .6rem; }
.hero-goal p:last-child { margin-bottom: 0; }
.hero-action {
  display: inline-flex;
  min-height: 44px;
  align-items: center;
  gap: .55rem;
  margin-top: 1.35rem;
  padding: .68rem 1.38rem;
  border: 1px solid color-mix(in srgb, var(--accent-strong) 45%, transparent);
  border-radius: var(--radius-sm);
  background: var(--accent);
  color: var(--btn-ink);
  font-size: .92rem;
  font-weight: 720;
  white-space: nowrap;
  text-decoration: none;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .24), 0 6px 18px rgba(0, 0, 0, .28);
  transition: background-color .16s ease, transform .16s ease;
}
.hero-action::after {
  content: "→";
  font-family: var(--mono);
  transition: transform .16s ease;
}
.hero-action:hover { background: var(--accent-strong); color: var(--btn-ink); transform: translateY(-1px); }
.hero-action:hover::after { transform: translateX(3px); }
.hero-action:active { transform: translateY(0); }
.hero-details {
  grid-area: details;
  color: var(--muted);
  font-size: .8rem;
}
.hero-details summary { width: fit-content; padding: .48rem .2rem; cursor: pointer; }
.hero-meta {
  display: flex;
  flex-wrap: wrap;
  gap: .6rem 1.2rem;
  margin: .25rem 0 0;
}
.hero-meta div { min-width: 0; }
.hero-meta dt { font-weight: 650; }
.hero-meta dd {
  margin: 0;
  color: var(--ink-soft);
  overflow-wrap: anywhere;
}
.usage-note { margin: .6rem 0 0; }
.module-index {
  grid-area: index;
  border: 1px solid var(--line);
  border-top: 2px solid var(--accent);
  border-radius: var(--radius-md);
  background: var(--surface);
  padding: 1.25rem 1.35rem 1.1rem;
  box-shadow: var(--shadow-soft);
}
.module-index h2 {
  margin: 0 0 .85rem;
  font-family: var(--display);
  font-size: 1.05rem;
  font-weight: 700;
  line-height: 1.4;
  letter-spacing: -.015em;
  color: var(--ink);
}
.module-rail {
  max-height: 29rem;
  overflow: auto;
  padding: 2px;
  scrollbar-width: thin;
}
#domain-map {
  border: 0;
  border-radius: 0;
  background: transparent;
  padding: 0;
  box-shadow: none;
}
#domain-map > h2 {
  margin: 0 0 1.35rem;
  padding-bottom: .9rem;
  border-bottom: 1px solid var(--line);
  font: 730 clamp(1.6rem, 2.6vw, 2.15rem)/1.2 var(--display);
  letter-spacing: -.028em;
}
#domain-map .module-rail {
  max-height: none;
  overflow: visible;
  padding: 0;
}
.module-rail ol { margin: 0; padding: 0; list-style: none; }
.module-rail li + li { border-top: 1px solid var(--line); }
.module-map-link {
  display: grid;
  grid-template-columns: 2.1rem minmax(0, 1fr) auto;
  align-items: start;
  gap: .18rem .85rem;
  min-height: 52px;
  padding: .82rem .45rem;
  border-radius: var(--radius-sm);
  color: var(--ink);
  text-decoration: none;
  transition: background-color .16s ease, border-color .16s ease, color .16s ease, transform .16s ease;
}
a.module-map-link:hover { background: var(--accent-soft); color: var(--accent-strong); }
.module-map-number {
  grid-row: 1 / span 2;
  display: grid;
  place-items: center;
  width: 2.1rem;
  height: 2.1rem;
  border: 1px solid var(--accent-border);
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--accent-strong);
  font: 700 .78rem/1 var(--mono);
}
.module-map-title { font-size: .96rem; font-weight: 680; line-height: 1.42; overflow-wrap: anywhere; }
.module-map-meta { grid-column: 2; color: var(--muted); font: .73rem/1.45 var(--mono); }
a.module-map-link::after {
  grid-column: 3;
  grid-row: 1 / span 2;
  align-self: center;
  width: .42rem;
  height: .42rem;
  margin: 0 .45rem;
  border: solid var(--accent);
  border-width: 1.5px 1.5px 0 0;
  transform: rotate(45deg);
  transition: transform .16s ease;
  content: "";
}
a.module-map-link:hover::after { transform: translateX(3px) rotate(45deg); }
#domain-map .module-rail ol {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: .95rem;
}
#domain-map .module-rail li {
  min-width: 0;
}
#domain-map .module-rail li + li {
  border-top: 0;
}
#domain-map .module-rail li:first-child:nth-last-child(odd) {
  grid-column: 1 / -1;
}
#domain-map a.module-map-link {
  height: 100%;
  padding: 1.2rem 1.3rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-raised);
  box-shadow: var(--shadow-soft);
}
#domain-map .module-rail li:first-child:nth-last-child(odd) a.module-map-link {
  border-color: var(--accent-border);
  background: linear-gradient(135deg, var(--accent-soft), var(--surface-raised) 56%);
}
#domain-map a.module-map-link:hover {
  border-color: var(--accent-border);
  background: color-mix(in srgb, var(--accent-soft) 68%, var(--surface-raised));
  transform: translateY(-2px);
}
#domain-map .module-map-title {
  font-size: 1.03rem;
  font-weight: 700;
}
.stats-shell h2, .sidebar-title, .main-heading {
  margin: 0 0 .75rem;
  color: var(--muted);
  font-size: .74rem;
  font-weight: 700;
  letter-spacing: .1em;
  text-transform: uppercase;
}
.stats-shell {
  grid-area: stats;
  padding: 1rem 1.2rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface);
}
.stats {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: .65rem;
}
.stats div {
  display: flex;
  flex-direction: column-reverse;
  justify-content: flex-end;
  gap: .24rem;
  min-width: 0;
}
.stats div + div {
  padding-left: .65rem;
  border-left: 1px solid var(--line);
}
.stats .count {
  display: block;
  color: var(--muted);
  font: 560 .72rem/1.35 var(--sans);
}
.stats strong {
  color: var(--ink);
  font: 700 1.28rem/1.15 var(--mono);
  font-variant-numeric: tabular-nums;
}
.layout {
  display: grid;
  grid-template-columns: 17.5rem minmax(0, 1fr);
  align-items: start;
  max-width: var(--page-width);
  margin: 0 auto;
}
#sidebar {
  position: sticky;
  top: 58px;
  max-height: calc(100dvh - 58px);
  overflow: auto;
  padding: 1.4rem 1.05rem 3rem 1.25rem;
  border-right: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface) 65%, var(--canvas));
  scrollbar-width: thin;
}
#sidebar-links {
  display: grid;
  gap: .28rem;
  padding-bottom: 1.05rem;
  margin-bottom: 1.2rem;
  border-bottom: 1px solid var(--line);
}
#sidebar-links a {
  padding: .5rem .72rem;
  border-left: 2px solid transparent;
  border-radius: var(--radius-sm);
  font-size: .9rem;
  font-weight: 560;
}
#sidebar-links a:hover {
  background: var(--surface-muted);
  color: var(--ink);
}
#sidebar-links a.current {
  border-left-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-strong);
  font-weight: 680;
}
.nav-node { min-width: 0; }
.nav-node .nav-code { color: var(--muted); font: .71rem/1.45 var(--mono); }
.module-nav > li > .module-nav-toggle {
  position: relative;
  display: grid;
  grid-template-columns: 6ch minmax(0, 1fr) 1ch;
  gap: .45rem;
  padding: .68rem .45rem;
  border-radius: var(--radius-sm);
}
.module-nav > li > .module-nav-toggle:hover {
  background: var(--surface-muted);
  color: var(--ink);
}
.child-list {
  display: grid;
  gap: .45rem;
  margin: 1.15rem 0 1.4rem;
  padding: 0;
  list-style: none;
}
.child-list li { margin: 0; }
.child-list a {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: .75rem;
  padding: .72rem 1rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  color: var(--ink);
  font-size: .92rem;
  font-weight: 580;
  text-decoration: none;
  overflow-wrap: anywhere;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease;
}
.child-list a::after {
  content: "→";
  flex: 0 0 auto;
  color: var(--accent);
  font-family: var(--mono);
}
.child-list a:hover {
  border-color: var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.sidebar-block + .sidebar-block {
  margin-top: 1.6rem;
  padding-top: 1.3rem;
  border-top: 1px solid var(--line);
}
nav ul { margin: 0; padding: 0; list-style: none; }
nav a {
  color: var(--ink-soft);
  text-decoration: none;
  transition: color .16s ease, background-color .16s ease;
}
nav a:hover { color: var(--accent); }
nav a[aria-expanded]::after {
  content: "+";
  float: right;
  color: var(--muted);
  font: 700 .9rem/1 var(--mono);
}
nav a[aria-expanded="true"]::after { content: "−"; }
.module-nav { display: grid; gap: .38rem; }
.module-nav > li {
  border-bottom: 1px solid var(--line);
  padding-bottom: .22rem;
}
.module-nav > li > a {
  display: block;
  padding: .68rem .45rem;
  font-size: .88rem;
  font-weight: 630;
  line-height: 1.45;
}
.module-nav > li > a.current {
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.module-topics {
  margin: .2rem 0 .45rem .5rem;
  padding: .15rem 0 .25rem .65rem;
  border-left: 1px solid var(--line);
}
.module-topics[hidden] { display: none; }
.nav-children {
  display: block;
  margin: .1rem 0 .55rem .55rem;
  padding-left: .85rem;
  border-left: 1px solid var(--line);
}
.nav-children[hidden] { display: none; }
.topic-list { display: grid; gap: .18rem; }
.nav-node {
  display: block;
  padding: .42rem .55rem;
  border-radius: var(--radius-sm);
  font-size: .8rem;
  line-height: 1.48;
  overflow-wrap: anywhere;
}
.topic-list .nav-node:hover {
  background: var(--surface-muted);
  color: var(--ink);
}
.nav-node.current {
  color: var(--accent-strong);
  font-weight: 680;
}
.topic-list .nav-node.current {
  background: var(--accent-soft);
}
.nav-node.current::before {
  content: "";
  display: inline-block;
  width: .36rem;
  height: .36rem;
  margin-right: .45rem;
  border-radius: 50%;
  background: var(--accent);
  vertical-align: .1em;
}
.module-nav-toggle.current::before {
  position: absolute;
  inset-inline-start: -.35rem;
  inset-block-start: 1.12rem;
  margin: 0;
}
.nav-node[data-learned="true"] {
  border-left: 2px solid var(--success);
}
.topic-nav-toggle {
  padding-right: 1.4rem;
}
.module-progress-note {
  margin: .2rem 0 .4rem;
  font-family: var(--mono);
  font-size: .72rem;
}
.nav-hint, .meta, .count, .source-note {
  color: var(--muted);
  font-size: .78rem;
}
.nav-hint { margin: .3rem 0 .65rem; line-height: 1.55; }

main#content {
  min-width: 0;
  padding: 2.2rem clamp(1.25rem, 4vw, 3.8rem) 4.5rem;
}
.content-shell { width: min(100%, 56rem); margin: 0 auto; }
#search {
  position: relative;
  min-width: 0;
  flex: 1 1 12rem;
}
.search { display: grid; }
#search-results:not([hidden]) {
  position: absolute;
  inset: 100% 0 auto auto;
  width: min(28rem, calc(100vw - 2rem));
  max-height: 48dvh;
  overflow: auto;
  padding: .65rem;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--surface);
  box-shadow: var(--shadow);
}
.search input {
  min-width: 0;
  min-height: 44px;
  padding: .48rem .85rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  color: var(--ink);
  font-size: .88rem;
  outline: none;
  transition: border-color .16s ease, box-shadow .16s ease;
}
.search input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.search input::placeholder { color: var(--muted); opacity: 1; }
#search-count {
  display: block;
  margin-bottom: .4rem;
  font-family: var(--mono);
}
#search-results { margin-top: .75rem; }
#search-results ul { display: grid; gap: .45rem; margin: 0; padding: 0; list-style: none; }
#search-results a {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: .35rem .75rem;
  align-items: center;
  padding: .7rem .8rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--ink);
  text-decoration: none;
}
#search-results a:hover,
#search-results a.is-active,
#search-results a[aria-selected="true"] {
  border-color: var(--accent);
  background: var(--accent-soft);
}
#search-results a[aria-selected="true"] {
  outline: 2px solid var(--accent-border);
}
#search-results mark {
  padding: 0 .14em;
  border-radius: 3px;
  background: var(--accent-soft);
  color: var(--accent-strong);
  font-weight: 700;
}
.result-snippet {
  grid-column: 1 / -1;
  color: var(--muted);
  font-size: .78rem;
  line-height: 1.48;
  overflow-wrap: anywhere;
}
.result-kind, .result-id {
  color: var(--accent);
  font: 650 .68rem/1.3 var(--mono);
  letter-spacing: .03em;
}
.result-title { min-width: 0; font-weight: 620; }
.content-heading {
  display: flex;
  align-items: end;
  justify-content: space-between;
  gap: 1.2rem;
  margin: 0 0 1.2rem;
  padding-bottom: 1.1rem;
  border-bottom: 1px solid var(--line-strong);
}
.content-heading h2 {
  margin: 0;
  font: 700 clamp(1.8rem, 3.2vw, 2.75rem)/1.14 var(--display);
  letter-spacing: -.035em;
  text-wrap: balance;
}
.content-heading p {
  max-width: 23rem;
  margin: 0;
  color: var(--muted);
  font-size: .82rem;
  text-align: right;
}
.node {
  position: relative;
  min-width: 0;
}
.node[data-node-type="module"],
.node[data-node-type="topic"],
.node[data-node-type="knowledge_point"] {
  margin: 0;
  padding: 0;
}
.node-header h2,
.node-header h3,
.node-header h4 {
  margin: 0;
  min-width: 0;
  color: var(--ink);
  font-family: var(--display);
  font-weight: 730;
  letter-spacing: -.025em;
  text-wrap: balance;
}
.node-header h2 {
  font-size: clamp(1.7rem, 2.8vw, 2.35rem);
  line-height: 1.18;
}
.node-header h3,
.node-header h4 {
  font-size: clamp(1.38rem, 2.2vw, 1.85rem);
  line-height: 1.24;
}
.node:target,
.node.hit {
  outline: 0;
}
.node.workspace-active {
  margin-top: 0;
}
.node-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding-bottom: 1.05rem;
  border-bottom: 1px solid var(--line);
}
.node-kicker {
  display: flex;
  align-items: center;
  gap: .6rem;
  margin-bottom: .55rem;
  color: var(--accent);
  font: 700 .71rem/1.35 var(--mono);
  letter-spacing: .09em;
  text-transform: uppercase;
}
.node-kind {
  margin: 0;
  color: inherit;
}
.node-id {
  padding: .18rem .52rem;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-raised);
  color: var(--muted);
  font: 550 .67rem/1.3 var(--mono);
  letter-spacing: 0;
  text-transform: none;
}
.node-tools {
  display: flex;
  flex: 0 0 auto;
  gap: .45rem;
  flex-wrap: wrap;
}
.node-tools button {
  min-height: 36px;
  padding: .38rem .78rem;
  border-color: var(--line);
  background: var(--surface-raised);
  color: var(--ink-soft);
  font-size: .78rem;
  font-weight: 560;
}
.node-tools .progress-toggle[aria-pressed="true"] {
  border-color: color-mix(in srgb, var(--success) 48%, transparent);
  background: color-mix(in srgb, var(--success) 13%, var(--surface-raised));
  color: var(--success);
}
.node-tools .progress-toggle[aria-pressed="true"]::before { content: "✓ "; }
.node-meta {
  display: flex;
  gap: .45rem;
  flex-wrap: wrap;
  margin: .9rem 0 0;
}
.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: .3rem;
  flex-wrap: wrap;
  padding: .22rem .6rem;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-raised);
  color: var(--muted);
  font: 580 .7rem/1.45 var(--mono);
}
.meta-link {
  color: var(--accent);
  font-weight: 620;
  text-decoration: none;
}
.meta-link:hover {
  color: var(--accent-strong);
  text-decoration: underline;
}
.outcome-panel {
  margin: 1.15rem 0 1.4rem;
  padding: 1rem 1.2rem;
  border: 1px solid var(--accent-border);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-md);
  background: var(--accent-soft);
}
.outcome-label, .claim-label {
  margin: 0 0 .4rem;
  color: var(--accent-strong);
  font: 700 .7rem/1.35 var(--mono);
  letter-spacing: .08em;
  text-transform: uppercase;
}
ul.outcomes { margin: 0; padding-left: 1.15rem; color: var(--ink); }
ul.outcomes li { padding-left: .25rem; }
.node-body {
  max-width: none;
  margin-top: 1.35rem;
  color: var(--ink-soft);
  font-size: 1rem;
  line-height: 1.84;
}
.node-body > p,
.node-body > ul,
.node-body > ol,
.node-body > blockquote,
.node-body > .node-subheading {
  max-width: 70ch;
}
.node-body > :first-child { margin-top: 0; }
.node-body > :last-child { margin-bottom: 0; }
.node-body p { margin: 0 0 1.1rem; }
.node-body strong { color: var(--ink); font-weight: 700; }
.node-body ul,
.node-body ol {
  margin: .75rem 0 1.15rem;
  padding-left: 1.35rem;
}
.node-body li { margin: .4rem 0; padding-left: .2rem; }
.node-body blockquote {
  margin: 1.1rem 0;
  padding: .85rem 1.1rem;
  border: 1px solid var(--accent-border);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--ink-soft);
}
.node-body code,
td code,
.claim code,
dialog code {
  padding: .14em .42em;
  border: 1px solid var(--line);
  border-radius: 5px;
  background: var(--surface-muted);
  color: var(--accent-strong);
  font: .86em/1.5 var(--mono);
  overflow-wrap: anywhere;
}
.code-block {
  max-width: 100%;
  margin: 1.1rem 0 1.35rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface);
  overflow: hidden;
}
.code-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: .5rem;
  padding: .35rem .85rem;
  border-bottom: 1px solid var(--line);
  background: var(--surface-muted);
  color: var(--muted);
  font: 600 .72rem/1.3 var(--mono);
}
.code-lang {
  text-transform: lowercase;
}
.code-copy {
  min-height: 30px;
  padding: .2rem .62rem;
  font-size: .72rem;
}
.node-body pre,
.claim pre {
  max-width: 100%;
  margin: 1.1rem 0 1.35rem;
  padding: 1.1rem 1.25rem;
  overflow-x: auto;
  overscroll-behavior-inline: contain;
  scrollbar-gutter: stable;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--ink);
}
.code-block pre {
  margin: 0;
  border: 0;
  border-radius: 0;
}
.node-body pre code,
.claim pre code {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: .82rem;
  white-space: pre;
}
.table-scroll {
  max-width: 100%;
  margin: 1rem 0 1.35rem;
  overflow-x: auto;
  overscroll-behavior-inline: contain;
  scrollbar-gutter: stable;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
}
.table-scroll table {
  width: 100%;
  min-width: 42rem;
  border-collapse: collapse;
  font-size: .82rem;
  line-height: 1.58;
}
.table-scroll th,
.table-scroll td {
  padding: .68rem .72rem;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  text-align: left;
  vertical-align: top;
}
.table-scroll th:last-child,
.table-scroll td:last-child { border-right: 0; }
.table-scroll tr:last-child td { border-bottom: 0; }
.table-scroll th {
  background: var(--surface-muted);
  color: var(--ink);
  font-weight: 720;
}
.table-scroll tbody tr:nth-child(even) td { background: color-mix(in srgb, var(--surface) 68%, var(--surface-muted)); }
.table-scroll th:first-child,
.table-scroll td:first-child {
  position: sticky;
  left: 0;
  z-index: 1;
  background: var(--surface-raised);
  box-shadow: 1px 0 0 var(--line);
}
.table-scroll th:first-child {
  background: var(--surface-muted);
  z-index: 2;
}
.table-scroll tbody tr:nth-child(even) td:first-child {
  background: color-mix(in srgb, var(--surface-raised) 88%, var(--surface-muted));
}
.source-link {
  border-bottom: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
  overflow-wrap: anywhere;
  text-decoration: none;
}
.node-link-grid {
  display: grid;
  gap: .6rem;
  margin-top: 1.45rem;
  padding: 1rem 1.2rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface);
}
.node-links {
  display: flex;
  gap: .45rem;
  align-items: center;
  flex-wrap: wrap;
  margin: 0;
  color: var(--muted);
  font-size: .78rem;
}
.node-links strong { color: var(--ink-soft); font-weight: 640; }
.node-link-chip {
  display: inline-flex;
  padding: .22rem .58rem;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-raised);
  color: var(--accent);
  font: .7rem/1.45 var(--mono);
  text-decoration: none;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease;
}
.node-link-chip:hover {
  border-color: var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.claim-panel {
  max-width: none;
  margin: 1.55rem 0 0;
  padding: 1.05rem 1.2rem;
  border: 1px solid var(--line);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-md);
  background: var(--surface-raised);
}
.claim-label { color: var(--accent); }
ul.claims { margin: 0; padding: 0; list-style: none; }
ul.claims li {
  padding: .5rem 0;
  color: var(--ink-soft);
  font-size: .88rem;
  line-height: 1.65;
}
ul.claims li + li { border-top: 1px solid var(--line); }

.workspace-panel {
  min-width: 0;
}
.workspace-panel > h2 {
  margin: 0 0 1rem;
  font-size: clamp(1.45rem, 2.5vw, 2rem);
  letter-spacing: -.025em;
}
.path-intro, .dependency-intro {
  max-width: 60ch;
  margin: -.35rem 0 1.2rem;
  color: var(--muted);
  font-size: .84rem;
}
ol.path {
  display: grid;
  gap: .55rem;
  margin: 0;
  padding: 0;
  list-style: none;
  counter-reset: learning-path;
}
ol.path li {
  display: grid;
  grid-template-columns: 2.6rem minmax(0, 1fr) auto;
  gap: .8rem;
  align-items: center;
  min-height: 3.45rem;
  margin: 0;
  padding: .55rem .8rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  counter-increment: learning-path;
}
ol.path li::before {
  content: counter(learning-path, decimal-leading-zero);
  color: var(--accent);
  font: 700 .72rem/1 var(--mono);
}
ol.path li[data-learned="true"] {
  border-color: color-mix(in srgb, var(--success) 42%, var(--line));
}
.path-status {
  padding: .1rem .45rem;
  border: 1px solid color-mix(in srgb, var(--success) 45%, transparent);
  border-radius: 999px;
  background: color-mix(in srgb, var(--success) 12%, var(--surface-raised));
  color: var(--success);
  font: 600 .7rem/1.3 var(--mono);
}
#domain-map a.module-map-link[data-learned="true"] {
  border-color: color-mix(in srgb, var(--success) 48%, var(--line));
}
ol.path a { color: var(--ink); font-weight: 620; text-decoration: none; }
ol.path a:hover { color: var(--accent); }
ul.deps {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: .5rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
ul.deps li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: .55rem;
  align-items: center;
  padding: .65rem .75rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  color: var(--ink-soft);
  font: .72rem/1.5 var(--mono);
}
.dep-arrow {
  display: inline-grid;
  width: 1.55rem;
  height: 1.55rem;
  place-items: center;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent);
}
footer {
  display: flex;
  align-items: center;
  gap: .7rem;
  flex-wrap: wrap;
  padding: .95rem max(var(--page-gutter), calc((100% - var(--page-width)) / 2 + var(--page-gutter)));
  border-top: 1px solid var(--line);
  background: var(--surface);
}
footer .count { margin-right: auto; }
.to-top {
  display: inline-flex;
  min-height: 38px;
  align-items: center;
  padding: .38rem .85rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
  color: var(--ink);
  font-size: .82rem;
  font-weight: 560;
  text-decoration: none;
  transition: border-color .16s ease, background-color .16s ease, color .16s ease;
}
.to-top:hover { border-color: var(--accent-border); background: var(--accent-soft); color: var(--accent-strong); }

dialog {
  width: min(58rem, calc(100vw - 2rem));
  max-height: min(88vh, 62rem);
  padding: 0;
  overflow: auto;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--ink);
  box-shadow: var(--shadow);
}
dialog::backdrop { background: rgba(3, 9, 11, .66); backdrop-filter: blur(3px); }
dialog > h2 {
  position: sticky;
  top: 0;
  z-index: 2;
  margin: 0;
  padding: 1.2rem 1.4rem .8rem;
  border-bottom: 1px solid var(--line);
  background: var(--surface);
  font-size: 1.45rem;
  line-height: 1.3;
}
#node-dialog-body { padding: 0 1.4rem; }
#node-dialog > h2 { display: flex; justify-content: space-between; align-items: start; gap: .6rem; }
#node-dialog-title { min-width: 0; overflow-wrap: anywhere; }
.download-preview { overflow-wrap: anywhere; }
#node-dialog-body .node {
  margin: 0;
  padding: 1.25rem 0;
  border: 0;
}
#node-dialog-body .node::before { display: none; }
#node-dialog-body .node-tools,
#node-dialog-body .node-kicker,
#node-dialog-body .node-header > h2,
#node-dialog-body .node-header > h3,
#node-dialog-body .node-header > h4 { display: none; }
#node-dialog-body .node-meta { display: none; }
#export-dialog { width: min(40rem, calc(100vw - 2rem)); padding: 1.25rem; }
#export-dialog > h2 { position: static; padding: 0 0 .8rem; background: transparent; }
.dialog-actions {
  display: flex;
  gap: .6rem;
  flex-wrap: wrap;
  padding: 1rem 1.4rem 1.3rem;
}
#export-dialog .dialog-actions { padding: 1rem 0 0; }
#directory-dialog {
  width: min(22rem, calc(100vw - 2rem));
  height: 100dvh;
  max-height: 100dvh;
  margin: 0 auto 0 0;
  border-radius: 0;
  overscroll-behavior: contain;
}
#directory-dialog #sidebar { padding: 1rem; border: 0; }
#directory-dialog > h2 { display: flex; justify-content: space-between; align-items: center; }

@media (max-width: 1180px) {
  .layout { grid-template-columns: 15rem minmax(0, 1fr); }
  .stats { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .stats div + div { padding-left: 0; border-left: 0; }
  ul.deps { grid-template-columns: 1fr; }
}
@media (max-width: 1080px) {
  .layout { display: block; }
  #sidebar {
    position: static;
    max-height: none;
    padding: 1.1rem 1rem;
    border-right: 0;
    border-bottom: 1px solid var(--line);
    background: var(--surface);
  }
  [data-drawer-ready] #drawer-open { display: inline-flex; align-items: center; }
  [data-drawer-ready] .layout > #sidebar { display: none; }
  .sidebar-block + .sidebar-block { margin-top: 1rem; padding-top: .9rem; }
  #sidebar .nav-node { min-height: 44px; }
  main#content { padding-top: 1.2rem; }
}
@media (max-width: 820px) {
  [data-roadmap-view="home"] #overview { align-content: start; }
  .hero {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas: "intro" "stats" "index" "details";
    grid-template-rows: auto;
  }
  #domain-map .module-rail ol { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  body { font-size: 0.9375rem; }
  .topbar { display: block; padding: .5rem 1rem; }
  .topbar-location { max-width: none; min-height: 27px; }
  .brand { max-width: 52%; overflow: hidden; font-size: .85rem; white-space: nowrap; text-overflow: ellipsis; }
  .toolbar {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    gap: .4rem;
    margin-top: .45rem;
  }
  #search { position: relative; grid-column: 1 / -1; grid-row: 1; flex-basis: auto; }
  .search input { width: 100%; min-height: 44px; padding: .36rem .48rem; }
  #search-results:not([hidden]) { inset: calc(100% + .3rem) 0 auto; width: auto; margin-top: 0; }
  #drawer-open { grid-column: 1; grid-row: 2; }
  #export-open { grid-column: 2; grid-row: 2; justify-self: start; }
  #theme-toggle { grid-column: 3; grid-row: 2; }
  #export-open, #drawer-open, #theme-toggle { padding: .36rem .55rem; white-space: nowrap; }
  #theme-toggle { font-size: .78rem; }
  .hero { gap: .95rem; padding: 1.35rem var(--page-gutter) .9rem; }
  h1 { font-size: clamp(2.25rem, 10vw, 3.35rem); }
  .hero-goal { font-size: .97rem; }
  .hero-details summary { min-height: 44px; }
  .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  #sidebar { padding: 1rem .8rem; }
  main#content { padding: 1rem .8rem 3rem; }
  #search-results a { grid-template-columns: auto minmax(0, 1fr); }
  .result-id { grid-column: 1 / -1; }
  .code-copy { min-height: 36px; }
  .content-heading { display: block; }
  .content-heading p { margin-top: .55rem; text-align: left; }
  .node[data-node-type="module"] { margin-top: 0; }
  .node[data-node-type="topic"],
  .node[data-node-type="knowledge_point"] {
    margin-left: 0;
    padding-left: 0;
  }
  .node-header { display: block; }
  .node-tools { margin-top: .8rem; }
  .node-tools button { min-height: 44px; flex: 1 1 auto; }
  .node-body { font-size: 1rem; line-height: 1.8; }
  .table-scroll { margin-right: -.35rem; }
  .table-scroll table { min-width: 36rem; }
  ol.path li { grid-template-columns: 2rem minmax(0, 1fr); }
  ol.path li .count { grid-column: 2; }
  ul.deps li { grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); }
  footer { align-items: stretch; }
  footer .count { flex-basis: 100%; margin: 0 0 .4rem; }
  footer button, .to-top { flex: 1 1 auto; justify-content: center; }
  dialog { width: calc(100vw - 1rem); max-height: 92vh; }
  dialog > h2 { padding: 1rem; }
  #node-dialog-body { padding: 0 1rem; }
  .dialog-actions { padding: .8rem 1rem 1rem; }
  .dialog-actions button { flex: 1 1 100%; }
}
@media (max-width: 380px) {
  .stats strong { font-size: 1.18rem; }
  .node[data-node-type="knowledge_point"] { margin-left: 0; }
  .node-id { display: none; }
}
.node-subheading {
  margin: 1.15rem 0 .45rem;
  font-size: 1rem;
  font-weight: 700;
  color: var(--ink);
}
.claim-trace {
  margin-top: .4rem;
  font-size: .84rem;
  color: var(--muted);
}
.claim-trace summary {
  cursor: pointer;
  color: var(--ink-soft);
}
.claim-badge {
  display: inline-block;
  margin-right: .4rem;
  padding: .08rem .42rem;
  border-radius: 999px;
  font-size: .74rem;
  font-weight: 600;
  border: 1px solid var(--line-strong);
  background: var(--surface-muted);
  color: var(--ink-soft);
}
.claim-badge[data-status="VERIFIED"] {
  border-color: var(--accent-border);
  color: var(--accent-strong);
}
.claim-badge[data-status="PARTIALLY_VERIFIED"],
.claim-badge[data-status="OUTDATED"] {
  border-color: color-mix(in srgb, var(--warn) 48%, transparent);
  color: var(--warn);
}
.claim-badge[data-status="UNVERIFIED"] {
  border-style: dashed;
  color: var(--muted);
}
.claim-badge[data-status="DISPUTED"],
.claim-badge[data-status="CONFLICTING"],
.claim-badge[data-status="CONTRADICTED"],
.claim-badge[data-status="UNSUPPORTED"] {
  border-color: color-mix(in srgb, var(--danger) 48%, transparent);
  background: color-mix(in srgb, var(--danger) 10%, var(--surface-muted));
  color: var(--danger);
}
.claim-sources {
  margin: .35rem 0 0;
  padding-left: 1.1rem;
}
.claim-sources li { margin: .2rem 0; }
.charter-panel {
  margin: 1rem 0;
  padding: .9rem 1rem;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-raised);
}
.charter-pre-panel {
  border-left: 3px solid var(--accent);
}
.charter-post-panel {
  border-left: 3px solid var(--line-strong);
}
.charter-label {
  margin: 0 0 .5rem;
  font-size: .78rem;
  font-weight: 700;
  letter-spacing: .04em;
  color: var(--accent-strong);
  text-transform: uppercase;
}
.charter-note {
  margin: 0 0 .55rem;
  font-size: .78rem;
  color: var(--muted);
}
.charter-item { margin: .5rem 0; font-size: .92rem; color: var(--ink-soft); }
.charter-item ul { margin: .35rem 0 0; padding-left: 1.15rem; }
.charter-check {
  display: flex;
  align-items: flex-start;
  gap: .5rem;
  cursor: pointer;
}
.charter-check-input {
  flex: 0 0 auto;
  width: 1.05rem;
  height: 1.05rem;
  margin-top: .28rem;
  accent-color: var(--accent);
  cursor: pointer;
}
.charter-check-input:checked + .charter-check-text {
  color: var(--success);
}
.charter-rubric { margin-top: .25rem; font-size: .86rem; color: var(--muted); }
.deferred-panel {
  margin-top: 1.25rem;
  padding: .85rem 1rem;
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-md);
  background: var(--surface);
}
.deferred-panel summary { cursor: pointer; font-weight: 600; color: var(--ink-soft); }
.deferred-panel ul { margin: .5rem 0 0; padding-left: 1.1rem; color: var(--muted); }
.dep-link { color: var(--ink); text-decoration: none; border-bottom: 1px solid var(--line-strong); }
.dep-link:hover, .dep-link:focus-visible { color: var(--accent-strong); border-bottom-color: var(--accent); }
.path-pager {
  display: flex;
  flex-wrap: wrap;
  gap: .5rem;
  justify-content: space-between;
  margin-top: .6rem;
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  *, *::before, *::after {
    scroll-behavior: auto !important;
    transition: none !important;
    animation: none !important;
  }
}
"""

SCRIPT = """
(function () {
  var articles = Array.prototype.slice.call(document.querySelectorAll('.node[data-node-id]'));
  var input = document.getElementById('search-input');
  var count = document.getElementById('search-count');
  var list = document.getElementById('search-results');
  var payloadNode = document.getElementById('learning-map-source');
  var payload = null;
  try { payload = payloadNode ? JSON.parse(payloadNode.textContent) : null; } catch (error) { payload = null; }
  var mapId = document.documentElement.getAttribute('data-roadmap-map-id') || 'map';
  var THEME_KEY = 'anything-roadmap:theme';
  var PROGRESS_KEY = 'anything-roadmap:progress:' + mapId;
  var CHARTER_KEY = 'anything-roadmap:charter:' + mapId;
  var memStore = Object.create(null);
  function readStore(key) {
    try {
      var val = window.localStorage.getItem(key);
      return val !== null ? val : (Object.prototype.hasOwnProperty.call(memStore, key) ? memStore[key] : null);
    } catch (error) {
      return Object.prototype.hasOwnProperty.call(memStore, key) ? memStore[key] : null;
    }
  }
  function writeStore(key, value) {
    memStore[key] = String(value);
    try { window.localStorage.setItem(key, value); } catch (error) { /* memory fallback active */ }
  }
  function readJsonStore(key) {
    try { return JSON.parse(readStore(key) || '{}') || {}; } catch (error) { return {}; }
  }
  function readProgress() { return readJsonStore(PROGRESS_KEY); }
  function isClickOutsideDialog(dialog, event) {
    var rect = dialog.getBoundingClientRect();
    return (
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom
    );
  }
  var index = articles.map(function (node) {
    var bodyEl = node.querySelector('.node-body');
    var rawBody = bodyEl ? bodyEl.textContent : node.textContent;
    return {
      id: node.getAttribute('data-node-id'),
      type: node.getAttribute('data-node-type'),
      title: (node.querySelector('.node-header h2,.node-header h3,.node-header h4') || {}).textContent || '',
      text: node.textContent || '',
      bodyText: String(rawBody || '').replace(/\\s+/g, ' ').trim(),
      fullText: String(node.textContent || '').replace(/\\s+/g, ' ').trim(),
      node: node
    };
  });
  var byId = Object.create(null);
  var byAnchor = Object.create(null);
  index.forEach(function (item) { byId[item.id] = item; byAnchor[item.node.id] = item; });
  var workspacePanels = Array.prototype.slice.call(document.querySelectorAll('[data-workspace-panel]'));
  var workspaceLinks = Array.prototype.slice.call(document.querySelectorAll('#sidebar-links a'));
  var navExpanders = Array.prototype.slice.call(document.querySelectorAll('[data-nav-toggle]'));
  var moduleExpanders = navExpanders.filter(function (item) {
    return item.getAttribute('data-nav-level') === 'module';
  });
  var activeWorkspaceView = 'domain-map';
  var activeWorkspaceNode = null;
  function setNavExpanded(expander, expanded) {
    if (!expander) { return; }
    expander.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    var group = document.getElementById(expander.getAttribute('aria-controls') || '');
    if (group) { group.hidden = !expanded; }
  }
  function clearNodeNavigationState() {
    navExpanders.forEach(function (expander) { setNavExpanded(expander, false); });
    Array.prototype.forEach.call(document.querySelectorAll('[data-nav-target]'), function (link) {
      link.classList.remove('current');
      link.removeAttribute('aria-current');
    });
  }
  function showWorkspace(view, nodeId) {
    activeWorkspaceView = view;
    activeWorkspaceNode = view === 'node' ? nodeId : null;
    workspacePanels.forEach(function (panel) {
      var active;
      if (panel.hasAttribute('data-workspace-node')) {
        active = view === 'node' && panel.getAttribute('data-workspace-node') === nodeId;
      } else if (view === 'node') {
        active = panel.getAttribute('data-workspace-panel') === 'nodes';
      } else {
        active = panel.getAttribute('data-workspace-panel') === view;
      }
      panel.hidden = !active;
    });
    articles.forEach(function (article) {
      var active = view === 'node' && article.id === 'node-' + nodeId;
      article.hidden = !active;
      article.classList.toggle('workspace-active', active);
    });
    workspaceLinks.forEach(function (link) {
      var active = view !== 'node' && link.hash === '#' + view;
      link.classList.toggle('current', active);
      if (active) { link.setAttribute('aria-current', 'page'); }
      else { link.removeAttribute('aria-current'); }
    });
    if (view !== 'node') { clearNodeNavigationState(); }
  }
  function expanderFor(nodeId) {
    for (var i = 0; i < navExpanders.length; i += 1) {
      if (navExpanders[i].getAttribute('data-node-id') === nodeId) { return navExpanders[i]; }
    }
    return null;
  }
  function parentItem(item) {
    var parentId = item && item.node.getAttribute('data-parent-id');
    return parentId && byId[parentId] ? byId[parentId] : null;
  }
  function ancestorPath(item) {
    var path = [];
    var parent = parentItem(item);
    while (parent) {
      path.unshift(parent);
      parent = parentItem(parent);
    }
    return path;
  }
  function expandAncestors(nodeId) {
    var item = byId[nodeId];
    if (!item) { return; }
    var path = ancestorPath(item);
    var expandedIds = Object.create(null);
    path.forEach(function (ancestor) { expandedIds[ancestor.id] = true; });
    expandedIds[item.id] = true;
    navExpanders.forEach(function (expander) {
      var targetId = expander.getAttribute('data-node-id');
      setNavExpanded(expander, !!(targetId && expandedIds[targetId]));
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-nav-target]'), function (link) {
      var target = link.getAttribute('data-nav-target');
      var current = target === nodeId || path.some(function (ancestor) { return ancestor.id === target; });
      link.classList.toggle('current', current);
      if (target === nodeId) { link.setAttribute('aria-current', 'location'); }
      else { link.removeAttribute('aria-current'); }
    });
    locationLabel.textContent = path.concat(item).map(function (entry) { return entry.title; }).join(' / ');
  }

  var locationLabel = document.getElementById('location');
  var sidebar = document.getElementById('sidebar');
  var layout = sidebar.parentNode;
  var drawer = document.getElementById('directory-dialog');
  var drawerButton = document.getElementById('drawer-open');
  var narrow = window.matchMedia('(max-width: 1080px)');
  var navigatingFromDrawer = false;
  function syncDrawer() {
    if (narrow.matches) {
      drawer.appendChild(sidebar);
    } else {
      if (drawer.open) { drawer.close(); }
      layout.prepend(sidebar);
    }
  }
  if (typeof drawer.showModal === 'function') {
    document.documentElement.setAttribute('data-drawer-ready', '');
    syncDrawer();
    narrow.addEventListener('change', syncDrawer);
    drawerButton.addEventListener('click', function () {
      navigatingFromDrawer = false;
      drawer.showModal();
      drawerButton.setAttribute('aria-expanded', 'true');
    });
    document.getElementById('drawer-close').addEventListener('click', function () { drawer.close(); });
    drawer.addEventListener('close', function () {
      drawerButton.setAttribute('aria-expanded', 'false');
      if (!navigatingFromDrawer && narrow.matches) { drawerButton.focus({ preventScroll: true }); }
    });
    drawer.addEventListener('click', function (event) {
      if (event.target === drawer && event.detail > 0 && isClickOutsideDialog(drawer, event)) { drawer.close(); }
    });
  }

  var searchRoot = document.getElementById('search');
  var searchTimer = null;
  var activeSearchIndex = -1;
  var searchClosed = false;
  function cancelSearchTimer() {
    if (searchTimer) {
      window.clearTimeout(searchTimer);
      searchTimer = null;
    }
  }
  function appendHighlightedText(parent, text, query) {
    if (!text) { return; }
    if (!query) {
      parent.appendChild(document.createTextNode(text));
      return;
    }
    var lower = text.toLowerCase();
    var qLen = query.length;
    var cursor = 0;
    while (cursor < text.length) {
      var pos = lower.indexOf(query, cursor);
      if (pos === -1) {
        parent.appendChild(document.createTextNode(text.slice(cursor)));
        break;
      }
      if (pos > cursor) {
        parent.appendChild(document.createTextNode(text.slice(cursor, pos)));
      }
      var mark = document.createElement('mark');
      mark.textContent = text.slice(pos, pos + qLen);
      parent.appendChild(mark);
      cursor = pos + qLen;
    }
  }
  function extractSnippet(item, query) {
    var source = item.bodyText || item.fullText || '';
    if (!source) { return ''; }
    var lower = source.toLowerCase();
    var pos = query ? lower.indexOf(query) : -1;
    if (pos === -1 && item.fullText && item.fullText !== source) {
      var fullPos = query ? item.fullText.toLowerCase().indexOf(query) : -1;
      if (fullPos !== -1) {
        source = item.fullText;
        pos = fullPos;
      }
    }
    if (pos === -1) {
      return source.length > 84 ? source.slice(0, 84) + '…' : source;
    }
    var start = Math.max(0, pos - 24);
    var end = Math.min(source.length, pos + query.length + 56);
    return (start > 0 ? '…' : '') + source.slice(start, end) + (end < source.length ? '…' : '');
  }
  function getResultLinks() {
    return list ? Array.prototype.slice.call(list.querySelectorAll('a[data-jump-node-id]')) : [];
  }
  function setActiveSearchIndex(nextIndex) {
    var links = getResultLinks();
    if (!links.length) {
      activeSearchIndex = -1;
      if (input) { input.removeAttribute('aria-activedescendant'); }
      return;
    }
    activeSearchIndex = nextIndex;
    links.forEach(function (el, idx) {
      var selected = idx === activeSearchIndex;
      el.classList.toggle('is-active', selected);
      el.setAttribute('aria-selected', selected ? 'true' : 'false');
      if (selected) {
        if (input && el.id) { input.setAttribute('aria-activedescendant', el.id); }
        el.scrollIntoView({ block: 'nearest' });
      }
    });
    if (activeSearchIndex < 0 && input) { input.removeAttribute('aria-activedescendant'); }
  }
  function closeSearchResults() {
    cancelSearchTimer();
    searchClosed = true;
    if (list) { list.hidden = true; }
    setActiveSearchIndex(-1);
  }
  function search(term) {
    var query = (term || '').trim().toLowerCase();
    var hits = [];
    index.forEach(function (item) {
      var hit = !query || item.title.toLowerCase().indexOf(query) !== -1 ||
                item.id.toLowerCase().indexOf(query) !== -1 ||
                item.text.toLowerCase().indexOf(query) !== -1;
      item.node.classList.toggle('hit', !!query && hit);
      if (hit) { hits.push(item); }
    });
    if (count) {
      if (!query) {
        count.textContent = index.length + ' 个节点';
      } else if (hits.length > 40) {
        count.textContent = '仅展示前 40 条，共 ' + hits.length + ' 条（总 ' + index.length + ' 个节点）';
      } else {
        count.textContent = hits.length + ' / ' + index.length;
      }
    }
    if (!list) { return hits; }
    var items = list.querySelector('ul');
    items.replaceChildren();
    setActiveSearchIndex(-1);
    if (!query) {
      list.hidden = true;
      return hits;
    }
    list.hidden = false;
    hits.slice(0, 40).forEach(function (item, idx) {
      var li = document.createElement('li');
      var link = document.createElement('a');
      var kind = document.createElement('span');
      var title = document.createElement('span');
      var id = document.createElement('span');
      link.id = 'search-opt-' + idx;
      link.href = '#' + item.node.id;
      link.setAttribute('data-jump-node-id', item.id);
      link.setAttribute('aria-selected', 'false');
      kind.className = 'result-kind';
      kind.textContent = item.type === 'module' ? '模块' :
        (item.type === 'topic' ? '主题' : '知识点');
      title.className = 'result-title';
      appendHighlightedText(title, item.title, query);
      id.className = 'result-id';
      appendHighlightedText(id, item.id, query);
      link.appendChild(kind);
      link.appendChild(title);
      link.appendChild(id);
      var snippetText = extractSnippet(item, query);
      if (snippetText) {
        var snippet = document.createElement('span');
        snippet.className = 'result-snippet';
        appendHighlightedText(snippet, snippetText, query);
        link.appendChild(snippet);
      }
      li.appendChild(link);
      items.appendChild(li);
    });
    return hits;
  }
  if (input) {
    function flushSearchTimer() {
      if (searchTimer) {
        cancelSearchTimer();
        if (!searchClosed) { search(input.value); }
      }
    }
    input.addEventListener('input', function () {
      cancelSearchTimer();
      searchClosed = false;
      var wasFocused = document.activeElement === input;
      searchTimer = window.setTimeout(function () {
        searchTimer = null;
        if (searchClosed) { return; }
        if (wasFocused && searchRoot && !searchRoot.contains(document.activeElement)) { return; }
        if (searchRoot && document.activeElement && document.activeElement !== document.body &&
            document.activeElement !== document.documentElement && !searchRoot.contains(document.activeElement)) {
          return;
        }
        search(input.value);
      }, 90);
    });
    input.addEventListener('focus', function () {
      searchClosed = false;
      if (input.value.trim()) { search(input.value); }
    });
    input.addEventListener('click', function () {
      searchClosed = false;
      if (list && list.hidden && input.value.trim()) { search(input.value); }
    });
    input.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        searchClosed = false;
        flushSearchTimer();
        if (list && list.hidden && input.value.trim()) { search(input.value); }
        var links = getResultLinks();
        if (!links.length || !list || list.hidden) { return; }
        event.preventDefault();
        var next = event.key === 'ArrowDown'
          ? (activeSearchIndex + 1) % links.length
          : (activeSearchIndex <= 0 ? links.length - 1 : activeSearchIndex - 1);
        setActiveSearchIndex(next);
        return;
      }
      if (event.key === 'Enter') {
        flushSearchTimer();
        var enterLinks = getResultLinks();
        if (list && !list.hidden && enterLinks.length) {
          event.preventDefault();
          var targetLink = enterLinks[activeSearchIndex >= 0 && activeSearchIndex < enterLinks.length ? activeSearchIndex : 0];
          if (targetLink) { targetLink.click(); }
        }
        return;
      }
      if (event.key === 'Escape') {
        cancelSearchTimer();
        if (input.value) {
          input.value = '';
          search('');
          searchClosed = true;
        } else {
          closeSearchResults();
        }
      }
    });
    search('');
  }
  document.addEventListener('keydown', function (event) {
    if (document.documentElement.dataset.roadmapView === 'study' &&
        (event.ctrlKey || event.metaKey) && String(event.key).toLowerCase() === 'k') {
      event.preventDefault();
      if (input && !document.querySelector("dialog[open]")) {
        searchClosed = false;
        input.focus();
        input.select();
        search(input.value);
      }
    }
  });
  var pathList = document.getElementById('learning-path-list');
  if (pathList) { pathList.setAttribute('data-node-count', String(pathList.children.length)); }

  function downloadBlob(blob, filename) {
    var link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(function () { URL.revokeObjectURL(link.href); }, 1000);
  }
  function downloadFile(file) {
    if (!file) { return; }
    var binary = atob(file.data);
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i += 1) { bytes[i] = binary.charCodeAt(i); }
    var type = file.filename.endsWith('.zip') ? 'application/zip' : 'text/markdown;charset=utf-8';
    downloadBlob(new Blob([bytes], { type: type }), file.filename);
  }
  document.querySelectorAll('[data-download-group]').forEach(function (button) {
    var group = button.getAttribute('data-download-group');
    var files = payload && payload.downloads && payload.downloads[group];
    if (!files) { return; }
    var select = document.querySelector('[data-download-select="' + group + '"]');
    var preview = document.querySelector('[data-download-preview="' + group + '"]');
    function selected() { return files[select ? select.selectedIndex : 0]; }
    if (select) {
      select.addEventListener('change', function () { preview.textContent = selected().filename; });
    }
    button.addEventListener('click', function () { downloadFile(selected()); });
  });

  var exportButton = document.getElementById('export-markdown');
  if (exportButton) { exportButton.addEventListener('click', function () { downloadFile(payload); }); }
  var exportDialog = document.getElementById('export-dialog');
  var exportFilename = document.getElementById('export-filename');
  var openExport = document.getElementById('export-open');
  var exportReturnFocus = null;
  if (exportFilename && payload) { exportFilename.textContent = payload.filename; }
  function openDialog(dialog) {
    if (!dialog) { return; }
    if (typeof dialog.showModal === 'function') { dialog.showModal(); } else { dialog.setAttribute('open', 'open'); }
  }
  function closeDialog(dialog) { if (dialog) { dialog.close ? dialog.close() : dialog.removeAttribute('open'); } }
  function restoreExportFocus() {
    var target = exportReturnFocus;
    exportReturnFocus = null;
    if (target && target.focus) { target.focus(); }
  }
  if (openExport) {
    openExport.addEventListener('click', function () {
      exportReturnFocus = openExport;
      openDialog(exportDialog);
      var inside = document.getElementById('export-markdown');
      if (inside) { inside.focus(); }
    });
  }
  if (exportDialog) { exportDialog.addEventListener('close', restoreExportFocus); }
  var exportClose = document.getElementById('export-close');
  if (exportClose) {
    exportClose.addEventListener('click', function () {
      closeDialog(exportDialog);
      window.setTimeout(restoreExportFocus, 0);
    });
  }

  var nodeDialog = document.getElementById('node-dialog');
  var nodeTitle = document.getElementById('node-dialog-title');
  var nodeBody = document.getElementById('node-dialog-body');
  var nodeReturnFocus = null;
  var nodeReturnScroll = null;
  var activeDialogNodeId = null;
  function restoreNodeFocus() {
    if (nodeDialog.open) { return; }
    activeDialogNodeId = null;
    var target = nodeReturnFocus;
    var scrollPosition = nodeReturnScroll;
    nodeReturnFocus = null;
    nodeReturnScroll = null;
    if (target && target.focus) {
      try { target.focus({ preventScroll: true }); } catch (error) { target.focus(); }
    }
    if (scrollPosition) { window.scrollTo({ left: scrollPosition.x, top: scrollPosition.y, behavior: 'instant' }); }
  }
  function closeNode() {
    activeDialogNodeId = null;
    closeDialog(nodeDialog);
    restoreNodeFocus();
  }
  function showNode(item, trigger) {
    var article = item.node;
    var clone = article.cloneNode(true);
    clone.removeAttribute('data-node-id');
    clone.removeAttribute('id');
    clone.removeAttribute('tabindex');
    Array.prototype.forEach.call(clone.querySelectorAll('[data-claim-id]'), function (element) {
      element.removeAttribute('data-claim-id');
      element.removeAttribute('data-node-id');
    });
    Array.prototype.forEach.call(clone.querySelectorAll('.node-tools,.child-list'), function (element) { element.remove(); });
    nodeTitle.textContent = item.title;
    nodeBody.replaceChildren(clone);
    applyCharterChecks();
    activeDialogNodeId = item.id;
    if (!nodeDialog.open) {
      nodeReturnFocus = trigger;
      nodeReturnScroll = { x: window.scrollX, y: window.scrollY };
      openDialog(nodeDialog);
    }
    nodeDialog.scrollTop = 0;
    document.getElementById('node-dialog-close').focus({ preventScroll: true });
  }

  var viewLabels = {
    overview: '首页', 'domain-map': '领域全景',
    'learning-path': '学习路径', dependencies: '依赖关系'
  };
  function navigate(hash, trigger) {
    var item = byAnchor[hash.slice(1)];
    var viewId = hash.slice(1);
    if (!item && !Object.prototype.hasOwnProperty.call(viewLabels, viewId)) { viewId = 'overview'; }
    var isHome = !item && viewId === 'overview';
    var nextView = isHome ? 'home' : 'study';
    var previousView = document.documentElement.dataset.roadmapView;
    var viewChanged = previousView !== nextView;
    document.documentElement.dataset.roadmapView = nextView;
    if (nodeDialog.open) {
      activeDialogNodeId = null;
      nodeReturnFocus = null;
      nodeReturnScroll = null;
      closeDialog(nodeDialog);
    }
    if (item) {
      showWorkspace('node', item.id);
      expandAncestors(item.id);
      var moduleLink = ancestorPath(item).concat(item).find(function (entry) { return entry.type === 'module'; });
      var selected = moduleLink && expanderFor(moduleLink.id);
      if (!trigger && selected && sidebar.parentNode === layout) { selected.scrollIntoView({ block: 'nearest', container: 'nearest' }); }
      item.node.scrollIntoView({ block: 'start', behavior: 'instant' });
      item.node.focus({ preventScroll: true });
      document.querySelector('.skip').hash = '#' + item.node.id;
      return;
    }
    if (!isHome) { showWorkspace(viewId); }
    var view = document.getElementById(viewId);
    locationLabel.textContent = viewLabels[viewId];
    if (isHome) {
      if (drawer.open) {
        navigatingFromDrawer = true;
        drawer.close();
      }
      input.value = '';
      search('');
      closeSearchResults();
      navExpanders.forEach(function (link) { setNavExpanded(link, false); });
      sidebar.querySelectorAll('.current').forEach(function (link) {
        link.classList.remove('current');
        link.removeAttribute('aria-current');
      });
    }
    if (trigger || hash || viewChanged) { view.scrollIntoView({ block: 'start', behavior: 'instant' }); }
    if (trigger || (viewChanged && (previousView || hash))) {
      view.setAttribute('tabindex', '-1');
      view.focus({ preventScroll: true });
    }
    document.querySelector('.skip').hash = isHome ? '#overview' : '#' + view.id;
  }

  function copyCodeText(text, button) {
    function setStatus(label) {
      var prev = button.getAttribute('data-default-label') || button.textContent;
      if (!button.getAttribute('data-default-label')) {
        button.setAttribute('data-default-label', prev);
      }
      button.textContent = label;
      window.setTimeout(function () { button.textContent = prev; }, 1600);
    }
    function fallbackCopy() {
      try {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand && document.execCommand('copy');
        document.body.removeChild(ta);
        setStatus(ok ? '已复制' : '请手动复制');
      } catch (err) {
        setStatus('请手动复制');
      }
    }
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(text).then(function () {
        setStatus('已复制');
      }, fallbackCopy);
    } else {
      fallbackCopy();
    }
  }
  document.addEventListener('mousedown', function (event) {
    if (searchRoot && !searchRoot.contains(event.target) && (searchTimer || (list && !list.hidden) || !searchClosed)) {
      closeSearchResults();
    }
  });
  document.addEventListener('focusin', function (event) {
    if (searchRoot && !searchRoot.contains(event.target) && (searchTimer || (list && !list.hidden) || !searchClosed)) {
      closeSearchResults();
    }
  });
  document.addEventListener('click', function (event) {
    if (searchRoot && !searchRoot.contains(event.target)) {
      closeSearchResults();
    }
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
    var copyBtn = event.target.closest('button.code-copy');
    if (copyBtn) {
      var block = copyBtn.closest('.code-block');
      var codeEl = block ? block.querySelector('pre code') : null;
      if (codeEl) { copyCodeText(codeEl.textContent || '', copyBtn); }
      return;
    }
    var detail = event.target.closest('button.node-detail');
    if (detail) {
      showNode(byId[detail.getAttribute('data-node-id')], detail);
      return;
    }
    var link = event.target.closest('a[href^="#"]');
    if (!link) { return; }
    var hash = link.getAttribute('href');
    var item = byAnchor[hash.slice(1)];
    if (!item && ['#overview', '#domain-map', '#learning-path', '#dependencies'].indexOf(hash) === -1) { return; }
    event.preventDefault();
    if (link.matches('[data-nav-toggle]') &&
        activeWorkspaceView === 'node' &&
        activeWorkspaceNode === link.getAttribute('data-node-id')) {
      setNavExpanded(link, link.getAttribute('aria-expanded') !== 'true');
      return;
    }
    var trigger = list.contains(link) ? input : link;
    if (drawer.open) {
      navigatingFromDrawer = true;
      drawer.close();
      trigger = drawerButton;
    }
    if (list.contains(link)) { closeSearchResults(); }
    if (window.location.hash !== hash) { history.pushState(null, '', hash); }
    navigate(hash, trigger);
  });
  window.addEventListener('hashchange', function () { navigate(window.location.hash); });
  navigate(window.location.hash);

  var nodeClose = document.getElementById('node-dialog-close');
  if (nodeClose) { nodeClose.addEventListener('click', closeNode); }
  if (nodeDialog) {
    nodeDialog.addEventListener('close', restoreNodeFocus);
    nodeDialog.addEventListener('click', function (event) {
      if (event.target === nodeDialog && event.detail > 0 && isClickOutsideDialog(nodeDialog, event)) { closeNode(); }
    });
  }

  var themeButton = document.getElementById('theme-toggle');
  function effectiveTheme() {
    var stored = readStore(THEME_KEY);
    if (stored === 'light' || stored === 'dark') { return stored; }
    return 'dark';
  }
  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    if (themeButton) {
      themeButton.textContent = theme === 'dark' ? '浅色主题' : '深色主题';
      themeButton.setAttribute('aria-pressed', theme === 'dark' ? 'true' : 'false');
      themeButton.title = theme === 'dark' ? '切换到浅色主题' : '切换到深色主题';
      themeButton.setAttribute('aria-label', themeButton.title);
    }
  }
  applyTheme(effectiveTheme());
  if (themeButton) {
    themeButton.addEventListener('click', function () {
      var current = document.documentElement.getAttribute('data-theme');
      if (current !== 'light' && current !== 'dark') { current = effectiveTheme(); }
      var next = current === 'dark' ? 'light' : 'dark';
      writeStore(THEME_KEY, next);
      applyTheme(next);
    });
  }

  var progress = readProgress();
  var charterChecks = readJsonStore(CHARTER_KEY);
  var progressButtons = Array.prototype.slice.call(document.querySelectorAll('.progress-toggle'));
  var progressSummary = document.getElementById('progress-summary');
  var pathProgress = document.getElementById('learning-path-progress');
  var moduleItemsMap = Object.create(null);
  index.forEach(function (item) {
    var chain = ancestorPath(item).concat(item);
    chain.forEach(function (entry) {
      if (entry.type === 'module') {
        if (!moduleItemsMap[entry.id]) { moduleItemsMap[entry.id] = []; }
        if (moduleItemsMap[entry.id].indexOf(item.id) === -1) {
          moduleItemsMap[entry.id].push(item.id);
        }
      }
    });
  });
  function applyCharterChecks() {
    Array.prototype.forEach.call(document.querySelectorAll('.charter-check-input[data-check-key]'), function (cb) {
      var key = cb.getAttribute('data-check-key');
      cb.checked = !!(key && charterChecks[key]);
    });
  }
  document.addEventListener('change', function (event) {
    var target = event.target;
    if (!target || !target.matches || !target.matches('.charter-check-input[data-check-key]')) { return; }
    var key = target.getAttribute('data-check-key');
    if (!key) { return; }
    if (target.checked) { charterChecks[key] = true; }
    else { delete charterChecks[key]; }
    writeStore(CHARTER_KEY, JSON.stringify(charterChecks));
    applyCharterChecks();
  });
  function renderProgress() {
    var done = 0;
    progressButtons.forEach(function (button) {
      var id = button.getAttribute('data-node-id');
      var marked = !!progress[id];
      button.setAttribute('aria-pressed', marked ? 'true' : 'false');
      button.textContent = marked ? '已学（本地）' : '标记已学（本地）';
      if (marked) { done += 1; }
    });
    if (progressSummary) { progressSummary.textContent = '本地学习标记 ' + done + ' / ' + progressButtons.length; }
    if (pathProgress) {
      pathProgress.textContent = '本地学习标记 ' + done + ' / ' + progressButtons.length + '（仅保存在当前浏览器，不代表掌握或验收）';
    }
    Array.prototype.forEach.call(document.querySelectorAll('[data-nav-target]'), function (link) {
      var id = link.getAttribute('data-nav-target');
      link.setAttribute('data-learned', id && progress[id] ? 'true' : 'false');
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-module-progress]'), function (note) {
      var mid = note.getAttribute('data-module-progress');
      var ids = moduleItemsMap[mid] || [];
      var modDone = ids.filter(function (id) { return !!progress[id]; }).length;
      note.textContent = '本模块本地已学 ' + modDone + ' / ' + ids.length;
    });
    Array.prototype.forEach.call(document.querySelectorAll('#domain-map [data-module-meta]'), function (meta) {
      var mid = meta.getAttribute('data-module-meta');
      var base = meta.getAttribute('data-base-meta') || '';
      var ids = moduleItemsMap[mid] || [];
      var modDone = ids.filter(function (id) { return !!progress[id]; }).length;
      meta.textContent = base + ' · 本地已学 ' + modDone + '/' + ids.length;
      var card = meta.closest('a.module-map-link');
      if (card) { card.setAttribute('data-learned', ids.length > 0 && modDone === ids.length ? 'true' : 'false'); }
    });
    Array.prototype.forEach.call(document.querySelectorAll('#learning-path-list li[data-path-node-id]'), function (li) {
      var id = li.getAttribute('data-path-node-id');
      var marked = !!(id && progress[id]);
      li.setAttribute('data-learned', marked ? 'true' : 'false');
      var badge = li.querySelector('.path-status');
      if (badge) { badge.hidden = !marked; }
    });
  }
  progressButtons.forEach(function (button) {
    button.addEventListener('click', function () {
      var id = button.getAttribute('data-node-id');
      if (progress[id]) { delete progress[id]; } else { progress[id] = true; }
      writeStore(PROGRESS_KEY, JSON.stringify(progress));
      renderProgress();
    });
  });
  renderProgress();
  applyCharterChecks();

  window.__roadmapSearch = search;
})();
"""


def script_csp_hash(script_text: str = SCRIPT) -> str:
    digest = hashlib.sha256(script_text.encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


CSP = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
    "script-src '%s'; base-uri 'none'; form-action 'none'"
    % script_csp_hash(SCRIPT)
)


def _index_evidence(evidence: dict | None) -> dict[str, dict]:
    if not isinstance(evidence, dict):
        return {}
    items = evidence.get("evidence")
    if not isinstance(items, list):
        return {}
    return {
        str(item["evidence_id"]): item
        for item in items
        if isinstance(item, dict) and item.get("evidence_id")
    }


def _index_claims(claims_registry: dict | None) -> dict[str, dict]:
    if not isinstance(claims_registry, dict):
        return {}
    items = claims_registry.get("claims")
    if not isinstance(items, list):
        return {}
    return {
        str(item["claim_id"]): item
        for item in items
        if isinstance(item, dict) and item.get("claim_id")
    }


def _deferred_scope_items(scope_disposition: dict | None) -> list[dict]:
    if not isinstance(scope_disposition, dict):
        return []
    dispositions = scope_disposition.get("dispositions")
    if not isinstance(dispositions, list):
        return []
    return [
        item
        for item in dispositions
        if isinstance(item, dict) and item.get("status") == "USER_DEFERRED"
    ]


def render_html(
    document: MapDocument,
    requirements: dict,
    policy: dict,
    review: dict | None,
    *,
    built_at: str,
    evidence: dict | None = None,
    claims_registry: dict | None = None,
    gaps: dict | None = None,
    scope_disposition: dict | None = None,
) -> str:
    front = document.front_matter or {}
    nodes = list(document.nodes)
    by_node = _claims_by_node(document)
    evidence_by_id = _index_evidence(evidence)
    claims_by_id = _index_claims(claims_registry)
    deferred_items = _deferred_scope_items(scope_disposition)
    title = str(front.get("title") or requirements.get("title") or "Learning Map")
    language = str(front.get("language") or requirements.get("language") or "zh-CN")
    downloads = derived_downloads(document, requirements, title)
    parts: list[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append('<html lang="%s" data-theme="dark" data-roadmap-generator="anything-roadmap" data-roadmap-map-id="%s">' % (_attr(_lang_tag(language)), _attr(str(front.get("map_id") or ""))))
    parts.append("<head>")
    parts.append('<meta charset="utf-8">')
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts.append('<meta http-equiv="Content-Security-Policy" content="%s">' % _attr(CSP))
    parts.append('<meta name="generator" content="anything-roadmap web-builder">')
    parts.append('<meta name="roadmap-map-version" content="%s">' % _attr(str(front.get("map_version"))))
    parts.append("<title>%s</title>" % _text(title))
    parts.append("<style>%s</style>" % STYLE)
    parts.append("</head>")
    parts.append("<body>")
    parts.append(_skip_link())
    parts.append(_toolbar(title))
    parts.append(_header(front, requirements, title, nodes, document, policy))
    parts.append('<div class="layout">')
    parts.append('<aside id="sidebar" aria-label="学习地图导航">')
    parts.append('<nav id="sidebar-links" aria-label="图谱视图"><a href="#domain-map">领域全景</a><a href="#learning-path">学习路径</a><a href="#dependencies">依赖关系</a></nav>')
    parts.append(_directory(nodes))
    parts.append('<p id="progress-summary" class="count" title="仅保存在当前浏览器，不代表掌握验收">本地学习标记 0 / 0</p>')
    parts.append("</aside>")
    parts.append('<main id="content" data-feature="H05">')
    parts.append('<div class="content-shell">')
    parts.append(_module_timeline(nodes, preview=False, deferred_items=deferred_items))
    parts.append(_content(nodes, by_node, evidence_by_id=evidence_by_id, claims_by_id=claims_by_id))
    parts.append(_path(nodes))
    parts.append(_dependencies(nodes))
    parts.append("</div>")
    parts.append("</main>")
    parts.append("</div>")
    parts.append(_footer(review, built_at, document))
    parts.append(_dialogs(downloads))
    parts.append(_payload(document, title, downloads))
    parts.append("<script>%s</script>" % SCRIPT)
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def _skip_link() -> str:
    return '<a class="skip" href="#content">跳到主要内容</a>'


def _toolbar(title: str) -> str:
    return "\n".join((
        '<div class="topbar">',
        '<div class="topbar-location"><a class="brand" href="#overview">%s</a><span id="location" class="count">首页</span></div>' % _text(title),
        '<div class="toolbar">',
        '<button id="drawer-open" type="button" aria-haspopup="dialog" aria-controls="directory-dialog" aria-expanded="false">目录</button>',
        '<div id="search" data-feature="H06"><div class="search"><input id="search-input" type="search" placeholder="搜索图谱" aria-label="搜索标题、编号或正文" aria-controls="search-results"></div>',
        '<div id="search-results" data-feature="H07" hidden><span id="search-count" class="count" role="status" aria-live="polite"></span><ul></ul></div></div>',
        '<button id="export-open" type="button" aria-haspopup="dialog">导出</button>',
        '<button id="theme-toggle" type="button" aria-pressed="true" aria-label="切换到浅色主题">浅色主题</button>',
        '</div></div>',
    ))


def _header(front: dict, requirements: dict, title: str, nodes: list[NodeEntry], document: MapDocument, policy: dict) -> str:
    lines = ['<header id="overview" data-feature="H01">']
    lines.append('<div class="hero">')
    lines.append('<div class="hero-copy">')
    lines.append('<p class="hero-label">系统化学习图谱</p>')
    lines.append("<h1>%s</h1>" % _text(title))
    version = str(front.get("map_version") or "")
    tier = str(requirements.get("scope_tier") or "")
    lines.append('<p class="hero-edition">正文版本 %s <span>%s</span></p>' % (_text(version), _text(tier)))
    goals = requirements.get("goals") or []
    if goals:
        lines.append('<div class="hero-goal">')
        lines.extend("<p>%s</p>" % _text(str(goal)) for goal in goals)
        lines.append("</div>")
    lines.append('<a class="hero-action" href="#domain-map">进入系统化学习</a>')
    lines.append("</div>")
    lines.append(_stats(nodes, document, policy))
    lines.append(_module_timeline(nodes, preview=True))
    lines.append('<details class="hero-details"><summary>图谱信息</summary><dl class="hero-meta">')
    meta = [
        ("对象", str(front.get("learning_object_type") or "")),
        ("语言", str(front.get("language") or "")),
        ("映射", str(front.get("map_id") or "")),
    ]
    for label, value in meta:
        lines.append("<div><dt>%s</dt> <dd>%s</dd></div>" % (_text(label), _text(value)))
    lines.append("</dl>")
    lines.append('<p class="usage-note">“已学”仅记录在当前浏览器，不代表掌握、Claim 验证或发布验收通过。</p>')
    lines.append("</details></div></header>")
    return "\n".join(lines)


def _module_timeline(nodes: list[NodeEntry], *, preview: bool, deferred_items: list[dict] | None = None) -> str:
    entries = [
        entry for entry in nodes
        if entry.node.get("type") == "module" or entry.node.get("parent_id") is None
    ]
    by_parent: dict[str, int] = {}
    for entry in nodes:
        parent_id = str(entry.node.get("parent_id") or "")
        if parent_id:
            by_parent[parent_id] = by_parent.get(parent_id, 0) + 1
    section_id = "module-preview" if preview else "domain-map"
    title = "知识主线" if preview else "领域全景"
    panel_attribute = "" if preview else ' data-workspace-panel="domain-map"'
    lines = [
        '<section class="module-index" id="%s" aria-labelledby="%s-title"%s>' % (
            section_id, section_id, panel_attribute),
        '<h2 id="%s-title">%s</h2>' % (section_id, title),
    ]
    if not entries:
        lines.append("<p>当前图谱没有模块。</p>")
    else:
        lines.append('<div class="module-rail"><ol>')
        for number, entry in enumerate(entries, 1):
            node = entry.node
            node_id = str(node.get("id"))
            count = by_parent.get(node_id, 0)
            base_meta = "%d 个直属节点 · %s" % (count, node_id)
            if preview:
                start = '<div class="module-map-link">'
                end = "</div>"
                meta_attr = ""
            else:
                start = '<a class="module-map-link" href="#%s" data-module-id="%s">' % (
                    _attr(_anchor(node)),
                    _attr(node_id),
                )
                end = "</a>"
                meta_attr = ' data-module-meta="%s" data-base-meta="%s"' % (_attr(node_id), _attr(base_meta))
            lines.append(
                '<li>%s<span class="module-map-number" aria-hidden="true">%02d</span>'
                '<span class="module-map-title">%s</span><span class="module-map-meta"%s>%s</span>%s</li>'
                % (start, number, _text(_title_of(entry)), meta_attr, _text(base_meta), end)
            )
        lines.append("</ol></div>")
    if not preview and deferred_items:
        lines.append('<details class="deferred-panel"><summary>延后范围（二八延后清单 · %d 项）</summary><ul>' % len(deferred_items))
        for item in deferred_items:
            scope_id = str(item.get("scope_id") or "")
            rationale = str(item.get("rationale") or item.get("reason") or "已由用户确认延后")
            lines.append("<li><strong>%s</strong>：%s</li>" % (_text(scope_id), _text(rationale)))
        lines.append("</ul></details>")
    lines.append("</section>")
    return "\n".join(lines)


def _stat_display(value: object, fallback: str = "—") -> str:
    if value is None or value == "":
        return fallback
    return str(value)


def _stats(nodes: list[NodeEntry], document: MapDocument, policy: dict) -> str:
    counts = {kind: 0 for kind in ("module", "topic", "knowledge_point")}
    for entry in nodes:
        kind = entry.node.get("type")
        if kind in counts:
            counts[kind] += 1
    lines = ['<section id="stats" data-feature="H02" class="stats-shell">']
    lines.append('<h2>学习图谱总览</h2><div class="stats">')
    for label, value in (
        ("模块", counts["module"]),
        ("主题", counts["topic"]),
        ("知识点", counts["knowledge_point"]),
        ("Claim", len(document.claims)),
        ("依赖边", sum(len(entry.node.get("prerequisites") or []) for entry in nodes)),
        ("发布阈值", _stat_display(policy.get("release_threshold"))),
        ("核心验证率", _stat_display(policy.get("core_claim_verification_rate"))),
    ):
        lines.append('<div><span class="count">%s</span><strong>%s</strong></div>' % (_text(str(label)), _text(str(value))))
    lines.append("</div></section>")
    return "\n".join(lines)


def _directory(nodes: list[NodeEntry]) -> str:
    modules = [entry for entry in nodes if entry.node.get("type") == "module"]
    children_by_parent: dict[str | None, list[NodeEntry]] = {}
    for entry in nodes:
        children_by_parent.setdefault(entry.node.get("parent_id"), []).append(entry)
    lines = [
        '<div class="sidebar-block"><h2 class="sidebar-title">模块目录</h2>',
        '<nav id="modules" data-feature="H03" aria-label="模块目录">',
        '<div id="topics" data-feature="H04">',
    ]
    if modules:
        lines.append('<ul class="module-nav">')
    for module in modules:
        module_id = str(module.node["id"])
        anchor = _anchor(module.node)
        lines.append(
            '<li><a class="nav-node module-nav-toggle" href="#%s" data-nav-toggle '
            'data-nav-level="module" data-node-id="%s" data-nav-target="%s" '
            'aria-expanded="false" aria-controls="nav-children-%s">'
            '<span class="nav-code">%s</span><span>%s</span></a>'
            % (_attr(anchor), _attr(module_id), _attr(module_id), _attr(anchor),
               _text(module_id), _text(_title_of(module)))
        )
        lines.append(
            '<div class="module-topics" data-module-id="%s" id="nav-children-%s" hidden>'
            % (_attr(module_id), _attr(anchor))
        )
        lines.append(
            '<p class="nav-hint module-progress-note" data-module-progress="%s">本模块本地已学 0 / 0</p>'
            % _attr(module_id)
        )
        module_children = [
            entry for entry in children_by_parent.get(module_id, [])
            if entry.node.get("type") in {"topic", "knowledge_point"}
        ]
        if module_children:
            lines.append('<ul class="topic-list">')
            lines.extend(_directory_item(entry, children_by_parent) for entry in module_children)
            lines.append("</ul>")
        else:
            lines.append('<p class="nav-hint">此模块没有下级节点。</p>')
        lines.append("</div></li>")
    if modules:
        lines.append("</ul>")
    top_level = [entry for entry in nodes if entry.node.get("parent_id") is None
                 and entry.node.get("type") != "module"]
    if top_level:
        lines.append('<p class="nav-hint">顶层主题与知识点</p><ul class="topic-list">')
        lines.extend(_directory_item(entry, children_by_parent) for entry in top_level)
        lines.append("</ul>")
    lines.append("</div></nav></div>")
    return "\n".join(lines)


def _directory_item(
    entry: NodeEntry,
    children_by_parent: dict[str | None, list[NodeEntry]],
) -> str:
    node = entry.node
    node_id = str(node["id"])
    sub_children = [
        child for child in children_by_parent.get(node_id, [])
        if child.node.get("type") in {"topic", "knowledge_point"}
    ]
    if node.get("type") == "topic" and sub_children:
        anchor = _anchor(node)
        parts = [
            '<li><a class="nav-node topic-nav-toggle" href="#%s" data-nav-toggle '
            'data-nav-level="topic" data-node-id="%s" data-nav-target="%s" '
            'aria-expanded="false" aria-controls="nav-children-%s">%s</a>'
            % (_attr(anchor), _attr(node_id), _attr(node_id), _attr(anchor), _text(_title_of(entry)))
        ]
        parts.append('<ul class="nav-children topic-list" id="nav-children-%s" hidden>' % _attr(anchor))
        parts.extend(_directory_item(child, children_by_parent) for child in sub_children)
        parts.append("</ul></li>")
        return "\n".join(parts)
    return _directory_link(entry)


def _directory_link(entry: NodeEntry) -> str:
    return '<li><a class="nav-node" href="#%s" data-nav-target="%s">%s</a></li>' % (
        _attr(_anchor(entry.node)), _attr(str(entry.node["id"])), _text(_title_of(entry))
    )


def _content(
    nodes: list[NodeEntry],
    by_node: dict[str, list[ClaimBlock]],
    *,
    evidence_by_id: dict[str, dict] | None = None,
    claims_by_id: dict[str, dict] | None = None,
) -> str:
    lines = ['<div class="workspace-panel workspace-nodes" id="learning-content" data-workspace-panel="nodes">']
    children: dict[str | None, list[NodeEntry]] = {}
    title_by_id: dict[str, str] = {}
    node_by_id: dict[str, dict] = {}
    for entry in nodes:
        children.setdefault(entry.node.get("parent_id"), []).append(entry)
        nid = str(entry.node.get("id"))
        title_by_id[nid] = _title_of(entry)
        node_by_id[nid] = entry.node
    order = _learning_path(nodes) or nodes
    prev_next: dict[str, tuple[NodeEntry | None, NodeEntry | None]] = {}
    for idx, entry in enumerate(order):
        nid = str(entry.node.get("id"))
        prev_next[nid] = (order[idx - 1] if idx > 0 else None, order[idx + 1] if idx + 1 < len(order) else None)
    for entry in nodes:
        node_id = str(entry.node.get("id"))
        prev_entry, next_entry = prev_next.get(node_id, (None, None))
        lines.append(
            _node_block(
                entry,
                by_node.get(node_id, []),
                children.get(node_id, []),
                title_by_id=title_by_id,
                node_by_id=node_by_id,
                evidence_by_id=evidence_by_id or {},
                claims_by_id=claims_by_id or {},
                prev_entry=prev_entry,
                next_entry=next_entry,
            )
        )
    lines.append("</div>")
    return "\n".join(lines)


def _node_label(node_id: str, title_by_id: dict[str, str]) -> str:
    title = title_by_id.get(node_id)
    if title and title != node_id:
        return "%s (%s)" % (title, node_id)
    return node_id


def _safe_external_url(url: object) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    cleaned = url.strip()
    try:
        parsed = urlsplit(cleaned)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() in {"https", "http"} and _valid_https_host(hostname):
        return cleaned
    return None


def _render_pre_charter_panel(node: dict) -> str:
    rationale = node.get("selection_rationale")
    diagnostic = node.get("diagnostic_check")
    if not any((rationale, diagnostic)):
        return ""
    lines = ['<aside class="charter-panel charter-pre-panel" aria-label="学习前置定向与诊断">']
    lines.append('<p class="charter-label">Orientation &amp; Diagnosis · 二八入选依据与前置诊断</p>')
    if rationale:
        lines.append('<p class="charter-item"><strong>二八入选依据：</strong>%s</p>' % _text(str(rationale)))
    if diagnostic:
        lines.append('<p class="charter-item"><strong>前置诊断：</strong>%s</p>' % _text(str(diagnostic)))
    lines.append("</aside>")
    return "\n".join(lines)


def _render_post_charter_panel(node: dict, title_by_id: dict[str, str]) -> str:
    node_id = str(node.get("id") or "")
    practices = node.get("practice_tasks") or []
    transfer = node.get("transfer_task")
    reviews = node.get("review_checkpoints") or []
    if not any((practices, transfer, reviews)):
        return ""
    lines = ['<aside class="charter-panel charter-post-panel" aria-label="系统化学习与评估设计">']
    lines.append('<p class="charter-label">Practice &amp; Mastery · 练习、迁移与复习保持</p>')
    if practices or reviews:
        lines.append('<p class="charter-note">以下自检勾选仅保存在当前浏览器，不代表掌握、Claim 验证或 G4 验收证据。</p>')
    if practices:
        lines.append('<div class="charter-item"><strong>练习任务：</strong><ul>')
        for idx, item in enumerate(practices):
            if not isinstance(item, dict):
                continue
            task_text = _text(str(item.get("task") or ""))
            rubric_text = _text(str(item.get("rubric") or ""))
            rem_ids = item.get("remediation_node_ids") or []
            rem_html = ""
            if rem_ids:
                chips = " ".join(
                    '<a class="node-link-chip" href="#node-%s">%s</a>'
                    % (_attr(str(rid)), _text(_node_label(str(rid), title_by_id)))
                    for rid in rem_ids
                )
                rem_html = '<p class="charter-rubric">补救路径：%s</p>' % chips
            check_key = "%s:practice:%d" % (node_id, idx)
            lines.append(
                '<li><label class="charter-check"><input type="checkbox" class="charter-check-input" data-check-key="%s">'
                '<span class="charter-check-text">%s</span></label>'
                '<details class="charter-rubric"><summary>评分依据与补救路径</summary><p>%s</p>%s</details></li>'
                % (_attr(check_key), task_text, rubric_text, rem_html)
            )
        lines.append("</ul></div>")
    if transfer:
        lines.append('<p class="charter-item"><strong>迁移任务：</strong>%s</p>' % _text(str(transfer)))
    if reviews:
        lines.append('<div class="charter-item"><strong>复习保持检查点：</strong><ul>')
        for idx, cp in enumerate(reviews):
            check_key = "%s:review:%d" % (node_id, idx)
            lines.append(
                '<li><label class="charter-check"><input type="checkbox" class="charter-check-input" data-check-key="%s">'
                '<span class="charter-check-text">%s</span></label></li>'
                % (_attr(check_key), _text(str(cp)))
            )
        lines.append("</ul></div>")
    lines.append("</aside>")
    return "\n".join(lines)


def _node_block(
    entry: NodeEntry,
    claims: list[ClaimBlock],
    children: list[NodeEntry],
    *,
    title_by_id: dict[str, str] | None = None,
    node_by_id: dict[str, dict] | None = None,
    evidence_by_id: dict[str, dict] | None = None,
    claims_by_id: dict[str, dict] | None = None,
    prev_entry: NodeEntry | None = None,
    next_entry: NodeEntry | None = None,
) -> str:
    title_map = title_by_id or {}
    node_map = node_by_id or {}
    ev_map = evidence_by_id or {}
    cl_map = claims_by_id or {}
    node = entry.node
    node_id = str(node.get("id"))
    level = {"module": "h2", "topic": "h3", "knowledge_point": "h4"}.get(str(node.get("type")), "h3")
    kind_label = {
        "module": "Module · 模块",
        "topic": "Topic · 主题",
        "knowledge_point": "Knowledge Point · 知识点",
    }.get(str(node.get("type")), "Node · 节点")
    pre_charter = _render_pre_charter_panel(node)
    post_charter = _render_post_charter_panel(node, title_map)
    charter_attrs = ""
    if pre_charter:
        charter_attrs += ' data-charter-pre="true"'
    if post_charter:
        charter_attrs += ' data-charter-post="true"'
    lines = [
        '<article class="node" id="%s" tabindex="-1" data-workspace-node="%s" data-node-id="%s" data-node-type="%s" data-parent-id="%s" data-claim-count="%d"%s>'
        % (
            _attr(_anchor(node)),
            _attr(node_id),
            _attr(node_id),
            _attr(str(node.get("type"))),
            _attr(str(node.get("parent_id") or "")),
            len(claims),
            charter_attrs,
        )
    ]
    lines.append('<div class="node-kicker"><span class="node-kind">%s</span><span class="node-id">%s</span></div>' % (_text(kind_label), _text(node_id)))
    lines.append('<div class="node-header">')
    lines.append("<%s>%s</%s>" % (level, _text(_title_of(entry)), level))
    lines.append(
        '<div class="node-tools"><button class="node-detail" type="button" data-node-id="%s" aria-controls="%s">查看详情</button>'
        '<button class="progress-toggle" type="button" data-node-id="%s" aria-pressed="false">标记已学（本地）</button></div>'
        % (_attr(node_id), _attr(_anchor(node)), _attr(node_id))
    )
    lines.append("</div>")
    if children:
        lines.append('<ul class="child-list" aria-label="直属学习内容">')
        lines.extend(
            '<li><a href="#%s">%s</a></li>' % (_attr(_anchor(child.node)), _text(_title_of(child)))
            for child in children
        )
        lines.append("</ul>")
    meta_chips: list[str] = []
    if node.get("priority"):
        meta_chips.append('<span class="meta-chip">%s</span>' % _text("优先级 %s" % node.get("priority")))
    if node.get("scope_ids"):
        meta_chips.append(
            '<span class="meta-chip">%s</span>'
            % _text("范围 %s" % ", ".join(str(item) for item in node["scope_ids"]))
        )
    if node.get("parent_id"):
        ancestors: list[dict] = []
        seen_anc: set[str] = {node_id}
        cur_parent = node.get("parent_id")
        while cur_parent is not None:
            pid = str(cur_parent)
            if pid in seen_anc:
                break
            seen_anc.add(pid)
            parent_node = node_map.get(pid)
            if parent_node is None:
                break
            ancestors.append(parent_node)
            cur_parent = parent_node.get("parent_id")
        ancestors.reverse()
        if ancestors:
            crumbs = " › ".join(
                '<a class="meta-link" href="#%s">%s</a>'
                % (_attr(_anchor(anc)), _text(_node_label(str(anc.get("id")), title_map)))
                for anc in ancestors
            )
            meta_chips.append('<span class="meta-chip meta-breadcrumb">上级 %s</span>' % crumbs)
        else:
            pid = str(node.get("parent_id"))
            meta_chips.append(
                '<span class="meta-chip meta-breadcrumb">上级 <a class="meta-link" href="#node-%s">%s</a></span>'
                % (_attr(pid), _text(_node_label(pid, title_map)))
            )
    if meta_chips:
        lines.append('<div class="node-meta">')
        lines.extend(meta_chips)
        lines.append("</div>")
    outcomes = node.get("learning_outcomes") or []
    if outcomes:
        lines.append('<aside class="outcome-panel" aria-label="学习结果">')
        lines.append('<p class="outcome-label">Learning Outcome · 学完应能做到</p>')
        lines.append('<ul class="outcomes">')
        for outcome in outcomes:
            lines.append("<li>%s</li>" % _text(str(outcome)))
        lines.append("</ul></aside>")
    if pre_charter:
        lines.append(pre_charter)
    lines.append('<div class="node-body">')
    lines.append(_render_body_blocks(entry.body))
    lines.append("</div>")
    if post_charter:
        lines.append(post_charter)
    if claims:
        lines.append('<aside class="claim-panel" aria-label="可核对命题">')
        lines.append('<p class="claim-label">Claims · 可核对命题与来源溯源</p>')
        lines.append('<ul class="claims">')
        for claim in claims:
            reg = cl_map.get(claim.claim_id)
            trace_html = ""
            if isinstance(reg, dict):
                status = str(reg.get("verification_status") or "UNVERIFIED")
                crit = str(reg.get("criticality") or "")
                ev_ids = reg.get("evidence_ids") or []
                src_items: list[str] = []
                for eid in ev_ids:
                    ev = ev_map.get(str(eid))
                    if not isinstance(ev, dict):
                        continue
                    ev_title = str(ev.get("title") or eid)
                    ev_ver = str(ev.get("version") or "")
                    ev_sec = str(ev.get("relevant_section") or "")
                    ev_auth = str(ev.get("authority_level") or "")
                    safe_url = _safe_external_url(ev.get("url"))
                    label_html = (
                        '<a class="source-link" href="%s" rel="noopener noreferrer">%s</a>'
                        % (_attr(safe_url), _text(ev_title))
                        if safe_url
                        else _text(ev_title)
                    )
                    meta_bits = [bit for bit in (ev_ver, ev_sec, ev_auth) if bit]
                    suffix = " · " + _text(" / ".join(meta_bits)) if meta_bits else ""
                    src_items.append("<li>%s%s</li>" % (label_html, suffix))
                summary_bits = '<span class="claim-badge" data-status="%s">%s</span>' % (_attr(status), _text(status))
                if crit:
                    summary_bits += '<span class="claim-badge">%s</span>' % _text(crit)
                if src_items:
                    trace_html = (
                        '<details class="claim-trace"><summary>%s查看来源依据（%d 条）</summary>'
                        '<ul class="claim-sources">%s</ul></details>'
                        % (summary_bits, len(src_items), "".join(src_items))
                    )
                else:
                    trace_html = '<div class="claim-trace">%s</div>' % summary_bits
            lines.append(
                '<li class="claim" data-claim-id="%s" data-node-id="%s">%s%s</li>'
                % (_attr(claim.claim_id), _attr(node_id), _text(claim.text), trace_html)
            )
        lines.append("</ul></aside>")
    prerequisites = node.get("prerequisites") or []
    related = node.get("related_nodes") or []
    if prerequisites or related or prev_entry or next_entry:
        lines.append('<footer class="node-link-grid">')
        if prerequisites:
            lines.append('<p class="node-links"><strong>先修</strong>')
            for item in prerequisites:
                item_id = str(item)
                lines.append('<a class="node-link-chip" href="#node-%s">%s</a>' % (_attr(item_id), _text(_node_label(item_id, title_map))))
            lines.append("</p>")
        if related:
            lines.append('<p class="node-links"><strong>相关</strong>')
            for item in related:
                item_id = str(item)
                lines.append('<a class="node-link-chip" href="#node-%s">%s</a>' % (_attr(item_id), _text(_node_label(item_id, title_map))))
            lines.append("</p>")
        if prev_entry or next_entry:
            lines.append('<nav class="path-pager" aria-label="学习路径前后导航">')
            if prev_entry:
                lines.append(
                    '<a class="node-link-chip" href="#%s">← 上一节：%s</a>'
                    % (_attr(_anchor(prev_entry.node)), _text(_title_of(prev_entry)))
                )
            if next_entry:
                lines.append(
                    '<a class="node-link-chip" href="#%s">下一节：%s →</a>'
                    % (_attr(_anchor(next_entry.node)), _text(_title_of(next_entry)))
                )
            lines.append("</nav>")
        lines.append("</footer>")
    lines.append("</article>")
    return "\n".join(lines)


_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")
_ORDERED_RE = re.compile(r"^\s*\d+\.\s+(.+)$")


def _render_body_blocks(blocks: list) -> str:
    lines: list[str] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        text = block.text.strip()
        if block.kind == "code":
            lang_raw = (block.info or "").strip()
            lang_label = lang_raw or "text"
            lang_class = ' class="language-%s"' % _attr(_slug(lang_raw)) if lang_raw else ""
            lines.append(
                '<div class="code-block"><div class="code-toolbar">'
                '<span class="code-lang">%s</span>'
                '<button type="button" class="code-copy" aria-label="复制代码">复制</button>'
                '</div><pre tabindex="0" role="region" aria-label="代码块"><code%s>%s</code></pre></div>'
                % (_text(lang_label), lang_class, _text(block.text))
            )
            index += 1
            continue
        if block.kind == "subheading":
            if text:
                raw_level = int(block.info) if str(block.info).isdigit() else 4
                tag_level = min(6, max(4, raw_level))
                lines.append('<h%d class="node-subheading">%s</h%d>' % (tag_level, _inline_markdown(text), tag_level))
            index += 1
            continue
        if not text:
            index += 1
            continue
        collected = _collect_table_blocks(blocks, index)
        if collected is not None:
            table_rows, next_index = collected
            lines.append(_render_table_rows(table_rows))
            index = next_index
            continue
        bullet = _BULLET_RE.match(text)
        if bullet:
            items, index = _collect_list_items(blocks, index, _BULLET_RE)
            lines.append('<ul class="markdown-list">')
            for item in items:
                lines.append("<li>%s</li>" % _inline_markdown(item))
            lines.append("</ul>")
            continue
        ordered = _ORDERED_RE.match(text)
        if ordered:
            items, index = _collect_list_items(blocks, index, _ORDERED_RE)
            lines.append('<ol class="markdown-list">')
            for item in items:
                lines.append("<li>%s</li>" % _inline_markdown(item))
            lines.append("</ol>")
            continue
        if text.startswith(">"):
            quote = text[1:].lstrip()
            lines.append("<blockquote><p>%s</p></blockquote>" % _inline_markdown(quote))
            index += 1
            continue
        lines.append("<p>%s</p>" % _inline_markdown(text))
        index += 1
    return "\n".join(lines)


def _collect_list_items(blocks: list, start: int, pattern: re.Pattern[str]) -> tuple[list[str], int]:
    items: list[str] = []
    cursor = start
    previous_line = 0
    while cursor < len(blocks):
        block = blocks[cursor]
        if block.kind in ("code", "subheading"):
            break
        text = block.text.strip()
        match = pattern.match(text)
        if not match:
            break
        if items and previous_line and block.line and block.line != previous_line + 1:
            break
        items.append(match.group(1).strip())
        previous_line = block.line
        cursor += 1
    return items, cursor


def _render_table_rows(rows: list[list[str]]) -> str:
    header = rows[0]
    data_rows = rows[1:]
    lines = [
        '<div class="table-scroll" role="region" aria-label="Markdown 表格" tabindex="0">',
        "<table>",
        "<thead>",
        "<tr>",
    ]
    for cell in header:
        lines.append('<th scope="col">%s</th>' % _inline_markdown(cell))
    lines.extend(["</tr>", "</thead>", "<tbody>"])
    for row in data_rows:
        lines.append("<tr>")
        for cell in row:
            lines.append("<td>%s</td>" % _inline_markdown(cell))
        lines.append("</tr>")
    lines.extend(["</tbody>", "</table>", "</div>"])
    return "\n".join(lines)


def _render_table(table_blocks: list) -> str | None:
    if len(table_blocks) < 3:
        return None
    rows = [_split_table_row(block.text) for block in table_blocks]
    if any(row is None for row in rows):
        return None
    header = rows[0]
    separator = rows[1]
    assert header is not None and separator is not None
    if not header or len(separator) != len(header):
        return None
    if not _is_table_separator(separator):
        return None
    data_rows = rows[2:]
    if any(row is None or len(row) != len(header) for row in data_rows):
        return None
    return _render_table_rows([header] + [row for row in data_rows if row is not None])


def _inline_markdown(text: str) -> str:
    return _render_inline_tokens(_parse_inline(text), escape_text=_text, escape_attr=_attr)


def _path(nodes: list[NodeEntry]) -> str:
    order = _learning_path(nodes)
    root_of = _root_module_of_entries(nodes)
    lines = ['<section class="workspace-panel" id="learning-path" data-feature="H08" data-workspace-panel="learning-path">',
             "<h2>依赖拓扑学习路径</h2>"]
    lines.append('<p class="path-intro">沿单一学习路径按模块顺序逐级提升推进，先修知识总在后续内容之前；不颠倒模块顺序，不跨模块穿插。</p>')
    if order is None:
        lines.append('<p class="meta">依赖关系存在环，无法生成学习路径；请先修正架构中的先修关系。</p>')
    else:
        lines.append('<p id="learning-path-progress" class="meta">本地学习标记 0 / %d（仅保存在当前浏览器，不代表掌握或验收）</p>' % len(order))
        lines.append('<ol class="path" id="learning-path-list" data-node-count="%d">' % len(order))
        for entry in order:
            nid = str(entry.node.get("id"))
            rmod = root_of.get(nid, nid)
            lines.append(
                '<li data-path-node-id="%s" data-root-module="%s" data-learned="false">'
                '<a href="#%s">%s</a> <span class="path-status" hidden>已学（本地）</span><span class="count">%s</span></li>'
                % (_attr(nid), _attr(rmod), _attr(_anchor(entry.node)), _text(_title_of(entry)), _text(nid))
            )
        lines.append("</ol>")
    lines.append("</section>")
    return "\n".join(lines)


def _dependencies(nodes: list[NodeEntry]) -> str:
    lines = ['<section class="workspace-panel" id="dependencies" data-feature="H09" data-workspace-panel="dependencies">',
             "<h2>依赖关系</h2>"]
    lines.append('<p class="dependency-intro">每条边都保留为可核对文本；箭头表示左侧先修节点通向右侧当前节点。</p>')
    title_by_id = {str(entry.node.get("id")): _title_of(entry) for entry in nodes}
    edges = [(str(entry.node.get("id")), str(target)) for entry in nodes for target in (entry.node.get("prerequisites") or [])]
    if not edges:
        lines.append('<p class="meta">当前架构没有声明先修依赖。</p>')
    else:
        lines.append('<ul class="deps" id="dependency-list">')
        for source, target in edges:
            lines.append(
                '<li class="dep" data-source="%s" data-target="%s">'
                '<a class="dep-link" href="#node-%s">%s</a>'
                '<span class="dep-arrow" aria-hidden="true">→</span>'
                '<a class="dep-link" href="#node-%s">%s</a></li>'
                % (
                    _attr(source),
                    _attr(target),
                    _attr(target),
                    _text(_node_label(target, title_by_id)),
                    _attr(source),
                    _text(_node_label(source, title_by_id)),
                )
            )
        lines.append("</ul>")
        lines.append('<p class="meta">依赖以可点击文本列表呈现；图形视图不可用时不隐藏依赖信息。</p>')
    lines.append("</section>")
    return "\n".join(lines)


def _footer(review: dict | None, built_at: str, document: MapDocument) -> str:
    lines = ["<footer>"]
    if review:
        lines.append(
            '<span class="count">评审 %s · %s</span>'
            % (_text(str(review.get("request_id") or "")), _text(str(review.get("verdict") or "")))
        )
    lines.append('<span class="count">构建于 %s · 源字节 %d</span>' % (_text(built_at), len(document.file.data)))
    lines.append('<a class="to-top" href="#overview">返回首页</a>')
    lines.append("</footer>")
    return "\n".join(lines)


def _dialogs(downloads: dict) -> str:
    lines = [
        '<dialog id="directory-dialog" aria-labelledby="directory-title">',
        '<h2 id="directory-title">学习目录 <button id="drawer-close" type="button">关闭</button></h2>',
        '</dialog>',
        '<dialog id="export-dialog" aria-labelledby="export-dialog-title">',
        '<h2 id="export-dialog-title">导出</h2>',
        '<p class="count">原文文件名：<span id="export-filename"></span></p>',
        '<div class="dialog-actions">',
        '<button id="export-markdown" type="button" data-feature="H11">导出 Markdown 原文</button>',
        '</div>',
    ]
    groups = {
        "outline": ("图谱大纲", "export-outline"),
        "masterpath": ("MasterPath", "export-masterpath"),
        "knowledge-base": ("知识库资料", "export-knowledge-base"),
    }
    for group, (label, button_id) in groups.items():
        files = downloads.get(group)
        if not files:
            continue
        if len(files) > 1:
            lines.append('<label>%s <select data-download-select="%s">' % (_text(label), group))
            for file in files:
                lines.append('<option>%s</option>' % _text(file["label"]))
            lines.append("</select></label>")
        lines.append('<div class="dialog-actions">')
        lines.append('<button id="%s" data-download-group="%s" type="button">导出%s</button>' % (
            button_id, group, _text(label),
        ))
        lines.append('<span class="count download-preview" data-download-preview="%s">%s</span></div>' % (
            group, _text(files[0]["filename"]),
        ))
    lines.extend([
        '<div class="dialog-actions"><button id="export-close" type="button">关闭</button></div></dialog>',
        '<dialog id="node-dialog" aria-labelledby="node-dialog-title">',
        '<h2><span id="node-dialog-title"></span><button id="node-dialog-close" type="button">关闭</button></h2>',
        '<div id="node-dialog-body"></div>',
        "</dialog>",
    ])
    return "\n".join(lines)


def _payload(document: MapDocument, title: str, downloads: dict) -> str:
    data = document.file.data
    encoded = base64.b64encode(data).decode("ascii")
    payload = {
        "encoding": "base64",
        "filename": "%s.md" % _safe_filename(title),
        "bytes": len(data),
        "sha256": document.file.sha256,
        "data": encoded,
        "downloads": downloads,
    }
    return '<script type="application/json" id="learning-map-source" data-sha256="%s">%s</script>' % (
        _attr(document.file.sha256),
        json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c"),
    )


_CONCISE_LABELS = {"概念", "公开契约", "关键原理", "概念与规则讲解", "概念、公开契约与关键原理"}
_SECTION_LABEL = re.compile(r"^\*\*([^*]+)\*\*$")


def derived_downloads(document: MapDocument, requirements: dict, title: str) -> dict:
    """Project approved nodes and exact source sections into deterministic files."""
    options = requirements.get("web_exports") or {}
    nodes = document.node_map
    entries = {entry.node["id"]: entry for entry in document.nodes}
    modules = [node_id for node_id, node in nodes.items() if node["type"] == "module"]
    groups: dict[str | None, list[str]] = {module_id: [] for module_id in modules}
    groups[None] = []
    point_topics: dict[str, str | None] = {}
    title_for: dict[str, str] = {node_id: _title_of(entry) for node_id, entry in entries.items()}

    for point_id, node in nodes.items():
        if node["type"] != "knowledge_point":
            continue
        parent_id = node.get("parent_id")
        parent = nodes.get(parent_id) if isinstance(parent_id, str) else None
        topic = str(parent["id"]) if parent and parent["type"] == "topic" else None
        if topic is not None and parent is not None:
            grandparent_id = parent.get("parent_id")
            parent = nodes.get(grandparent_id) if isinstance(grandparent_id, str) else None
        module_id = str(parent["id"]) if parent and parent["type"] == "module" else None
        groups[module_id].append(point_id)
        point_topics[point_id] = topic

    name = _safe_filename(title)
    group_name: dict[str | None, str] = {module_id: "%s (%s)" % (title_for[module_id], module_id) for module_id in modules}
    group_name[None] = "顶层知识点"
    point_name = {point_id: "%s (%s)" % (title_for[point_id], point_id) for point_id in point_topics}

    def file(label: str, filename: str, content: bytes) -> dict:
        return {"label": label, "filename": filename, "data": base64.b64encode(content).decode("ascii")}

    outline = ["# " + title, ""]
    for module_id, point_ids in groups.items():
        if module_id is not None or (modules and point_ids):
            outline.append("## " + group_name[module_id])
        for point_id in point_ids:
            topic = point_topics[point_id]
            prefix = title_for[topic] + " / " if topic and modules else ""
            outline.append("- " + prefix + point_name[point_id])
        outline.append("")
    files = {"outline": [file("图谱大纲", name + "-outline.md", ("\n".join(outline).rstrip() + "\n").encode())]}

    masterpath = options.get("masterpath")
    if masterpath:
        courses = masterpath if isinstance(masterpath, list) else [{"knowledge_point_ids": list(point_topics)}]
        seen_names = set()
        files["masterpath"] = []
        for course in courses:
            selected = set(course["knowledge_point_ids"])
            unknown = selected - point_topics.keys()
            if unknown:
                raise InputError("WEB_EXPORT_UNKNOWN_KNOWLEDGE_POINTS: " + ", ".join(sorted(unknown)))
            if not selected:
                raise InputError("WEB_EXPORT_MASTERPATH_EMPTY")
            suffix = "-" + _safe_filename(course["id"]) if len(courses) > 1 else ""
            filename = name + suffix + "-MasterPath.md"
            if filename.casefold() in seen_names:
                raise InputError("WEB_EXPORT_DUPLICATE_COURSE_FILENAME: " + filename)
            seen_names.add(filename.casefold())
            lines = []
            for module_id, point_ids in groups.items():
                selected_points = [point_id for point_id in point_ids if point_id in selected]
                if selected_points:
                    lines.append("# " + group_name[module_id])
                    lines.extend("## " + point_name[point_id] for point_id in selected_points)
                    lines.append("")
            files["masterpath"].append(
                file(course.get("title", "MasterPath"), filename, ("\n".join(lines).rstrip() + "\n").encode())
            )

    modes = options.get("knowledge_base", [])
    if modes:
        if not point_topics:
            raise InputError("WEB_EXPORT_KNOWLEDGE_BASE_EMPTY")
        source_lines = document.file.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        heading_lines = sorted(entry.heading.line for entry in document.nodes)
        claims = _claims_by_node(document)
        files["knowledge-base"] = []
        for mode in modes:
            slices = {}
            for point_id in point_topics:
                entry = entries[point_id]
                end_pos = bisect_right(heading_lines, entry.heading.line)
                end = heading_lines[end_pos] if end_pos < len(heading_lines) else len(source_lines) + 1
                if mode == "full":
                    starts = [block.line for block in entry.body] + [claim.line for claim in claims.get(point_id, [])]
                    slices[point_id] = "\n".join(source_lines[min(starts) - 1:end - 1]).strip("\n") if starts else ""
                else:
                    sections = []
                    for block in entry.body:
                        if block.kind == "paragraph":
                            match = _SECTION_LABEL.fullmatch(block.text)
                            if match:
                                sections.append((block.line, match[1]))
                        elif block.kind == "subheading":
                            sub_text = block.text.strip()
                            match = _SECTION_LABEL.fullmatch(sub_text)
                            sections.append((block.line, match[1] if match else sub_text))
                    for claim in claims.get(point_id, []):
                        sections.append((claim.line, ""))
                    sections.sort()
                    sections.append((end, ""))
                    slices[point_id] = "\n\n".join(
                        source_lines[line - 1] + "\n\n" + body
                        for (line, label), (next_line, _) in zip(sections, sections[1:])
                        if label in _CONCISE_LABELS
                        and (body := "\n".join(source_lines[line:next_line - 1]).strip("\n"))
                    )
            missing = [point_id for point_id, content in slices.items() if not content.strip()]
            if missing:
                raise InputError("WEB_EXPORT_MISSING_SECTIONS (%s): %s" % (mode, ", ".join(missing)))
            label = "概念与规则讲解" if mode == "concise" else "全部正文内容"
            root = name + "-知识库资料" + ("-完整正文" if mode == "full" else "")
            archive = BytesIO()
            with ZipFile(archive, "w") as output:
                for number, (module_id, point_ids) in enumerate(groups.items(), 1):
                    if module_id is None and not point_ids:
                        continue
                    lines = ["# " + group_name[module_id], ""]
                    current_topic = None
                    direct_group = False
                    for point_id in point_ids:
                        topic = point_topics[point_id]
                        if topic != current_topic:
                            if topic is not None:
                                lines.extend(("## %s (%s)" % (title_for[topic], topic), ""))
                            else:
                                lines.extend(("## 直属知识点", ""))
                                direct_group = True
                            current_topic = topic
                        lines.extend((("### " if topic or direct_group else "## ") + point_name[point_id],
                                      "", slices[point_id], ""))
                    unit_name = _safe_filename(module_id) if module_id is not None else "顶层知识点"
                    zip_entry = ZipInfo("%s/%02d-%s-知识库资料.md" % (root, number, unit_name))
                    output.writestr(zip_entry, "\n".join(lines).encode())
            files["knowledge-base"].append(file(label, root + ".zip", archive.getvalue()))
    return files


def extract_payload(page: str) -> dict:
    """Read the embedded Markdown payload without executing page scripts."""
    marker = 'id="learning-map-source"'
    start = page.find(marker)
    if start == -1:
        raise ValueError("embedded markdown payload not found")
    open_tag = page.rfind("<script", 0, start)
    tag_close = page.find(">", start)
    if open_tag == -1 or tag_close == -1:
        raise InputError("embedded markdown payload script tag is malformed")
    data_start = tag_close + 1
    data_end = page.find("</script>", data_start)
    if data_end == -1:
        raise ValueError("embedded markdown payload is not a closed script element")
    payload = json.loads(page[data_start:data_end])
    if payload.get("encoding") != "base64":
        raise ValueError("unsupported payload encoding: %r" % payload.get("encoding"))
    payload["bytes_data"] = base64.b64decode(payload.get("data") or "", validate=True)
    return payload


def _claims_by_node(document: MapDocument) -> dict[str, list[ClaimBlock]]:
    grouped: dict[str, list[ClaimBlock]] = {}
    for claim in document.claims:
        if claim.node_id is not None:
            grouped.setdefault(claim.node_id, []).append(claim)
    return grouped


def _root_module_of_entries(nodes: list[NodeEntry]) -> dict[str, str]:
    return root_module_map([entry.node for entry in nodes])[1]


def _learning_path(nodes: list[NodeEntry]) -> list[NodeEntry] | None:
    """Compute the single progressive learning path.

    Honors all explicit prerequisites plus parent-before-child hierarchy, builds
    a canonical DFS outline index (immune to non-DFS input ordering such as BFS),
    and prefers the deepest active ancestor prefix (Module -> Topic -> ...) so
    learners finish each module and topic contiguously without inversion or
    cross-topic/cross-module interleaving.
    """
    by_id = {str(entry.node.get("id")): entry for entry in nodes}
    input_index = {str(entry.node.get("id")): index for index, entry in enumerate(nodes)}
    node_dicts = [entry.node for entry in nodes]
    roots, children_of, parent_of, _ = _ordered_children_map(node_dicts)

    dfs_order: list[str] = []
    seen_dfs: set[str] = set()

    def walk(nid: str) -> None:
        if nid in seen_dfs:
            return
        seen_dfs.add(nid)
        dfs_order.append(nid)
        for cid in children_of.get(nid, []):
            walk(cid)

    for rid in roots:
        walk(rid)
    for nid in by_id:
        walk(nid)
    dfs_index = {nid: idx for idx, nid in enumerate(dfs_order)}

    chain_of: dict[str, list[str]] = {}
    for nid in by_id:
        chain: list[str] = []
        cur: str | None = nid
        visited: set[str] = set()
        while cur is not None and cur in by_id and cur not in visited:
            visited.add(cur)
            chain.append(cur)
            cur = parent_of.get(cur)
        chain.reverse()
        chain_of[nid] = chain

    def lcp_len(a: list[str], b: list[str]) -> int:
        count = 0
        for x, y in zip(a, b):
            if x != y:
                break
            count += 1
        return count

    remaining: dict[str, set[str]] = {}
    for node_id, entry in by_id.items():
        deps = {str(item) for item in (entry.node.get("prerequisites") or []) if str(item) in by_id}
        parent_id = parent_of.get(node_id)
        if parent_id is not None and parent_id in by_id:
            deps.add(parent_id)
        remaining[node_id] = deps
    result: list[NodeEntry] = []
    last_chain: list[str] = []
    while remaining:
        ready = [node_id for node_id, prerequisites in remaining.items() if not (prerequisites & set(remaining))]
        if not ready:
            return None
        ready.sort(
            key=lambda node_id: (
                -lcp_len(last_chain, chain_of[node_id]),
                dfs_index.get(node_id, len(dfs_index)),
                input_index[node_id],
            )
        )
        node_id = ready[0]
        result.append(by_id[node_id])
        last_chain = chain_of[node_id]
        del remaining[node_id]
    return result


def _title_of(entry: NodeEntry) -> str:
    return str(entry.heading.title if entry.heading else entry.node.get("title"))


def _anchor(node: dict) -> str:
    return "node-%s" % str(node.get("id"))


def _text(value: str) -> str:
    return html.escape(value, quote=True)


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _lang_tag(value: str) -> str:
    normalized = value.strip().lower()
    if normalized.startswith(("zh", "chinese", "简体中文", "繁体中文")):
        return "zh-CN"
    if normalized.startswith(("en", "english")):
        return "en"
    return "zh-CN"


def _slug(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip())
    return normalized.strip("-").lower() or "text"


def _safe_filename(title: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in title).strip("-")
    return cleaned or "learning-map"
