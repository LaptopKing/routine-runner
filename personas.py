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
            "Check keyboard shortcuts and command ergonomics for quick replies without hunting for UI buttons.",
        ],
        "dx_attacks": [
            "Verify CLI `--help`, interactive prompts, and TUI renderers exit cleanly on Ctrl+C/q/EOF without leaving broken terminal state.",
        ],
        "surface_missions": {
            "web-ui": "Tab through primary routes; check focus rings, `<main>`/`<h1>` landmarks, and icon-button ARIA names.",
            "cli-dx": "Verify `--help`, flag completion clarity, and clean exit on Ctrl+C/EOF.",
            "tui-ux": "Verify keyboard navigation, flag discoverability, and non-TTY piping.",
            "api-dx": "Verify OpenAPI/docs or status endpoints are navigable and self-describing.",
            "default": "Verify all interactive controls are reachable and operable via keyboard alone.",
        },
    },
    {
        "id": "mobile-commuter-flaky-3g",
        "name": "Nadia — The Mobile Commuter on Flaky 3G",
        "archetype": "mobile_commuter",
        "probe_mode": "mobile-3g",
        "tagline": "One thumb on a 375px phone screen over a slow, jittery connection.",
        "bio": "Reads content and checks dashboards on a cramped commute; impatient with horizontal scroll, tiny hit targets, and silent loading stalls.",
        "mindset": "Anything wider than 375px or stuck spinning without feedback makes me close the tab.",
        "ui_attacks": [
            "Test 375x812 viewport for horizontal overflow, clipped cards, overlapping sticky headers, and <44px touch targets.",
            "Throttle slow API responses and inspect loading skeletons, optimistic UI, and timeout fallback states.",
        ],
        "ux_attacks": [
            "Check whether long URLs, code blocks, or tables break mobile layout or bury primary actions below the fold.",
            "Check readable summaries in mobile clients (concise fields, no wall-of-text overflow).",
        ],
        "dx_attacks": [
            "Check CLI latency on cold start and slow-network graceful timeouts.",
        ],
        "surface_missions": {
            "web-ui": "Inspect 375x812 mobile screenshots and DOM overflow; test delayed API loading states.",
            "cli-dx": "Test narrow 80-col output readability and slow-network timeout handling.",
            "tui-ux": "Test `--cols 80` narrow output truncation and wrapping.",
            "api-dx": "Verify bounded response sizes and graceful timeout/retry headers.",
            "default": "Verify narrow-screen readability and graceful slow-network feedback.",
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
        "surface_missions": {
            "web-ui": "Land on `/` as a brand-new user with empty state; evaluate clarity of the first action.",
            "cli-dx": "Run with no args / `--help` / invalid flags; verify helpful guidance instead of raw tracebacks.",
            "tui-ux": "Run with missing args or nonexistent paths; inspect onboarding clarity.",
            "api-dx": "Verify missing-auth or bad-request responses explain what to fix.",
            "default": "Verify zero-config first-run experience and clear error messages.",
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
        "surface_missions": {
            "web-ui": "Check `/api/health` and API error JSON consistency; verify E2E commands run non-interactively.",
            "cli-dx": "Test `--json` stdout purity, stderr diagnostics, and non-zero exit codes on invalid inputs.",
            "tui-ux": "Verify non-TTY output and CI exit code behavior.",
            "api-dx": "Verify strict JSON Content-Type and deterministic HTTP status codes.",
            "default": "Verify clean stdout/stderr separation and accurate exit codes.",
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
            "Run CLIs and scanners against temp fixtures with spaces, accented filenames, empty files, and broken syntax.",
        ],
        "surface_missions": {
            "web-ui": "Fuzz form inputs, search/filter boxes, and long unbroken title rendering.",
            "cli-dx": "Test commands with empty, quote-heavy, XSS, and Unicode arguments.",
            "api-dx": "Fuzz endpoints with empty bodies, oversized payloads, malformed JSON, and `<script>` tags.",
            "default": "Stress-test boundary inputs, HTML escaping, and whitespace-only payloads.",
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
            "Check terminal table formatting for ragged borders, visual clutter, or ambiguous columns.",
        ],
        "surface_missions": {
            "web-ui": "Visually inspect rendered screenshots on desktop and mobile for layout balance and contrast.",
            "cli-dx": "Inspect terminal output tables and help text for alignment and scannability.",
            "tui-ux": "Inspect overview and detail pages for clean tabular polish.",
            "default": "Audit visual hierarchy, spacing rhythm, and contrast.",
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
        ],
        "dx_attacks": [
            "Inspect CLI subcommand ergonomics: short flags, sensible defaults, and batch/filter options.",
        ],
        "surface_missions": {
            "web-ui": "Measure clicks from landing to primary action or filtering; look for friction.",
            "cli-dx": "Evaluate CLI command ergonomics, short flags, and sensible defaults for daily use.",
            "tui-ux": "Test pagination and filtering ergonomics for rapid triage.",
            "default": "Eliminate repetitive steps and add high-speed defaults.",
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
        "surface_missions": {
            "web-ui": "Inspect API error responses and network logs for leaked internals or fragile cookie flags.",
            "api-dx": "Verify CORS/Origin guards, `127.0.0.1` binding, and structured error responses without stack traces.",
            "cli-dx": "Verify secrets stay out of logs/caches and `.env.example` has zero real credentials.",
            "default": "Audit for leaked internal paths, secrets, or unexpected outbound requests.",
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
        "surface_missions": {
            "web-ui": "Probe primary routes at 200% zoom + reduced motion; check text clipping & readable contrast.",
            "cli-dx": "Verify CLI output uses clear text labels alongside ANSI colors and respects `NO_COLOR=1`.",
            "tui-ux": "Verify TUI renders cleanly with `NO_COLOR=1` and clear text status markers.",
            "default": "Verify resilient reflow at 200% zoom and non-color-only status indicators.",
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
            "Test CLIs with minimal `PATH` / unset optional tools and missing `.env`.",
        ],
        "surface_missions": {
            "web-ui": "Check how UI routes fail gracefully when backing APIs or databases are unavailable.",
            "cli-dx": "Test CLI when optional env vars, binaries, or data dirs are absent.",
            "api-dx": "Verify health/readiness endpoints report missing dependencies cleanly.",
            "default": "Verify graceful degradation and actionable setup messages when dependencies are missing.",
        },
    },
    {
        "id": "high-volume-data-hoarder",
        "name": "Priya — The High-Volume Data Hoarder",
        "archetype": "high_volume",
        "probe_mode": "default",
        "tagline": "Has 500 subscriptions, 10,000 items, and huge monorepos; breaks naive pagination.",
        "bio": "Uses systems at 10x scale; notices missing search/filters, unbounded lists, slow scroll, and truncation bugs.",
        "mindset": "Everything looks cute with 3 test items; show me 200 items and see what collapses.",
        "ui_attacks": [
            "Check list rendering, pagination, search/filter controls, and sticky navigation when items scale up.",
        ],
        "ux_attacks": [
            "Look for missing bulk management, filter resets, or unbounded result dumps.",
        ],
        "dx_attacks": [
            "Test pagination, result caps, and bounded recall/output limits on large inputs.",
        ],
        "surface_missions": {
            "web-ui": "Test list views with many items; inspect filtering, scroll, and pagination.",
            "cli-dx": "Verify bounded output limits and pagination flags on large datasets.",
            "api-dx": "Verify pagination parameters and bounded response payloads.",
            "default": "Verify performance and pagination at 10x normal data volume.",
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
            "Test expired/invalid session cookies and stale deep links (`/unknown-route`).",
        ],
        "ux_attacks": [
            "Verify clear re-login prompts, recoverable 404s, and state refresh controls.",
        ],
        "dx_attacks": [
            "Verify cache directories, lockfiles, and resume commands recover from stale state.",
        ],
        "surface_missions": {
            "web-ui": "Test expired/unauthenticated access and `/not-found` recovery links.",
            "cli-dx": "Verify stale cache/lockfile recovery and schema tolerance in state readers.",
            "default": "Verify graceful recovery from stale caches, expired sessions, and old state files.",
        },
    },
    {
        "id": "busy-solo-operator",
        "name": "Lukas — The Busy Solo Operator",
        "archetype": "solo_operator",
        "probe_mode": "default",
        "tagline": "Checks status from his phone once a day; needs 10-second clarity and safe undo.",
        "bio": "Runs these projects solo alongside day-to-day work; relies on concise alerts, clear diffs, and reversible changes.",
        "mindset": "Show me what broke, what you verified, and what you changed in 5 bullets — don't make me dig.",
        "ui_attacks": [
            "Check status dashboards and summary views for actionable next-step clarity.",
        ],
        "ux_attacks": [
            "Audit notifications, confirmation prompts, and operator controls for signal-to-noise ratio.",
        ],
        "dx_attacks": [
            "Check whether commands support `--dry-run`, clear diff/status summaries, and safe rollback/undo paths.",
        ],
        "surface_missions": {
            "web-ui": "Review admin/status UX and operator error visibility.",
            "cli-dx": "Review `status`, `doctor`, and `--dry-run` ergonomics for fast daily checks.",
            "default": "Improve signal-to-noise ratio and safe `--dry-run` / rollback paths.",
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
            "Probe HTTP endpoints with GET/POST/OPTIONS mismatches and invalid JSON.",
        ],
        "surface_missions": {
            "web-ui": "Inspect frontend error handling when API routes return 4xx/5xx JSON.",
            "api-dx": "Probe endpoints with wrong HTTP methods, invalid JSON, and oversized payloads.",
            "cli-dx": "Probe CLI with malformed config/JSON inputs and unexpected flags.",
            "default": "Ensure invalid inputs return structured 4xx errors, never 500s or crashes.",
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
        "surface_missions": {
            "web-ui": "Verify narrow container/code/URL wrapping in UI cards.",
            "cli-dx": "Run primary commands under `COLUMNS=80 NO_COLOR=1 TERM=dumb` and verify clean alignment.",
            "tui-ux": "Verify `--cols 80` output stays strictly <=80 columns.",
            "default": "Verify 80-column terminal readability and zero raw ANSI leaks under NO_COLOR=1.",
        },
    },
    {
        "id": "multilingual-international-unicode",
        "name": "Eszter — The Multilingual & Unicode User",
        "archetype": "i18n_user",
        "probe_mode": "unicode",
        "tagline": "Tests accented characters, CJK, emoji, and Unicode file/topic names.",
        "bio": "Uses international content across feeds, search queries, titles, and codebases.",
        "mindset": "Mojibake, dropped accents, or `UnicodeEncodeError` in 2026 is an instant bug.",
        "ui_attacks": [
            "Check font rendering of accented Latin, CJK, and emoji characters across web cards and dashboards.",
        ],
        "ux_attacks": [
            "Verify search, slugs, and notifications preserve Unicode cleanly without mangling.",
        ],
        "dx_attacks": [
            "Test UTF-8 encoding in file reads/writes, subprocess calls, and JSON outputs (`ensure_ascii=False`).",
        ],
        "surface_missions": {
            "web-ui": "Verify international/accented titles, search filters, and emoji rendering.",
            "cli-dx": "Test CLI search/input/output with accented Unicode and non-ASCII filenames.",
            "api-dx": "Test JSON API endpoints with UTF-8 payloads and `ensure_ascii=False`.",
            "default": "Verify end-to-end UTF-8 handling without mojibake or encoding errors.",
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
            "Navigate forward and hit browser Back/Reload; verify URL params and UI state stay coherent.",
        ],
        "ux_attacks": [
            "Check whether form submits lock during flight and re-enable cleanly on error.",
        ],
        "dx_attacks": [
            "Verify idempotency and lock handling on repeated CLI runs or interrupted pipelines.",
        ],
        "surface_missions": {
            "web-ui": "Rapidly toggle filters/tabs and test browser Back/Reload; check double-submit guards.",
            "cli-dx": "Run repeated invocations and verify idempotent writes and safe lock handling.",
            "default": "Verify idempotency and in-flight guards against rapid repeated actions.",
        },
    },
    {
        "id": "clean-room-doc-verifier",
        "name": "Hannah — The Clean-Room Docs & Contract Verifier",
        "archetype": "clean_room",
        "probe_mode": "default",
        "tagline": "Follows README, docs, and `--help` word-for-word to catch stale docs and broken flags.",
        "bio": "Treats documentation and CLI flags as a binding contract; flags drift between docs and reality.",
        "mindset": "If the README says `--foo` works and the CLI throws unrecognized arguments, that's a DX bug.",
        "ui_attacks": [
            "Verify UI copy, badges, and help tooltips match actual current capabilities (no dead/renamed links).",
        ],
        "ux_attacks": [
            "Check navigation links, footer links, and 404 recovery links for dead ends.",
        ],
        "dx_attacks": [
            "Cross-check every command and flag advertised in `README.md` against actual `--help` / parser behavior.",
        ],
        "surface_missions": {
            "web-ui": "Verify navigation links, `/not-found` recovery links, and UI copy accuracy.",
            "cli-dx": "Cross-check `--help` subcommands and flags against `README.md` verbatim.",
            "default": "Verify documentation matches actual implemented behavior and flags.",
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
            "Check scannability of primary views, timelines, and status summaries.",
        ],
        "dx_attacks": [
            "Check summary-first output in CLI overview pages — verdict first, details second.",
        ],
        "surface_missions": {
            "web-ui": "Evaluate above-the-fold clarity and scannability on `/` and primary views.",
            "cli-dx": "Evaluate `status` / `overview` summary-first hierarchy.",
            "default": "Ensure the core value proposition is obvious within 5 seconds.",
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
            "Verify offline-first CLIs never block on network calls unless explicitly requested.",
        ],
        "surface_missions": {
            "web-ui": "Simulate external/network failure in Playwright; verify zero crashes & helpful retry UI.",
            "cli-dx": "Verify offline-first commands run cleanly without network access.",
            "default": "Verify graceful offline degradation and zero blocking external dependencies.",
        },
    },
    {
        "id": "ten-second-curious-visitor",
        "name": "Vera — The 10-Second Curious Visitor",
        "archetype": "desirability_first_impression",
        "probe_mode": "default",
        "tagline": "Decides in 10 seconds whether a project feels exciting, trustworthy, and worth trying right now.",
        "bio": "Discovered the project via a link or GitHub README; skims the hero, screenshots, and first command before deciding to try it or bounce.",
        "mindset": "If I don't feel an immediate 'ooh, I want to try this' spark in 10 seconds, I close the tab.",
        "ui_attacks": [
            "Audit above-the-fold visual hierarchy, typography, contrast, and whether the UI looks crafted rather than generic.",
            "Flag bland empty states, placeholder copy, or dead-looking landing pages that fail to show the product's magic.",
        ],
        "ux_attacks": [
            "Test whether a stranger can experience the core 'aha!' moment in <10 seconds without signing up or reading docs.",
            "Check if interactive controls invite exploration (live previews, instant switching, sample data).",
        ],
        "dx_attacks": [
            "Inspect README.md for a 1-command copy-pasteable quickstart and a real, scannable sample output or visual demo.",
        ],
        "surface_missions": {
            "web-ui": "Land on `/` and primary views: does the visual craft and interactivity make you want to use it?",
            "cli-dx": "Run `--help` / quickstart and read README: does it show concrete value in 10 seconds?",
            "default": "Evaluate 10-second first-impression magnetism and time-to-aha.",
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


def format_persona_brief(
    persona: dict[str, Any],
    recent_history: list[dict[str, Any]],
    active_projects: dict[str, Any] | None = None,
) -> str:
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
        "- **1. Cold-Stranger & Default Leaks:** Check fresh incognito state (settings, `.env`/storage) for prefilled webhooks, tokens, or auto-enabled toggles.",
        "- **2. Real TTFC Latency & Stuck States:** Measure time-to-first-content from homepage CTAs; catch >5s spinners, empty screens without fallback, and missing skeletons.",
        "- **3. Core Promise & Output Quality:** Inspect actual generated output for completeness, deduplication, and relevance.",
        "- **4. Business Logic & Edge Cases:** Stress-test real data flows, CLI flags, schema/type validation, and edge-case inputs.",
        "- **5. Claims vs Reality Alignment:** Compare README/landing copy promises against actual UI/API capabilities and flag misleading wording.",
        "",
        "### Surface Missions",
    ]
    missions = persona.get("surface_missions") or {}
    if active_projects:
        for proj_name, spec in active_projects.items():
            surfaces = getattr(spec, "surfaces", ()) or ()
            matched = [missions[s] for s in surfaces if s in missions]
            mission_text = matched[0] if matched else missions.get("default", "Audit primary user journeys.")
            lines.append(f"- **{proj_name}** (`{', '.join(surfaces) or 'default'}`): {mission_text}")
    else:
        for surface, mission in missions.items():
            lines.append(f"- **{surface}:** {mission}")

    if recent_history:
        lines.append("")
        lines.append("### Previous Personas (DO NOT repeat these exact angles today)")
        for item in recent_history:
            notes = "; ".join(item.get("notes") or []) or "general sweep"
            lines.append(f"- `{item.get('date')}` **{item.get('name')}** (`{item.get('archetype')}`): {notes}")

    return "\n".join(lines)
