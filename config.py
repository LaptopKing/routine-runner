"""Configuration, project inventory, pass definitions, and hardware power detection."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
STATE_DIR = ROOT_DIR / "state"
RUNS_DIR = STATE_DIR / "runs"
LOGS_DIR = ROOT_DIR / "logs"
REPORTS_DIR = ROOT_DIR / "reports"
SCRIPTS_DIR = ROOT_DIR / "scripts"
LOCK_PATH = STATE_DIR / "routine.lock"
FINGERPRINTS_PATH = STATE_DIR / "repo_fingerprints.json"
PERSONA_HISTORY_PATH = STATE_DIR / "persona_history.json"
SA_HISTORY_PATH = STATE_DIR / "script-anything" / "history.jsonl"

ENV_PATH = ROOT_DIR / ".env"
ANVIL_ENV_PATH = Path("/home/strider/projects/anvil/.env")

AGY_BIN = shutil.which("agy") or "/usr/bin/agy"
DEFAULT_AGY_MODEL = "gemini-pro-orchestrator-neon"
AGY_MODEL = os.environ.get("ROUTINE_AGY_MODEL", "").strip() or DEFAULT_AGY_MODEL

SCANNERS = {
    "audit": Path("/home/strider/projects/code-audit/scripts/scan.py"),
    "perf": Path("/home/strider/projects/code-performance/scripts/scan.py"),
    "legal": Path("/home/strider/projects/code-legal/scripts/scan.py"),
}


@dataclass(frozen=True)
class ProjectSpec:
    """Metadata, active surfaces, core promises, and critical journeys for a priority project."""

    name: str
    path: Path
    special_focus: bool
    surfaces: tuple[str, ...]
    description: str
    core_promises: tuple[str, ...] = ()
    critical_journeys: tuple[str, ...] = ()
    business_logic_checks: tuple[str, ...] = ()


PRIORITY_PROJECTS: dict[str, ProjectSpec] = {
    "cephalo": ProjectSpec(
        name="cephalo",
        path=Path("/home/strider/projects/cephalo"),
        special_focus=True,
        surfaces=("cli-dx", "mcp-dx", "daemon-api", "web-ui", "ux"),
        description="Local-first Second Brain CLI, MCP server, Rust daemon, and DeepWiki dashboard.",
        core_promises=(
            "100% local-first memory recall & learning with zero unintended cloud leakage.",
            "Token-efficient CLI/MCP recall (`cephalo search --json` returns clean ranked memories).",
            "Live DeepWiki timeline/heatmap dashboard and local webhook daemon work seamlessly offline.",
        ),
        critical_journeys=(
            "Record memory -> hybrid vector/FTS search -> verify ranked relevance and supersession.",
            "Open DeepWiki dashboard as a fresh browser -> verify timeline/heatmap load without JS/API errors.",
            "Start/probe Rust webhook daemon `/health` and `/api/record` with invalid/valid payloads.",
        ),
        business_logic_checks=(
            "Verify Tsetlin/gatekeeper routing accuracy and preference supersession don't regress or drop facts.",
            "Verify sanitizer masks PII/secrets accurately without corrupting code identifiers.",
            "Verify DeepWiki UI hides broken controls, keeps accessible labels, and honors Origin checks.",
        ),
    ),
    "getmynews": ProjectSpec(
        name="getmynews",
        path=Path("/home/strider/projects/getmynews"),
        special_focus=True,
        surfaces=("web-ui", "ux", "responsive", "api-dx", "a11y"),
        description="Next.js 15 news briefing & editorial workbench web app with Playwright E2E.",
        core_promises=(
            "Skip the 2,000-word article: deliver crisp AI Smart Brevity gists (never dead-end cut-off headlines or 'no summary').",
            "Deduplicated, on-topic stories grouped cleanly by story (not duplicate outlets or repeated topic headers).",
            "Fast first-time reader experience (immediate skeletons/curated content, no >3s stuck spinner) & matching delivery schedules.",
        ),
        critical_journeys=(
            "Cold stranger lands on `/`, clicks Start Reading -> reaches readable briefing or topic onboarding without stalling.",
            "Cold stranger visits `/channels` -> delivery toggles and Telegram/Discord inputs MUST be blank/off (never dev defaults!).",
            "User opens `/today` and `/workbench` -> summaries are meaningful, stories deduplicated across outlets, and group headers distinct.",
        ),
        business_logic_checks=(
            "Audit default form values & API responses on `/channels` for leaked dev webhook URLs, Telegram Chat IDs, or pre-enabled switches.",
            "Audit summarization fallback when RSS lacks description: summarize fetched article body or exclude empty briefs.",
            "Audit cross-outlet title-similarity deduplication, story-named group titles, and landing copy vs actual cadence options.",
        ),
    ),
    "quadrel": ProjectSpec(
        name="quadrel",
        path=Path("/home/strider/projects/quadrel"),
        special_focus=False,
        surfaces=("cli-dx", "web-ui", "ux", "discord-ux", "pipeline-dx"),
        description="Procedural video/topic generation CLI, Discord bot, and static landing server.",
        core_promises=(
            "Fresh, non-repeating daily topics curated cleanly and delivered to Discord.",
            "Deterministic 4K procedural pixel-art video rendering matching episode.json specs and safe layout zones.",
            "Clean landing page and topic suggestion webhook that validates input safely.",
        ),
        critical_journeys=(
            "Generate/list daily topics -> verify deduplication against topic_history and valid Discord formatting.",
            "Open landing page as cold stranger -> submit valid/invalid/XSS topic suggestions via POST /api/topic-suggestions.",
            "Run `quadrel.py channel list`, `art catalog`, and episode validation cleanly.",
        ),
        business_logic_checks=(
            "Verify topic curation avoids duplicate angles/history and gracefully falls back when external APIs fail.",
            "Verify 4K pixel-art scaling/safe-zone math and unit tests stay aligned with renderer output.",
            "Verify landing server enforces payload size limits, cleans whitespace, and returns structured 4xx errors.",
        ),
    ),
    "code-audit": ProjectSpec(
        name="code-audit",
        path=Path("/home/strider/projects/code-audit"),
        special_focus=False,
        surfaces=("cli-dx", "tui-ux", "installer-dx"),
        description="Command-first codebase structure, security, and test-coverage scanner/renderer.",
        core_promises=(
            "Deterministic `facts.json` inventory, structure grading, module-to-test mapping, and low-noise security triage.",
            "Clean 80-col/130-col terminal dashboard (`render.py`) and zero-traceback error handling.",
        ),
        critical_journeys=(
            "Run `scan.py <repo>` -> inspect `facts.json` & `render.py --page overview/security` on real repos.",
            "Run on missing paths or mixed-language repos with `.gitignore` / vendor exclusions.",
        ),
        business_logic_checks=(
            "Verify `shape.grade_hint`, security pattern precision (reducing noisy test-fixture false positives), and test matching.",
            "Verify `audit_gate.py` baseline regression logic behaves accurately.",
        ),
    ),
    "code-performance": ProjectSpec(
        name="code-performance",
        path=Path("/home/strider/projects/code-performance"),
        special_focus=False,
        surfaces=("cli-dx", "tui-ux", "workflow-dx"),
        description="Command-first performance hot-path scanner, renderer, and benchmark guide.",
        core_promises=(
            "Surfaces real algorithmic/I/O/DB bottlenecks cleanly with clear behavior-preserving guidance even if `ast-grep` is absent.",
            "Clean exit codes and helpful error DX on invalid targets or missing tools.",
        ),
        critical_journeys=(
            "Run `scan.py <repo>` -> inspect `leads.txt` & `render.py` across overview/hotpaths/proposals.",
            "Run `scan.py` with nonexistent path or missing `ast-grep`/`hyperfine` -> verify accurate nonzero exit & fallback.",
        ),
        business_logic_checks=(
            "Verify `scan.py` returns non-zero exit code on missing/invalid scopes instead of silently returning 0.",
            "Verify lead ranking prioritizes hot loops, N+1 queries, and sync I/O over benign one-off code.",
        ),
    ),
    "code-legal": ProjectSpec(
        name="code-legal",
        path=Path("/home/strider/projects/code-legal"),
        special_focus=False,
        surfaces=("cli-dx", "scanner-accuracy", "compliance-ux"),
        description="Command-first licensing, privacy/GDPR, scraping/ToS, and IP compliance scanner.",
        core_promises=(
            "Accurately flags missing LICENSE/PRIVACY/TOS, risky copyleft/non-commercial deps, telemetry SDKs, and scraping ToS risks.",
            "Distinguishes docs/scanner pattern definitions from actual app risks.",
        ),
        critical_journeys=(
            "Run `scan.py <repo>` -> read `facts.json` & `leads.txt` and triage real vs false-positive compliance hits.",
            "Run against invalid paths or malformed lockfiles without crashing.",
        ),
        business_logic_checks=(
            "Verify dependency license detection covers npm, Python (`pyproject.toml`/`pip-licenses`), Rust (`Cargo.toml`), and Go.",
            "Verify privacy/GDPR checks catch missing consent/privacy policies on user-facing web apps.",
        ),
    ),
    "script-anything": ProjectSpec(
        name="script-anything",
        path=Path("/home/strider/projects/script-anything"),
        special_focus=True,
        surfaces=("cli-dx", "skill-ux", "cross-platform-dx", "benchmark-e2e"),
        description="Cross-platform stdlib CLI (sa.py), agent skill, and Token/Time/Precision benchmark suite.",
        core_promises=(
            "Saves real LLM tokens, wall-clock time, and turns while achieving higher extraction/editing precision across Windows/Linux/macOS.",
            "Python 3.10+ stdlib only, atomic CRLF-safe edits, DEVNULL stdin, and strict byte/line bounds.",
        ),
        critical_journeys=(
            "Run `sa.py` (`scan`, `search`, `outline`, `slice`, `query`, `replace`, `run`, `batch`, `scaffold`) -> strict JSON & bounded text.",
            "Run `benchmarks/measure.py` and `benchmarks/agent_ab.py` -> track real token, time, and precision deltas.",
        ),
        business_logic_checks=(
            "Verify `outline` supports modern TS/React arrow functions/components alongside Python/Go/Rust.",
            "Verify `sa.py` output stays leaner than raw built-in tools so live A/B token deltas trend strongly negative.",
        ),
    ),
}


GIT_SYNC_EXTRA_PROJECTS: dict[str, ProjectSpec] = {
    "routine-runner": ProjectSpec(
        name="routine-runner",
        path=ROOT_DIR,
        special_focus=False,
        surfaces=("cli-dx", "systemd"),
        description="Scheduled multi-pass builder review, E2E probe, and git-sync orchestrator.",
    ),
}


def get_git_sync_projects() -> dict[str, ProjectSpec]:
    """Return all priority projects plus routine-runner itself for git-sync."""
    return {**PRIORITY_PROJECTS, **GIT_SYNC_EXTRA_PROJECTS}


@dataclass(frozen=True)
class PassSpec:
    """Schedule pass definition and execution constraints."""

    key: str
    number: int
    title: str
    cron_label: str
    delta_skip: bool
    max_skip_days: int
    timeout_s: int
    scanner_key: str | None = None


PASS_SPECS: dict[str, PassSpec] = {
    "audit": PassSpec(
        key="audit",
        number=1,
        title="Security & Maintenance (code-audit)",
        cron_label="02:00",
        delta_skip=True,
        max_skip_days=7,
        timeout_s=900,
        scanner_key="audit",
    ),
    "perf": PassSpec(
        key="perf",
        number=2,
        title="Performance & Resource (code-performance)",
        cron_label="06:00",
        delta_skip=True,
        max_skip_days=7,
        timeout_s=900,
        scanner_key="perf",
    ),
    "legal": PassSpec(
        key="legal",
        number=3,
        title="Legal & Compliance (code-legal)",
        cron_label="10:00",
        delta_skip=True,
        max_skip_days=7,
        timeout_s=900,
        scanner_key="legal",
    ),
    "persona-e2e": PassSpec(
        key="persona-e2e",
        number=4,
        title="Real-World E2E & Daily Persona Attack (UI/UX/DX)",
        cron_label="14:00",
        delta_skip=False,
        max_skip_days=0,
        timeout_s=1500,
        scanner_key=None,
    ),
    "script-anything": PassSpec(
        key="script-anything",
        number=5,
        title="ScriptAnything Measure -> Improve -> Re-measure",
        cron_label="16:00",
        delta_skip=False,
        max_skip_days=0,
        timeout_s=1500,
        scanner_key=None,
    ),
    "git-sync": PassSpec(
        key="git-sync",
        number=6,
        title="Git Sync & Publish (Uncommitted & Unpushed)",
        cron_label="17:30",
        delta_skip=False,
        max_skip_days=0,
        timeout_s=1500,
        scanner_key=None,
    ),
}

PASS_ALIASES: dict[str, str] = {
    "1": "audit",
    "audit": "audit",
    "2": "perf",
    "perf": "perf",
    "3": "legal",
    "legal": "legal",
    "4": "persona-e2e",
    "persona-e2e": "persona-e2e",
    "persona": "persona-e2e",
    "e2e": "persona-e2e",
    "5": "script-anything",
    "script-anything": "script-anything",
    "sa": "script-anything",
    "6": "git-sync",
    "git-sync": "git-sync",
    "sync": "git-sync",
    "git": "git-sync",
    "publish": "git-sync",
}


def resolve_pass_key(raw: str) -> str:
    """Normalize CLI pass argument (name or number) to a canonical pass key."""
    key = PASS_ALIASES.get(raw.strip().lower())
    if not key:
        valid = ", ".join(PASS_SPECS.keys())
        raise ValueError(f"Unknown pass '{raw}'. Expected one of: {valid} (or 1..6).")
    return key


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Parse a .env file without mutating os.environ or leaking secrets."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].strip()
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        if key:
            result[key] = val
    return result


def detect_power_governor() -> tuple[str, int]:
    """Inspect Linux sysfs power supply to enforce battery-safe concurrency limits."""
    power_dir = Path("/sys/class/power_supply")
    if not power_dir.is_dir():
        return ("AC_POWER_BALANCED", 2)

    ac_online: bool | None = None
    battery_status: str | None = None
    try:
        for entry in sorted(power_dir.iterdir()):
            supply_type_path = entry / "type"
            supply_type = supply_type_path.read_text(encoding="utf-8", errors="ignore").strip().lower() if supply_type_path.is_file() else ""
            if supply_type == "mains" or entry.name.upper().startswith(("AC", "ADP")):
                online_path = entry / "online"
                if online_path.is_file():
                    val = online_path.read_text(encoding="utf-8", errors="ignore").strip()
                    if val == "1":
                        ac_online = True
                    elif val == "0" and ac_online is None:
                        ac_online = False
            elif supply_type == "battery" or entry.name.upper().startswith("BAT"):
                status_path = entry / "status"
                if status_path.is_file():
                    battery_status = status_path.read_text(encoding="utf-8", errors="ignore").strip().lower()
    except OSError:
        return ("AC_POWER_BALANCED", 2)

    if ac_online is False or battery_status == "discharging":
        return ("BATTERY_SAVER", 1)
    return ("AC_POWER_BALANCED", 2)


def ensure_runtime_dirs() -> None:
    """Create state, log, and report directories if missing."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
