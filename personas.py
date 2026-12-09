"""Daily rotating adversarial Persona engine for real-world UI, UX, and DX attacks."""

from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path
from typing import Any

PERSONA_DECK: list[dict[str, Any]] = [
    {
        "id": "keyboard-only-navigator",
        "name": "Morgan — The Keyboard-Only Navigator",
        "archetype": "accessibility",
        "probe_mode": "keyboard",
        "tagline": "Never touches a mouse; navigates strictly via Tab, Enter, Escape, and screen-reader landmarks.",
        "bio": "Uses only keyboard shortcuts, expects visible focus rings, logical tab order, Escape-to-close modals, and semantic landmarks.",
        "mindset": "If a control cannot be reached, triggered, and dismissed without a trackpad, it is broken.",
        "ui_attacks": [
            "Audit focus-visible styles, keyboard tab traps, skip links, and modal Escape/return-focus behavior.",
            "Verify every icon-only button, toggle, and link has an accessible name and non-ambiguous ARIA role.",
        ],
        "ux_attacks": [
            "Walk end-to-end flows with Tab/Shift+Tab/Enter only; flag unreachable filters, tabs, or hidden triggers.",
            "Check Discord bot/command ergonomics for quick keyboard replies without hunting for UI buttons.",
        ],
        "dx_attacks": [
            "Verify CLI `--help`, interactive prompts, and TUI renderers exit cleanly on Ctrl+C/q/EOF without leaving broken terminal state.",
        ],
        "project_missions": {
            "getmynews": "Tab through `/`, `/today`, and `/workbench`; check focus rings, `<main>`/`<h1>` landmarks, and icon-button ARIA names.",
            "cephalo": "Tab through DeepWiki timeline/heatmap dashboard and inspect keyboard accessibility; test `cephalo` CLI flag completion/help clarity.",
            "quadrel": "Tab through `landing/index.html` suggestion form and verify validation error announcements + focus order.",
            "code-audit": "Verify `render.py` keyboard/flag discoverability (`--page`, `--filter`, `--cols`) and non-TTY piping.",
            "code-performance": "Verify `render.py` proposal navigation (`--resolve`, `--page show`) and unambiguous CLI examples.",
            "script-anything": "Verify `sa.py --help`, `batch`, and `run --hook` work cleanly non-interactively with clear exit codes.",
            "code-legal": "Verify `scan.py --help` / missing args behavior and check non-interactive exit codes.",
        },
    },
    {
        "id": "mobile-commuter-flaky-3g",
        "name": "Nadia — The Mobile Commuter on Flaky 3G",
        "archetype": "mobile_commuter",
        "probe_mode": "mobile-3g",
        "tagline": "One thumb on a 375px phone screen over a slow, jittery connection.",
        "bio": "Reads news and checks dashboards on a cramped commute; impatient with horizontal scroll, tiny hit targets, and silent loading stalls.",
        "mindset": "Anything wider than 375px or stuck spinning without feedback makes me close the tab.",
        "ui_attacks": [
            "Test 375x812 viewport for horizontal overflow, clipped cards, overlapping sticky headers, and <44px touch targets.",
            "Throttle slow API responses and inspect loading skeletons, optimistic UI, and timeout fallback states.",
        ],
        "ux_attacks": [
            "Check whether long URLs, code blocks, or tables break mobile layout or bury primary actions below the fold.",
            "Check readable summaries in Discord mobile client (concise embed fields, no wall-of-text overflow).",
        ],
        "dx_attacks": [
            "Check CLI latency on cold start (`cephalo search`, `quadrel.py --help`) and slow-network graceful timeouts.",
        ],
        "project_missions": {
            "getmynews": "Inspect mobile `/`, `/today`, `/workbench` screenshots and DOM overflow; test delayed `/api/digest/dispatch` states.",
            "cephalo": "Inspect DeepWiki dashboard at 375px mobile viewport (`dashboard_style.css`) for overflow or unreadable heatmaps.",
            "quadrel": "Inspect `landing/index.html` mobile layout and suggestion submit UX on slow responses.",
            "code-audit": "Test `render.py --cols 80` narrow output readability.",
            "code-performance": "Test `render.py --cols 80` narrow output truncation and wrapping.",
            "script-anything": "Test `sa.py` output byte/line caps (`--max-lines`, `--max-bytes`, `--max-chars`) so huge minified files never flood small screens.",
            "code-legal": "Verify `leads.txt` line lengths and excerpt caps stay readable on narrow screens.",
        },
    },
    {
        "id": "impatient-first-timer",
        "name": "Sam — The Impatient First-Timer",
        "archetype": "first_timer",
        "probe_mode": "default",
        "tagline": "Never read the README; clicks the biggest button and runs commands with zero args.",
        "bio": "Expects immediate onboarding, zero jargon, clear empty states, and self-explanatory CLI usage in under 30 seconds.",
        "mindset": "If I get a blank screen, cryptic flag error, or 50-line stack trace on my first try, I bounce.",
        "ui_attacks": [
            "Inspect onboarding flows, empty states, 404 recovery paths, and CTAs above the fold.",
            "Verify error banners explain what happened AND what to click/do next.",
        ],
        "ux_attacks": [
            "Test zero-argument invocations of CLIs and fresh-user journeys with empty/no-data states.",
            "Check whether READMEs and `--help` examples actually work verbatim.",
        ],
        "dx_attacks": [
            "Audit error messages when required env vars, DBs, or optional dependencies are absent — should guide, not crash.",
        ],
        "project_missions": {
            "getmynews": "Land on `/` and `/workbench` as a brand-new user with zero subscriptions; evaluate clarity of first action.",
            "cephalo": "Run `cephalo` with no args / `--help` / invalid flags; inspect DeepWiki empty-state UX.",
            "quadrel": "Run `quadrel.py` with no args and test `landing` form submission feedback for first-time visitors.",
            "code-audit": "Run `scan.py` and `render.py` with missing args or nonexistent paths; inspect onboarding clarity.",
            "code-performance": "Run `scan.py` and `render.py` without `ast-grep`/`hyperfine`; evaluate helpfulness of fallback guidance.",
            "script-anything": "Run `sa.py` with missing args and check `SKILL.md` / `README.md` clarity for a user running `sa` for the first time.",
            "code-legal": "Run `scan.py` with missing args or nonexistent scope; inspect README/SKILL clarity for first-time users.",
        },
    },
    {
        "id": "unix-pipeline-ci-engineer",
        "name": "Devon — The Unix Pipeline & CI Engineer",
        "archetype": "ci_integrator",
        "probe_mode": "default",
        "tagline": "Pipes everything into jq, checks exit codes, and refuses noisy ANSI logs on stdout.",
        "bio": "Automates developer tools in CI/systemd/cron; needs clean stdout/stderr separation, machine-readable JSON, and reliable exit codes.",
        "mindset": "Data goes to stdout, warnings go to stderr, and failures MUST return non-zero.",
        "ui_attacks": [
            "Verify status/health endpoints return consistent JSON Content-Type and accurate HTTP status codes.",
        ],
        "ux_attacks": [
            "Inspect copy-pasteable CLI/API outputs and deterministic exit statuses across subcommands.",
        ],
        "dx_attacks": [
            "Test `--json` / JSON outputs for stray log lines or print noise corrupting `jq` parsing.",
            "Verify nonzero exit codes on bad inputs/missing scopes and zero unintended writes in read-only runs.",
        ],
        "project_missions": {
            "getmynews": "Check `/api/health` and API error JSON consistency; verify Playwright/test commands work cleanly non-interactively.",
            "cephalo": "Test `cephalo search \"...\" --json`, `cephalo profile --json`, and `cephalo status` for strict JSON purity on stdout.",
            "quadrel": "Test `quadrel.py channels list`, `art catalog`, and dry-run commands for clean scriptable outputs and exit codes.",
            "code-audit": "Verify `scan.py` prints ONLY `facts.json` path on stdout and sends diagnostics to stderr; verify exit code on invalid scope.",
            "code-performance": "Verify `scan.py` and `render.py --resolve` stdout purity and CI exit code behavior.",
            "script-anything": "Test `sa.py --json` stdout purity, `batch --steps` exit code propagation, and zero stray stderr noise on success.",
            "code-legal": "Verify `scan.py` prints ONLY `facts.json` path on stdout and returns non-zero on invalid paths.",
        },
    },
    {
        "id": "chaos-input-fuzzer",
        "name": "Roxy — The Chaos Input Fuzzer",
        "archetype": "hostile_input",
        "probe_mode": "unicode",
        "tagline": "Pastes emojis, 10KB strings, script tags, empty spaces, and weird URLs into every box.",
        "bio": "Stress-tests boundary conditions, validation error handling, XSS/HTML escaping, and whitespace-only inputs.",
        "mindset": "Your happy-path regex won't survive five seconds with my clipboard.",
        "ui_attacks": [
            "Inject `<script>alert(1)</script>`, super-long unbroken tokens, and Unicode strings into UI forms and preview cards.",
            "Verify text wraps cleanly (`overflow-wrap`) without breaking card layout or executing HTML.",
        ],
        "ux_attacks": [
            "Submit whitespace-only inputs, oversized payloads, and duplicate entries; verify clear, friendly 4xx validation messages.",
        ],
        "dx_attacks": [
            "Run scanners and CLIs against temp repos with spaces, Hungarian accents, empty files, and broken syntax.",
        ],
        "project_missions": {
            "getmynews": "Fuzz custom RSS URL inputs, topic search/filter boxes, and long headline rendering in `/today` & `/workbench`.",
            "cephalo": "Test `cephalo search` with empty/quote-heavy/XSS/Unicode queries and DeepWiki dashboard HTML escaping.",
            "quadrel": "Fuzz `POST /api/topic-suggestions` (empty, >1000 chars, malformed JSON, non-object JSON, `<script>` tags).",
            "code-audit": "Scan fixture repo containing invalid UTF-8 bytes, syntax errors, and accented filenames.",
            "code-performance": "Scan fixture repo containing empty files, broken syntax, and accented filenames.",
            "script-anything": "Fuzz `sa.py search`, `outline`, `replace`, and `query` with binary NUL bytes, broken syntax, empty patterns, and Hungarian accents.",
            "code-legal": "Fuzz `scan.py` with malformed `package.json`/`package-lock.json`, GPL/AGPL deps, and accented filenames.",
        },
    },
    {
        "id": "visual-editorial-critic",
        "name": "Clara — The Visual & Editorial Critic",
        "archetype": "visual_critic",
        "probe_mode": "default",
        "tagline": "Design director obsessed with contrast, visual hierarchy, alignment, and zero AI-slop.",
        "bio": "Inspects screenshots side-by-side at desktop and mobile widths for spacing rhythm, broken icons, low contrast, and layout polish.",
        "mindset": "If typography, alignment, or contrast feels cheap or cluttered, users won't trust the product.",
        "ui_attacks": [
            "Review actual rendered screenshots (`read_file` on PNGs) for spacing imbalance, clipped labels, and broken images.",
            "Audit color contrast ratios, badge density, dark/light surface consistency, and visual hierarchy.",
        ],
        "ux_attacks": [
            "Evaluate information density and scannability of primary reading views and dashboards.",
        ],
        "dx_attacks": [
            "Check terminal table formatting (`render.py`, `cephalo` tables) for ragged borders, visual clutter, or ambiguous columns.",
        ],
        "project_missions": {
            "getmynews": "Visually inspect rendered screenshots of `/`, `/today`, `/workbench`, `/not-found` on desktop and mobile.",
            "cephalo": "Visually inspect DeepWiki `dashboard_index.html` & `dashboard_style.css` screenshots for layout balance and contrast.",
            "quadrel": "Visually inspect `landing/index.html` screenshots and check typography, spacing, and CTA contrast.",
            "code-audit": "Inspect `render.py` overview & security pages for alignment and scannability.",
            "code-performance": "Inspect `render.py` overview & proposals pages for clean tabular polish.",
            "script-anything": "Review `benchmarks/SCOREBOARD.md` and `sa.py` plain-text output clarity and scannability.",
            "code-legal": "Review `leads.txt` section hierarchy, severity tags, and readability.",
        },
    },
    {
        "id": "keyboard-shortcut-power-user",
        "name": "Viktor — The High-Speed Power User",
        "archetype": "power_user",
        "probe_mode": "default",
        "tagline": "Wants fast shortcuts, bulk actions, zero confirmation bloat, and dense workflows.",
        "bio": "Uses the tools every single day; hates repetitive clicks, missing defaults, and sluggish multi-step forms.",
        "mindset": "Every extra click or mandatory flag wastes seconds I repeat 50 times a week.",
        "ui_attacks": [
            "Check interactive flows for excessive modals, missing quick-filters, or slow multi-click toggles.",
        ],
        "ux_attacks": [
            "Evaluate keyboard shortcuts, quick navigation between main views, and sensible smart defaults.",
            "Check Discord bot commands (`quadrel` / `anvil`) for shorthand aliases and low-friction replies.",
        ],
        "dx_attacks": [
            "Inspect CLI subcommand ergonomics: short flags, sensible defaults, and batch/filter options.",
        ],
        "project_missions": {
            "getmynews": "Measure clicks from landing/briefing to adding/toggling a topic or filtering feeds; look for friction.",
            "cephalo": "Evaluate CLI command ergonomics (`search`, `record`, `specialty`) for fast daily capture & recall.",
            "quadrel": "Evaluate CLI & Discord bot workflow ergonomics for picking topics, inspecting episodes, and re-running stages.",
            "code-audit": "Test `render.py --page` / `--filter` / `--n` pagination ergonomics for rapid triage.",
            "code-performance": "Test `scan.py --files` targeted runs and `render.py --resolve` handoff speed.",
            "script-anything": "Measure `sa.py batch` speed and test `sa` global launcher / `scaffold` ergonomics for rapid multi-step scripting.",
            "code-legal": "Evaluate `scan.py` speed and whether common flags (`--json`, `--summary`) would improve daily triage.",
        },
    },
    {
        "id": "privacy-security-skeptic",
        "name": "Elena — The Privacy & Trust Skeptic",
        "archetype": "privacy_skeptic",
        "probe_mode": "default",
        "tagline": "Inspects network tabs, cookies, error leaks, CORS headers, and local-only claims.",
        "bio": "Reads response headers and network requests; flags accidental third-party pings, verbose stack traces, and permissive CORS.",
        "mindset": "Don't leak internal paths, secrets, or unexpected outbound calls to users.",
        "ui_attacks": [
            "Check browser network requests on `/` and dashboards for unexpected external beacons or leaky error payloads.",
        ],
        "ux_attacks": [
            "Verify privacy disclosures, safe error messages (no raw SQL/filesystem traces in UI/API responses), and clear data controls.",
        ],
        "dx_attacks": [
            "Check `.env.example` / credentials handling, file permissions, and daemon/server binding (`127.0.0.1` vs `0.0.0.0`) & CORS policies.",
        ],
        "project_missions": {
            "getmynews": "Inspect API error responses and client bundles/network logs for leaked internals or fragile auth cookie flags.",
            "cephalo": "Verify `wiki serve` CORS/Origin guards and daemon `127.0.0.1` binding; verify no cloud leaks in local mode.",
            "quadrel": "Inspect `landing_server.py` headers, body limits, and error JSON; verify `credentials/` & `.env` stay excluded.",
            "code-audit": "Verify `scan.py` flags real secret/CORS risks cleanly without confusing error logs.",
            "code-performance": "Verify cache files in `~/.cache/code-performance` do not leak sensitive code snippets unexpectedly.",
            "script-anything": "Audit `sa.py run` (`DEVNULL` stdin, no `shell=True` by default), `replace` atomic temp permissions, and `.gitignore` filtering.",
            "code-legal": "Verify `code-legal` itself has a `LICENSE` or clear ownership and doesn't leak code snippets outside `~/.cache/code-legal`.",
        },
    },
    {
        "id": "low-vision-200pct-zoom",
        "name": "Arthur — The Low-Vision 200% Zoom User",
        "archetype": "low_vision",
        "probe_mode": "zoom-200",
        "tagline": "Runs browser at 200% zoom and prefers-reduced-motion; needs resilient reflow.",
        "bio": "Relies on browser zoom and high contrast; catches fixed-pixel heights, truncated buttons, and jarring motion.",
        "mindset": "Zooming in to read shouldn't push buttons off-screen or trap text inside fixed boxes.",
        "ui_attacks": [
            "Render web UIs under 200% zoom / narrow effective width and `prefers-reduced-motion: reduce`.",
            "Check for clipped text (`overflow: hidden` hiding labels), overlapping badges, and fixed pixel containers.",
        ],
        "ux_attacks": [
            "Verify font sizes, readable line heights, and contrast on muted text, placeholders, and badges.",
        ],
        "dx_attacks": [
            "Verify CLI/TUI outputs respect `NO_COLOR` / readable contrast and don't rely solely on color to convey pass/fail.",
        ],
        "project_missions": {
            "getmynews": "Probe `/`, `/today`, `/workbench` at 200% zoom + reduced motion; check text clipping & readable contrast.",
            "cephalo": "Probe DeepWiki dashboard at 200% zoom + reduced motion; inspect heatmap legend & timeline card legibility.",
            "quadrel": "Probe `landing/index.html` at 200% zoom; verify CTA buttons and form inputs stay unclipped.",
            "code-audit": "Verify `render.py` uses clear text labels alongside ANSI colors and handles `NO_COLOR=1`.",
            "code-performance": "Verify `render.py` uses clear text labels alongside colors and degrades cleanly when `NO_COLOR=1`.",
            "script-anything": "Verify `sa.py` text output is plain, high-signal, and clear without relying on ANSI colors.",
            "code-legal": "Verify `leads.txt` uses plain clear text labels without relying on color formatting.",
        },
    },
    {
        "id": "broken-env-missing-deps-dev",
        "name": "Toby — The Broken-Environment Developer",
        "archetype": "broken_env_dev",
        "probe_mode": "default",
        "tagline": "Half the optional binaries are missing, DB is offline, and env vars aren't set yet.",
        "bio": "Clones the repo on a fresh laptop without optional tools or running backing services; tests graceful degradation.",
        "mindset": "Tell me clearly what's missing and how to fix it instead of crashing with KeyError or ENOENT.",
        "ui_attacks": [
            "Check UI behavior when backing APIs or databases are offline or return 503/500 errors.",
        ],
        "ux_attacks": [
            "Verify graceful fallback banners instead of blank white screens or infinite spinners when services are down.",
        ],
        "dx_attacks": [
            "Test CLIs with minimal `PATH` / unset optional tools (`ast-grep`, `semgrep`, `hyperfine`, `CHROME_BIN`) and missing `.env`.",
        ],
        "project_missions": {
            "getmynews": "Check how UI routes & API handlers fail gracefully when Postgres/Redis are unavailable.",
            "cephalo": "Test `cephalo` CLI & `wiki serve` when optional data dirs or daemon are absent/offline.",
            "quadrel": "Test `quadrel.py` behavior when optional env vars (`QUADREL_YT_*`, Discord token) are missing.",
            "code-audit": "Verify `scan.py` messaging when external scanners (`semgrep`, `gitleaks`, `osv-scanner`) are not installed.",
            "code-performance": "Verify `scan.py` & `render.py` behavior when `ast-grep` / `hyperfine` are absent (like on this machine!).",
            "script-anything": "Test `sa.py probe`, `install.py`, and `benchmarks/measure.py` with missing optional binaries (`rg`, `pytest`) to verify clean fallbacks.",
            "code-legal": "Verify `scan.py` degrades cleanly when `pip-licenses`, `license-checker`, or `cargo-license` are missing.",
        },
    },
    {
        "id": "high-volume-data-hoarder",
        "name": "Priya — The High-Volume Data Hoarder",
        "archetype": "high_volume",
        "probe_mode": "default",
        "tagline": "Has 500 subscriptions, 10,000 memories, and huge monorepos; breaks naive pagination.",
        "bio": "Uses systems at 10x scale; notices missing search/filters, unbounded lists, slow scroll, and truncation bugs.",
        "mindset": "Everything looks cute with 3 test items; show me 200 items and see what collapses.",
        "ui_attacks": [
            "Check list rendering, pagination, search/filter controls, and sticky navigation when items scale up.",
        ],
        "ux_attacks": [
            "Look for missing bulk management, filter resets, or unbounded result dumps.",
        ],
        "dx_attacks": [
            "Test `render.py` pagination (`--n`, `--rows`), `scan.py` caps (`MAX_LEADS`), and `cephalo` bounded recall limits.",
        ],
        "project_missions": {
            "getmynews": "Test `/today` & `/workbench` with many topics/articles; inspect filtering, scroll, and feed list manageability.",
            "cephalo": "Test DeepWiki timeline/heatmap with large `prompts.jsonl` and `cephalo search` result boundedness.",
            "quadrel": "Inspect `episodes` listing, `topic_history` growth, and `review_queue.json` management at scale.",
            "code-audit": "Test `render.py` pagination (`--page`, `--n`, `--rows`) and `--filter` behavior on large `facts.json`.",
            "code-performance": "Test `render.py` pagination and `leads.txt` ranking clarity on large repos (`getmynews`, `quadrel`).",
            "script-anything": "Test `sa.py scan`, `search`, and `outline` caps (`--max-files`, `--max-matches`, `--max-items`) on large repos like `getmynews`.",
            "code-legal": "Verify `scan.py` caps (`hits >= 200`, `dep_risks[:50]`) handle huge lockfiles like `getmynews` cleanly.",
        },
    },
    {
        "id": "returning-user-stale-state",
        "name": "Marco — The Returning User With Stale State",
        "archetype": "returning_user",
        "probe_mode": "default",
        "tagline": "Comes back after 2 weeks with expired cookies, stale cache, or old schema files.",
        "bio": "Encounters stale session tokens, outdated URLs, leftover cache files, and partial migration states.",
        "mindset": "Old bookmarks and expired sessions shouldn't trap me in a redirect loop or broken state.",
        "ui_attacks": [
            "Test expired/invalid session cookies and stale deep links (`/unknown-route`, `/today?topic=deleted`).",
        ],
        "ux_attacks": [
            "Verify clear re-login prompts, recoverable 404s, and state refresh controls.",
        ],
        "dx_attacks": [
            "Verify cache directories (`~/.cache/code-audit`, `~/.cache/code-performance`), lockfiles, and resume commands recover from stale state.",
        ],
        "project_missions": {
            "getmynews": "Test expired/unauthenticated `/today` & `/workbench` access and `/not-found` recovery links.",
            "cephalo": "Test `cephalo task resume` / stale `docs/wiki` cache refresh & schema tolerance in JSONL readers.",
            "quadrel": "Test resuming partial episode directories and re-running idempotent stages cleanly.",
            "code-audit": "Verify `--history` / cached `facts.json` handling if repo files moved or changed since scan.",
            "code-performance": "Verify `render.py` handling of stale or missing `facts.json` / `proposals.json`.",
            "script-anything": "Test `sa.py install.py` over existing symlinks/hooks and `replace --backup` leftover behavior.",
            "code-legal": "Verify `~/.cache/code-legal` refreshes cleanly when repo files or lockfiles change.",
        },
    },
    {
        "id": "busy-solo-operator",
        "name": "Lukas — The Busy Solo Operator",
        "archetype": "solo_operator",
        "probe_mode": "default",
        "tagline": "Checks Discord from his phone once a day; needs 10-second status clarity and safe undo.",
        "bio": "Runs these projects solo alongside day-to-day work; relies on concise Discord alerts, clear diffs, and reversible changes.",
        "mindset": "Show me what broke, what you verified, and what you changed in 5 bullets — don't make me dig.",
        "ui_attacks": [
            "Check status dashboards and summary views for actionable next-step clarity.",
        ],
        "ux_attacks": [
            "Audit Discord messages/embeds, confirmation prompts, and operator controls for signal-to-noise ratio.",
        ],
        "dx_attacks": [
            "Check whether commands support `--dry-run`, clear diff/status summaries, and safe rollback/undo paths.",
        ],
        "project_missions": {
            "getmynews": "Review admin/workbench status UX and operator error visibility for feed/worker failures.",
            "cephalo": "Review `cephalo status`, `digest`, and `doctor` ergonomics for fast daily operator health checks.",
            "quadrel": "Review `quadrel` Discord topic slate & bot feedback clarity, plus `--dry-run` safety on YouTube/production commands.",
            "code-audit": "Review `render.py` overview page signal-to-noise for busy solo devs.",
            "code-performance": "Review `render.py` overview & proposal gain summaries for fast decision making.",
            "script-anything": "Review `--quiet-ok`, `--dry-run`, and `benchmarks/SCOREBOARD.md` clarity for quick daily ROI review.",
            "code-legal": "Review `leads.txt` summary clarity for quick daily license/privacy triage.",
        },
    },
    {
        "id": "malformed-api-consumer",
        "name": "Sora — The Malformed API Consumer",
        "archetype": "api_breaker",
        "probe_mode": "default",
        "tagline": "Sends wrong HTTP methods, missing Content-Type, broken JSON, and huge bodies.",
        "bio": "Treats every local HTTP/REST/MCP endpoint like a hostile public API to uncover unhandled 500s.",
        "mindset": "An invalid request must return a structured 4xx JSON error, never a 500 or socket hangup.",
        "ui_attacks": [
            "Check how frontend views behave when backend endpoints return 400/422/500 JSON errors.",
        ],
        "ux_attacks": [
            "Verify actionable API error bodies (`{error: ...}`) instead of HTML error pages or empty bodies.",
        ],
        "dx_attacks": [
            "Probe HTTP endpoints (`quadrel` landing, `cephalo` daemon/wiki, `getmynews` APIs) with GET/POST/OPTIONS mismatches and invalid JSON.",
        ],
        "project_missions": {
            "getmynews": "Inspect API routes for input validation consistency and structured JSON error handling.",
            "cephalo": "Probe DeepWiki `/api/timeline`, `/api/heatmap`, `/api/record` & Rust daemon `/health`/`/ingest` edge cases.",
            "quadrel": "Probe `POST /api/topic-suggestions` with wrong method (`PUT`/`DELETE`), missing `Content-Length`, invalid JSON, oversized payload.",
            "code-audit": "Probe `scan.py` & `render.py` with malformed JSON inputs and unexpected flags.",
            "code-performance": "Probe `render.py` with malformed `facts.json` or non-numeric `--resolve` inputs.",
            "script-anything": "Probe `sa.py batch --steps`, `query` on broken JSON/TOML, and `run --hook` with malformed stdin JSON.",
            "code-legal": "Probe `scan.py` against broken `package.json`/`package-lock.json` and unreadable files.",
        },
    },
    {
        "id": "narrow-80col-nocolor-ssh",
        "name": "Bram — The 80-Column No-Color SSH Engineer",
        "archetype": "narrow_tty",
        "probe_mode": "default",
        "tagline": "Works over SSH in an 80x24 terminal with TERM=dumb and NO_COLOR=1.",
        "bio": "Zero tolerance for Unicode box-art breaking at 80 columns or ANSI escape codes polluting plain logs.",
        "mindset": "If your CLI table wraps across lines at 80 columns, it's unreadable.",
        "ui_attacks": [
            "Verify monospace code/log viewers in web UIs wrap or scroll cleanly without overflowing containers.",
        ],
        "ux_attacks": [
            "Inspect CLI tables, progress output, and help text at 80 columns.",
        ],
        "dx_attacks": [
            "Run CLIs with `COLUMNS=80 NO_COLOR=1 TERM=dumb` and inspect formatting, truncation, and raw ANSI escape leaks.",
        ],
        "project_missions": {
            "getmynews": "Verify narrow container/code/URL wrapping in UI cards and E2E terminal logs.",
            "cephalo": "Run `cephalo search`, `specialty list`, and `status` under `COLUMNS=80 NO_COLOR=1`.",
            "quadrel": "Run `quadrel.py --help`, `channels list`, `art catalog` under `COLUMNS=80 NO_COLOR=1`.",
            "code-audit": "Run `render.py --cols 80` across all pages and verify strict <=80 width and clean alignment.",
            "code-performance": "Run `render.py --cols 80` across all pages and verify strict <=80 width.",
            "script-anything": "Run `sa.py` plain-text commands at 80 columns and `TERM=dumb` to verify bounded readable lines.",
            "code-legal": "Inspect `leads.txt` line widths and wrapping at 80 columns.",
        },
    },
    {
        "id": "multilingual-hungarian-unicode",
        "name": "Eszter — The Multilingual & Hungarian Unicode User",
        "archetype": "i18n_user",
        "probe_mode": "unicode",
        "tagline": "Tests accented characters (ő, ű, é, á), mixed languages, and Unicode file/topic names.",
        "bio": "Uses Hungarian & international content across news feeds, memories, video titles, and codebases.",
        "mindset": "Mojibake, dropped accents, or `UnicodeEncodeError` in 2026 is an instant bug.",
        "ui_attacks": [
            "Check font rendering of `ő`/`ű`/`é`/`á` and CJK/emoji characters across web cards and dashboards.",
        ],
        "ux_attacks": [
            "Verify search, slugs, and Discord notifications preserve accented Unicode cleanly without mangling.",
        ],
        "dx_attacks": [
            "Test UTF-8 encoding in file reads/writes, subprocess calls, and JSON outputs (`ensure_ascii=False` vs escaped).",
        ],
        "project_missions": {
            "getmynews": "Verify international/accented feed titles, search filters, and language selector UX.",
            "cephalo": "Test `cephalo search` & DeepWiki timeline with Hungarian/accented queries (`Árvíztűrő tükörfúrógép`).",
            "quadrel": "Test `POST /api/topic-suggestions` and slug/title handling with accented Unicode strings.",
            "code-audit": "Test scanning files with Unicode names and non-ASCII string literals.",
            "code-performance": "Test scanning files with Unicode names and verifying `leads.txt` UTF-8 output.",
            "script-anything": "Test `sa.py search`, `slice`, `outline`, and `replace` on accented filenames (`árvíz.py`) and UTF-8 JSON output.",
            "code-legal": "Test `scan.py` on accented filenames (`árvíz.py`) and UTF-8 source files.",
        },
    },
    {
        "id": "rage-clicker-back-button",
        "name": "Zack — The Rage-Clicker & Back-Button Abuser",
        "archetype": "rage_clicker",
        "probe_mode": "rage-click",
        "tagline": "Double-clicks submit buttons, hits browser Back mid-fetch, and cancels half-way.",
        "bio": "Exposes race conditions, duplicate submissions, unguarded double-submits, and broken browser history state.",
        "mindset": "If clicking Submit twice creates two records or freezes the button forever, I found a real bug.",
        "ui_attacks": [
            "Double-click interactive toggles/buttons in Playwright; verify disabled/in-flight guards and zero uncaught errors.",
            "Navigate forward and hit browser Back/Reload; verify URL params and React state stay coherent.",
        ],
        "ux_attacks": [
            "Check whether form submits lock during flight and re-enable cleanly on error.",
        ],
        "dx_attacks": [
            "Verify idempotency and lock handling on repeated CLI runs or interrupted pipelines.",
        ],
        "project_missions": {
            "getmynews": "Rapidly toggle filters/tabs and test browser Back/Reload between `/`, `/today`, and `/workbench`.",
            "cephalo": "Test rapid tab switching/search input bursts in DeepWiki dashboard and concurrent safe locks.",
            "quadrel": "Double-click submit on `landing/index.html` and check in-flight button disabling & duplicate prevention.",
            "code-audit": "Run repeated `scan.py` invocations and verify deterministic idempotent cache writes.",
            "code-performance": "Run repeated `scan.py` invocations and verify deterministic idempotent cache writes.",
            "script-anything": "Run `hook-install` twice for idempotency and verify `replace` atomic sibling temp cleanup.",
            "code-legal": "Run `scan.py` twice on the same scope to confirm deterministic idempotent cache output.",
        },
    },
    {
        "id": "clean-room-doc-verifier",
        "name": "Hannah — The Clean-Room Docs & Contract Verifier",
        "archetype": "clean_room",
        "probe_mode": "default",
        "tagline": "Follows README, SKILL.md, and `--help` word-for-word to catch stale docs and broken flags.",
        "bio": "Treats documentation and CLI flags as a binding contract; flags drift between docs and reality.",
        "mindset": "If the README says `--foo` works and the CLI throws unrecognized arguments, that's a DX bug.",
        "ui_attacks": [
            "Verify UI copy, badges, and help tooltips match actual current capabilities (no dead/renamed links).",
        ],
        "ux_attacks": [
            "Check navigation links, footer links, and 404 recovery links for dead ends.",
        ],
        "dx_attacks": [
            "Cross-check every command and flag advertised in `README.md` / `SKILL.md` against actual `--help` / parser behavior.",
        ],
        "project_missions": {
            "getmynews": "Verify navigation links, `/not-found` recovery links, and `package.json` scripts accuracy.",
            "cephalo": "Cross-check `cephalo --help` subcommands against `README.md` / `AGENTS.md` instructions.",
            "quadrel": "Cross-check `quadrel.py --help` subcommands and `landing/index.html` links/copy.",
            "code-audit": "Verify every flag in `SKILL.md` / `README.md` works identically in `scan.py` & `render.py`.",
            "code-performance": "Verify every flag in `SKILL.md` / `README.md` works identically in `scan.py` & `render.py`.",
            "script-anything": "Cross-check every command and flag in `SKILL.md` & `README.md` against `sa.py --help` and check no banned slop words.",
            "code-legal": "Cross-check `README.md` & `SKILL.md` usage instructions against `scripts/scan.py` behavior.",
        },
    },
    {
        "id": "five-second-exec-skimmer",
        "name": "Owen — The 5-Second Executive Skimmer",
        "archetype": "exec_skimmer",
        "probe_mode": "default",
        "tagline": "Gives every landing page and briefing 5 seconds; judges value proposition and hierarchy.",
        "bio": "Reads only headlines, numbers, and primary buttons; flags buried value, jargon, and noisy dashboards.",
        "mindset": "If I can't explain what this screen does and why I care in 5 seconds, rewrite the hierarchy.",
        "ui_attacks": [
            "Audit above-the-fold composition on desktop (1440x900) and mobile (375x812) screenshots.",
            "Flag competing primary CTAs, walls of boilerplate, or unreadable tiny muted text.",
        ],
        "ux_attacks": [
            "Check scannability of news briefings, memory timelines, and topic slates.",
        ],
        "dx_attacks": [
            "Check summary-first output in CLI overview pages (`render.py`, `cephalo status`) — verdict first, details second.",
        ],
        "project_missions": {
            "getmynews": "Evaluate above-the-fold clarity on `/` and Smart Brevity scannability on `/today`.",
            "cephalo": "Evaluate DeepWiki dashboard & `cephalo status` summary-first hierarchy.",
            "quadrel": "Evaluate `landing/index.html` 5-second value pitch and Discord topic slate scannability.",
            "code-audit": "Evaluate `render.py --page overview` clarity for immediate triage.",
            "code-performance": "Evaluate `render.py --page overview` clarity for immediate bottleneck prioritization.",
            "script-anything": "Evaluate `SKILL.md` trigger clarity and `benchmarks/SCOREBOARD.md` executive summary scannability.",
            "code-legal": "Evaluate `leads.txt` top summary scannability for quick compliance review.",
        },
    },
    {
        "id": "offline-degraded-user",
        "name": "Maeve — The Offline & Airplane-Mode User",
        "archetype": "offline_user",
        "probe_mode": "offline",
        "tagline": "External CDN fonts/APIs fail or return 502; expects local resilience and honest errors.",
        "bio": "Uses tools on airplanes or behind strict firewalls where external fetches fail while localhost still works.",
        "mindset": "External third-party failures should degrade one widget gracefully, never brick the whole app.",
        "ui_attacks": [
            "Block external/secondary requests in Playwright and inspect offline UI fallbacks & retry affordances.",
        ],
        "ux_attacks": [
            "Verify clear offline/retry messages instead of silent hangs or unhandled promise rejections.",
        ],
        "dx_attacks": [
            "Verify offline-first CLIs (`cephalo`, `code-audit`, `code-performance`) never block on network calls unless explicitly requested.",
        ],
        "project_missions": {
            "getmynews": "Simulate API/network failure on `/today` & `/workbench` in Playwright; verify zero unhandled crashes & helpful retry UI.",
            "cephalo": "Verify `cephalo search`, `record`, and `wiki serve` operate 100% locally offline with zero external CDN dependencies.",
            "quadrel": "Verify `landing/index.html` and offline unit/CLI commands work without external network access.",
            "code-audit": "Verify `scan.py --no-tools` and `render.py` run cleanly offline.",
            "code-performance": "Verify `scan.py` and `render.py` run cleanly offline.",
            "script-anything": "Verify `sa.py`, `install.py`, and `benchmarks/measure.py` run 100% offline with Python stdlib only.",
            "code-legal": "Verify `scan.py` runs 100% offline without external network calls.",
        },
    },
]

PERSONAS_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in PERSONA_DECK}


def load_persona_history(state_path: Path) -> dict[str, Any]:
    """Load persona rotation state from disk, returning a safe default structure."""
    if not state_path.is_file():
        return {"by_date": {}, "history": []}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("by_date", {})
            data.setdefault("history", [])
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"by_date": {}, "history": []}


def save_persona_history(state_path: Path, data: dict[str, Any]) -> None:
    """Persist persona rotation state atomically."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(state_path)


def select_daily_persona(
    state_path: Path,
    date_str: str | None = None,
    *,
    force_new: bool = False,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Pick today's non-repeating Persona (idempotent per date unless force_new=True)."""
    today = date_str or dt.date.today().isoformat()
    state = load_persona_history(state_path)
    by_date: dict[str, Any] = state["by_date"]
    history: list[dict[str, Any]] = state["history"]

    if not force_new and today in by_date:
        pid = by_date[today].get("id")
        if pid in PERSONAS_BY_ID:
            return dict(PERSONAS_BY_ID[pid])

    # Determine used IDs in the current cycle
    deck_size = len(PERSONA_DECK)
    used_in_cycle: set[str] = set()
    cycle_tail = history[-(len(history) % deck_size):] if (len(history) % deck_size) != 0 else []
    for item in cycle_tail:
        pid = item.get("id")
        if pid in PERSONAS_BY_ID:
            used_in_cycle.add(pid)

    recent_archetypes = {item.get("archetype") for item in history[-3:] if item.get("archetype")}
    current_id = by_date.get(today, {}).get("id")

    candidates = [
        p for p in PERSONA_DECK
        if p["id"] not in used_in_cycle
        and p["archetype"] not in recent_archetypes
        and (not force_new or p["id"] != current_id)
    ]
    if not candidates:
        candidates = [
            p for p in PERSONA_DECK
            if p["id"] not in used_in_cycle and (not force_new or p["id"] != current_id)
        ]
    if not candidates:
        candidates = [p for p in PERSONA_DECK if not force_new or p["id"] != current_id] or list(PERSONA_DECK)

    chooser = rng or random.SystemRandom()
    chosen = dict(chooser.choice(candidates))

    entry = {
        "date": today,
        "id": chosen["id"],
        "name": chosen["name"],
        "archetype": chosen["archetype"],
        "tagline": chosen["tagline"],
        "notes": [],
    }
    by_date[today] = entry
    if force_new and history and history[-1].get("date") == today:
        history[-1] = entry
    else:
        history.append(entry)
    state["history"] = history[-100:]
    save_persona_history(state_path, state)
    return chosen


def record_persona_findings(
    state_path: Path,
    date_str: str,
    persona_id: str,
    notes: list[str],
) -> None:
    """Attach a concise summary of what this persona attacked/found so future runs avoid repeating it."""
    clean_notes = [str(n).strip()[:160] for n in notes if str(n).strip()][:5]
    if not clean_notes:
        return
    state = load_persona_history(state_path)
    if date_str in state["by_date"] and state["by_date"][date_str].get("id") == persona_id:
        state["by_date"][date_str]["notes"] = clean_notes
    for item in reversed(state["history"]):
        if item.get("date") == date_str and item.get("id") == persona_id:
            item["notes"] = clean_notes
            break
    save_persona_history(state_path, state)


def get_recent_persona_history(state_path: Path, limit: int = 5, exclude_date: str | None = None) -> list[dict[str, Any]]:
    """Return recent persona runs for anti-repetition context."""
    state = load_persona_history(state_path)
    items = [h for h in state.get("history", []) if h.get("date") != exclude_date]
    return items[-limit:]


def format_persona_brief(persona: dict[str, Any], recent_history: list[dict[str, Any]]) -> str:
    """Format a structured Persona attack briefing for the Pass 4 agent prompt."""
    lines = [
        f"## Today's Attack Persona: {persona['name']} (`{persona['id']}`)",
        f"- **Archetype:** `{persona['archetype']}` | **Probe Mode:** `{persona['probe_mode']}`",
        f"- **Tagline:** {persona['tagline']}",
        f"- **Bio:** {persona['bio']}",
        f"- **Mindset:** \"{persona['mindset']}\"",
        "",
        "### Attack Vectors (UI / UX / DX)",
        "- **UI Attacks:** " + " | ".join(persona["ui_attacks"]),
        "- **UX Attacks:** " + " | ".join(persona["ux_attacks"]),
        "- **DX Attacks:** " + " | ".join(persona["dx_attacks"]),
        "",
        "### Builder Review Audit Rubric",
        "- **1. Cold-Stranger & Default Leaks:** Check fresh incognito state (`/channels`, settings, `.env`/storage) for prefilled webhooks, chat IDs, tokens, or auto-enabled toggles.",
        "- **2. Real TTFC Latency & Stuck States:** Measure time-to-first-content from homepage CTAs; catch >5s spinners, empty screens without curated fallback, and missing skeletons.",
        "- **3. Core Promise & Output Quality:** Inspect actual generated output (e.g., real article summaries vs cut-off headlines, duplicate stories across groups, off-topic items).",
        "- **4. Business Logic & Edge Cases:** Stress-test real data flows (dedup similarity, schedule matching, CLI flags, schema/type validation, token/precision telemetry).",
        "- **5. Claims vs Reality Alignment:** Compare README/landing/Reddit copy promises against actual UI/API capabilities and flag misleading wording or missing options.",
        "",
        "### Per-Project Surface Missions",
    ]
    for proj, mission in persona["project_missions"].items():
        lines.append(f"- **{proj}:** {mission}")

    if recent_history:
        lines.append("")
        lines.append("### Previous Personas (DO NOT repeat these exact angles today)")
        for item in recent_history:
            notes = "; ".join(item.get("notes") or []) or "general sweep"
            lines.append(f"- `{item.get('date')}` **{item.get('name')}** (`{item.get('archetype')}`): {notes}")

    return "\n".join(lines)
