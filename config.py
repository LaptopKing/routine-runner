"""Configuration, project inventory, pass definitions, and hardware power detection."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
STATE_DIR = ROOT_DIR / "state"
RUNS_DIR = STATE_DIR / "runs"
LOGS_DIR = ROOT_DIR / "logs"
REPORTS_DIR = ROOT_DIR / "reports"
SCRIPTS_DIR = ROOT_DIR / "scripts"
LOCK_PATH = STATE_DIR / "routine.lock"
FINGERPRINTS_PATH = STATE_DIR / "repo_fingerprints.json"
PERSONA_HISTORY_PATH = STATE_DIR / "persona_history.json"
BACKLOG_PATH = STATE_DIR / "backlog.json"
ROADMAP_PATH = STATE_DIR / "product_roadmap.json"
AUTONOMY_STATE_PATH = STATE_DIR / "autonomy_state.json"
AUTONOMY_CONFIG_PATH = STATE_DIR / "autonomy_config.json"

ENV_PATH = ROOT_DIR / ".env"
DEFAULT_CONFIG_PATH = ROOT_DIR / "routine.config.json"


def get_config_path(config_path: Path | None = None) -> Path:
    """Resolve the active routine.config.json path."""
    if config_path is not None:
        return config_path
    env_cfg = os.environ.get("ROUTINE_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser()
    return DEFAULT_CONFIG_PATH


def load_runner_config(path: Path | None = None) -> dict[str, Any]:
    """Load routine.config.json safely, returning an empty dict if missing or invalid."""
    cfg_path = get_config_path(path)
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def get_projects_root(config_path: Path | None = None) -> Path:
    """Resolve the workspace root containing target repositories."""
    env_root = os.environ.get("ROUTINE_PROJECTS_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser()
    cfg = load_runner_config(config_path)
    raw_root = str(cfg.get("projects_root") or "").strip()
    if raw_root:
        p = Path(raw_root).expanduser()
        return p if p.is_absolute() else (ROOT_DIR / p).resolve()
    return ROOT_DIR.parent


PROJECTS_ROOT = get_projects_root()

AGY_BIN = os.environ.get("ROUTINE_AGY_BIN", "").strip() or shutil.which("agy") or "agy"
DEFAULT_AGY_MODEL = "gemini-pro-orchestrator-neon"
AGY_MODEL = os.environ.get("ROUTINE_AGY_MODEL", "").strip() or DEFAULT_AGY_MODEL
AGY_EXECUTION_MODE = os.environ.get("ROUTINE_AGY_MODE", "auto").strip() or "auto"
AGY_SKIP_PERMISSIONS = os.environ.get("ROUTINE_AGY_SKIP_PERMISSIONS", "1").strip().lower() not in ("0", "false", "no")
_raw_fallbacks = os.environ.get("ROUTINE_AGY_FALLBACK_MODELS", "").strip()
AGY_FALLBACK_MODELS: tuple[str, ...] = (
    tuple(m.strip() for m in _raw_fallbacks.split(",") if m.strip())
    if _raw_fallbacks
    else ("gemini-4-neon-high", "gemini-4-neon-medium")
)
DEFAULT_MAX_DAILY_TOKENS = int(os.environ.get("ROUTINE_MAX_DAILY_TOKENS", "1500000") or "1500000")


@dataclass(frozen=True)
class ProjectSpec:
    """Metadata, active surfaces, core promises, and critical journeys for a project."""

    name: str
    path: Path
    special_focus: bool
    surfaces: tuple[str, ...]
    description: str
    core_promises: tuple[str, ...] = ()
    critical_journeys: tuple[str, ...] = ()
    business_logic_checks: tuple[str, ...] = ()
    usefulness_goals: tuple[str, ...] = ()
    first_impression_goals: tuple[str, ...] = ()
    test_cmd: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    web_probe: dict[str, Any] | None = None


def _as_str_tuple(val: Any) -> tuple[str, ...]:
    if isinstance(val, (list, tuple)):
        return tuple(str(x).strip() for x in val if str(x).strip())
    return ()


def get_configured_projects(config_path: Path | None = None) -> dict[str, ProjectSpec]:
    """Load explicitly configured projects from routine.config.json."""
    cfg = load_runner_config(config_path)
    root = get_projects_root(config_path)
    raw_projects = cfg.get("projects")
    if not isinstance(raw_projects, dict):
        return {}

    result: dict[str, ProjectSpec] = {}
    for name, raw in raw_projects.items():
        if not isinstance(raw, dict):
            continue
        pname = str(name).strip()
        if not pname:
            continue
        raw_path = str(raw.get("path") or pname).strip()
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = (root / p).resolve()
        surfaces = _as_str_tuple(raw.get("surfaces")) or _infer_surfaces(p)
        web_probe = raw.get("web_probe") if isinstance(raw.get("web_probe"), dict) else None
        result[pname] = ProjectSpec(
            name=pname,
            path=p,
            special_focus=bool(raw.get("special_focus", False)),
            surfaces=surfaces,
            description=str(raw.get("description") or f"Configured project ({pname})."),
            core_promises=_as_str_tuple(raw.get("core_promises")),
            critical_journeys=_as_str_tuple(raw.get("critical_journeys")),
            business_logic_checks=_as_str_tuple(raw.get("business_logic_checks")),
            usefulness_goals=_as_str_tuple(raw.get("usefulness_goals")),
            first_impression_goals=_as_str_tuple(raw.get("first_impression_goals")),
            test_cmd=_as_str_tuple(raw.get("test_cmd")),
            services=_as_str_tuple(raw.get("services")),
            web_probe=web_probe,
        )
    return result


def get_discovery_exclude(config_path: Path | None = None) -> frozenset[str]:
    """Return repository names excluded from auto-discovery and backlog ingestion."""
    cfg = load_runner_config(config_path)
    raw = cfg.get("exclude")
    if isinstance(raw, list):
        return frozenset(str(x).strip() for x in raw if str(x).strip())
    return frozenset()


def get_project_services(config_path: Path | None = None) -> dict[str, tuple[str, ...]]:
    """Return mapping of project name -> user systemd service units to restart on commit."""
    services: dict[str, tuple[str, ...]] = {}
    for name, spec in get_configured_projects(config_path).items():
        if spec.services:
            services[name] = spec.services
    cfg = load_runner_config(config_path)
    raw_srv = cfg.get("services")
    if isinstance(raw_srv, dict):
        for k, v in raw_srv.items():
            units = _as_str_tuple(v)
            if units:
                services[str(k).strip()] = units
    return services


def get_scanners(config_path: Path | None = None) -> dict[str, Path | None]:
    """Resolve optional external static scanner scripts for audit, perf, and legal passes."""
    cfg = load_runner_config(config_path)
    raw_scanners = cfg.get("scanners") if isinstance(cfg.get("scanners"), dict) else {}
    env_vars = {
        "audit": "ROUTINE_SCANNER_AUDIT",
        "perf": "ROUTINE_SCANNER_PERF",
        "legal": "ROUTINE_SCANNER_LEGAL",
    }
    out: dict[str, Path | None] = {}
    for key, env_var in env_vars.items():
        env_val = os.environ.get(env_var, "").strip()
        cfg_val = str(raw_scanners.get(key) or "").strip()
        candidate_str = env_val or cfg_val
        if candidate_str:
            p = Path(candidate_str).expanduser()
            out[key] = p if p.is_file() else None
        else:
            out[key] = None
    return out


GIT_SYNC_EXTRA_PROJECTS: dict[str, ProjectSpec] = {
    "routine-runner": ProjectSpec(
        name="routine-runner",
        path=ROOT_DIR,
        special_focus=False,
        surfaces=("cli-dx", "systemd"),
        description="Scheduled multi-pass builder review, E2E probe, and git-sync orchestrator.",
    ),
}


def load_autonomy_config(path: Path = AUTONOMY_CONFIG_PATH, config_path: Path | None = None) -> dict[str, Any]:
    """Load optional autonomy configuration overrides with safe defaults."""
    defaults: dict[str, Any] = {
        "include": [],
        "exclude": [],
        "active_days": 30,
        "max_daily_tokens": DEFAULT_MAX_DAILY_TOKENS,
        "poll_seconds": 300,
        "cooldown_minutes": 30,
        "max_batch_items": 3,
        "product_interval_hours": 6,
    }
    runner_cfg = load_runner_config(config_path)
    for k in defaults:
        if k in runner_cfg and runner_cfg[k] is not None:
            defaults[k] = runner_cfg[k]
    if isinstance(runner_cfg.get("autonomy"), dict):
        for k, v in runner_cfg["autonomy"].items():
            if k in defaults and v is not None:
                defaults[k] = v

    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in defaults and v is not None:
                        defaults[k] = v
        except (OSError, json.JSONDecodeError):
            pass
    return defaults


def _infer_surfaces(repo_path: Path) -> tuple[str, ...]:
    surfaces: list[str] = []
    if any((repo_path / f).exists() for f in ("next.config.ts", "next.config.mjs", "next.config.js", "package.json")):
        surfaces.append("web-ui")
    if (repo_path / "Cargo.toml").is_file():
        surfaces.append("rust")
    if any((repo_path / f).is_file() for f in ("pyproject.toml", "setup.py", "setup.cfg")):
        surfaces.append("cli-dx")
    return tuple(surfaces) if surfaces else ("cli-dx",)


def _is_repo_recently_active(repo_path: Path, active_days: int) -> bool:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        st = subprocess.run(
            ["git", "-C", str(repo_path), "status", "--porcelain=v1"],
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
        )
        if st.returncode == 0 and st.stdout.strip():
            return True
        log = subprocess.run(
            ["git", "-C", str(repo_path), "log", "-1", "--format=%ct"],
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
        )
        if log.returncode == 0 and log.stdout.strip():
            ts = int(log.stdout.strip())
            return (time.time() - ts) <= active_days * 86400
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return False


def discover_projects(
    *,
    projects_root: Path | None = None,
    include_routine_runner: bool = False,
    active_days: int | None = None,
    config_path: Path = AUTONOMY_CONFIG_PATH,
    runner_config_path: Path | None = None,
) -> dict[str, ProjectSpec]:
    """Return configured projects plus recently active git repos in projects_root."""
    root = projects_root or get_projects_root(runner_config_path)
    cfg = load_autonomy_config(config_path, config_path=runner_config_path)
    days = int(active_days if active_days is not None else cfg.get("active_days", 30))
    include_set = {str(x).strip() for x in (cfg.get("include") or []) if str(x).strip()}
    exclude_set = set(get_discovery_exclude(runner_config_path)) | {
        str(x).strip() for x in (cfg.get("exclude") or []) if str(x).strip()
    }

    result: dict[str, ProjectSpec] = {}
    for name, spec in get_configured_projects(runner_config_path).items():
        if name not in exclude_set and spec.path.is_dir():
            result[name] = spec

    if root.is_dir():
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name = entry.name
            if name in result or name in exclude_set:
                continue
            if name == "routine-runner" and not include_routine_runner:
                continue
            if not (entry / ".git").exists():
                continue
            if name in include_set or _is_repo_recently_active(entry, days):
                result[name] = ProjectSpec(
                    name=name,
                    path=entry,
                    special_focus=False,
                    surfaces=_infer_surfaces(entry),
                    description=f"Auto-discovered active repository ({name}).",
                )

    if include_routine_runner and "routine-runner" not in result:
        rr = GIT_SYNC_EXTRA_PROJECTS["routine-runner"]
        if rr.path.is_dir():
            result["routine-runner"] = rr
    return result


def get_active_projects(*, include_routine_runner: bool = False, auto_discover: bool = True) -> dict[str, ProjectSpec]:
    """Return active project inventory, optionally including auto-discovered repos."""
    if not auto_discover:
        base = {k: v for k, v in get_configured_projects().items() if v.path.is_dir()}
        if include_routine_runner:
            base.update(GIT_SYNC_EXTRA_PROJECTS)
        return base
    return discover_projects(include_routine_runner=include_routine_runner)


def get_git_sync_projects() -> dict[str, ProjectSpec]:
    """Return all active projects plus routine-runner itself for git-sync."""
    return get_active_projects(include_routine_runner=True, auto_discover=True)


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
        title="Security & Maintenance",
        cron_label="02:00",
        delta_skip=True,
        max_skip_days=7,
        timeout_s=900,
        scanner_key="audit",
    ),
    "perf": PassSpec(
        key="perf",
        number=2,
        title="Performance & Resource",
        cron_label="06:00",
        delta_skip=True,
        max_skip_days=7,
        timeout_s=900,
        scanner_key="perf",
    ),
    "legal": PassSpec(
        key="legal",
        number=3,
        title="Legal & Compliance",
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
    "git-sync": PassSpec(
        key="git-sync",
        number=5,
        title="Git Sync & Publish (Uncommitted & Unpushed)",
        cron_label="17:30",
        delta_skip=False,
        max_skip_days=0,
        timeout_s=1500,
        scanner_key=None,
    ),
    "autonomous": PassSpec(
        key="autonomous",
        number=6,
        title="Autonomous Backlog & Self-Heal Execution",
        cron_label="daemon",
        delta_skip=False,
        max_skip_days=0,
        timeout_s=1500,
        scanner_key=None,
    ),
    "product": PassSpec(
        key="product",
        number=7,
        title="Product Usefulness & Feature Builder",
        cron_label="12:00",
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
    "5": "git-sync",
    "git-sync": "git-sync",
    "sync": "git-sync",
    "git": "git-sync",
    "publish": "git-sync",
    "6": "autonomous",
    "autonomous": "autonomous",
    "auto": "autonomous",
    "backlog": "autonomous",
    "self-heal": "autonomous",
    "7": "product",
    "product": "product",
    "build": "product",
    "useful": "product",
    "feature": "product",
}


def resolve_pass_key(raw: str) -> str:
    """Normalize CLI pass argument (name or number) to a canonical pass key."""
    key = PASS_ALIASES.get(raw.strip().lower())
    if not key:
        valid = ", ".join(PASS_SPECS.keys())
        raise ValueError(f"Unknown pass '{raw}'. Expected one of: {valid} (or 1..7).")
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
