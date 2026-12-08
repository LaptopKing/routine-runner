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
    """Metadata and active interaction surfaces for a priority project."""

    name: str
    path: Path
    special_focus: bool
    surfaces: tuple[str, ...]
    description: str


PRIORITY_PROJECTS: dict[str, ProjectSpec] = {
    "cephalo": ProjectSpec(
        name="cephalo",
        path=Path("/home/strider/projects/cephalo"),
        special_focus=True,
        surfaces=("cli-dx", "mcp-dx", "daemon-api", "web-ui", "ux"),
        description="Local-first Second Brain CLI, MCP server, Rust daemon, and DeepWiki dashboard.",
    ),
    "getmynews": ProjectSpec(
        name="getmynews",
        path=Path("/home/strider/projects/getmynews"),
        special_focus=True,
        surfaces=("web-ui", "ux", "responsive", "api-dx", "a11y"),
        description="Next.js 15 news briefing & editorial workbench web app with Playwright E2E.",
    ),
    "quadrel": ProjectSpec(
        name="quadrel",
        path=Path("/home/strider/projects/quadrel"),
        special_focus=False,
        surfaces=("cli-dx", "web-ui", "ux", "discord-ux", "pipeline-dx"),
        description="Procedural video/topic generation CLI, Discord bot, and static landing server.",
    ),
    "code-audit": ProjectSpec(
        name="code-audit",
        path=Path("/home/strider/projects/code-audit"),
        special_focus=False,
        surfaces=("cli-dx", "tui-ux", "installer-dx"),
        description="Command-first codebase structure, security, and test-coverage scanner/renderer.",
    ),
    "code-performance": ProjectSpec(
        name="code-performance",
        path=Path("/home/strider/projects/code-performance"),
        special_focus=False,
        surfaces=("cli-dx", "tui-ux", "workflow-dx"),
        description="Command-first performance hot-path scanner, renderer, and benchmark guide.",
    ),
    "code-legal": ProjectSpec(
        name="code-legal",
        path=Path("/home/strider/projects/code-legal"),
        special_focus=False,
        surfaces=("cli-dx", "scanner-accuracy", "compliance-ux"),
        description="Command-first licensing, privacy/GDPR, scraping/ToS, and IP compliance scanner.",
    ),
    "script-anything": ProjectSpec(
        name="script-anything",
        path=Path("/home/strider/projects/script-anything"),
        special_focus=True,
        surfaces=("cli-dx", "skill-ux", "cross-platform-dx", "benchmark-e2e"),
        description="Cross-platform stdlib CLI (sa.py), agent skill, and Token/Time/Precision benchmark suite.",
    ),
}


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
}


def resolve_pass_key(raw: str) -> str:
    """Normalize CLI pass argument (name or number) to a canonical pass key."""
    key = PASS_ALIASES.get(raw.strip().lower())
    if not key:
        valid = ", ".join(PASS_SPECS.keys())
        raise ValueError(f"Unknown pass '{raw}'. Expected one of: {valid} (or 1..5).")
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
    """Create state and log directories if missing."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
