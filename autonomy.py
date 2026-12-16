"""Autonomous service restarts, token budgets, repo-change triggers, and daemon loop."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from backlog import select_next_batch
from config import (
    AUTONOMY_STATE_PATH,
    BACKLOG_PATH,
    DEFAULT_MAX_DAILY_TOKENS,
    RUNS_DIR,
    ProjectSpec,
    detect_power_governor,
    get_active_projects,
    get_project_services,
)
from git_safety import RepoChanges, snapshot_repo


def _default_run_cmd(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def restart_affected_services(
    repo_changes: dict[str, RepoChanges],
    *,
    dry_run: bool = False,
    run_cmd_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[dict[str, Any]]:
    """Restart user systemd services for repos that received new commits and verify health."""
    if run_cmd_fn is None and shutil.which("systemctl") is None:
        return []
    exec_fn = run_cmd_fn or _default_run_cmd
    results: list[dict[str, Any]] = []
    project_services = get_project_services()

    for repo_name, rc in repo_changes.items():
        if not rc.commits:
            continue
        units = project_services.get(repo_name, ())
        for unit in units:
            try:
                is_active = exec_fn(["systemctl", "--user", "is-active", unit], timeout=10)
            except Exception as exc:
                results.append({"repo": repo_name, "unit": unit, "restarted": False, "ok": False, "error": str(exc)})
                continue

            if is_active.returncode != 0:
                results.append({
                    "repo": repo_name,
                    "unit": unit,
                    "restarted": False,
                    "ok": True,
                    "error": f"skipped (service not active: {is_active.stdout.strip() or 'inactive'})",
                })
                continue

            if dry_run:
                results.append({"repo": repo_name, "unit": unit, "restarted": False, "ok": True, "action": "dry_run", "error": ""})
                continue

            try:
                rest = exec_fn(["systemctl", "--user", "restart", unit], timeout=30)
                if rest.returncode != 0:
                    results.append({
                        "repo": repo_name,
                        "unit": unit,
                        "restarted": False,
                        "ok": False,
                        "error": (rest.stderr or rest.stdout or f"restart exited {rest.returncode}").strip()[:240],
                    })
                    continue

                time.sleep(2.0)
                post = exec_fn(["systemctl", "--user", "is-active", unit], timeout=10)
                if post.returncode != 0 or post.stdout.strip() != "active":
                    results.append({
                        "repo": repo_name,
                        "unit": unit,
                        "restarted": True,
                        "ok": False,
                        "error": f"service not active after restart: {post.stdout.strip()}",
                    })
                    continue

                logs = exec_fn(
                    ["journalctl", "--user", "-u", unit, "-n", "25", "--no-pager", "--since", "-1 min"],
                    timeout=10,
                )
                log_text = logs.stdout or ""
                bad_markers = [m for m in ("Traceback", "FATAL", "panic") if m in log_text]
                if bad_markers:
                    results.append({
                        "repo": repo_name,
                        "unit": unit,
                        "restarted": True,
                        "ok": False,
                        "error": f"error markers in journal after restart: {', '.join(bad_markers)}",
                    })
                    continue

                results.append({"repo": repo_name, "unit": unit, "restarted": True, "ok": True, "error": ""})
            except Exception as exc:
                results.append({"repo": repo_name, "unit": unit, "restarted": False, "ok": False, "error": str(exc)[:240]})

    return results


def compute_daily_token_usage(runs_dir: Path, date_str: str) -> int:
    """Sum total LLM tokens consumed across all recorded passes for date_str."""
    day_dir = runs_dir / date_str
    if not day_dir.is_dir():
        return 0
    total = 0
    for path in sorted(day_dir.glob("pass-*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(rec, dict):
            usage = rec.get("agy_usage") or {}
            total += int(usage.get("total_tokens", 0) or 0)
    return total


def detect_repo_head_changes(
    projects: dict[str, ProjectSpec],
    prev_heads: dict[str, str],
) -> tuple[list[str], dict[str, str]]:
    """Compare current git HEAD SHAs against prev_heads and return (changed_names, new_heads)."""
    new_heads: dict[str, str] = {}
    changed: list[str] = []
    for name, spec in projects.items():
        snap = snapshot_repo(name, spec.path)
        if not snap.is_git or not snap.head_sha:
            continue
        new_heads[name] = snap.head_sha
        if prev_heads and name in prev_heads and prev_heads[name] != snap.head_sha:
            changed.append(name)
    return changed, new_heads


def _load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_daemon_tick(
    *,
    run_pass_fn: Callable[..., int],
    dry_run: bool = False,
    no_discord: bool = False,
    max_daily_tokens: int = DEFAULT_MAX_DAILY_TOKENS,
    cooldown_minutes: int = 30,
    product_interval_hours: float = 6.0,
    state_path: Path = AUTONOMY_STATE_PATH,
    backlog_path: Path = BACKLOG_PATH,
    runs_dir: Path = RUNS_DIR,
) -> dict[str, Any]:
    """Execute one event-driven autonomy tick: check budget, repo HEAD changes, and open backlog."""
    now_utc = dt.datetime.now(dt.timezone.utc)
    today_str = dt.date.today().isoformat()
    power_mode, _ = detect_power_governor()
    daily_tokens = compute_daily_token_usage(runs_dir, today_str)

    state = _load_state(state_path)
    prev_heads = state.get("repo_heads") if isinstance(state.get("repo_heads"), dict) else {}
    projects = get_active_projects(include_routine_runner=True, auto_discover=True)
    changed_repos, new_heads = detect_repo_head_changes(projects, prev_heads)

    action = "idle"
    rc = 0
    if daily_tokens >= max_daily_tokens:
        action = "budget_paused"
    elif changed_repos:
        action = f"audit_changed:{','.join(changed_repos)}"
        audit_targets = [r for r in changed_repos if r != "routine-runner"]
        if audit_targets:
            rc = run_pass_fn("audit", projects=",".join(audit_targets), dry_run=dry_run, no_discord=no_discord)
    else:
        last_prod_ts = float(state.get("last_product_run_ts") or 0.0)
        prod_elapsed_h = (now_utc.timestamp() - last_prod_ts) / 3600.0 if last_prod_ts > 0 else 9999.0
        if prod_elapsed_h >= product_interval_hours:
            action = "product_builder"
            rc = run_pass_fn("product", dry_run=dry_run, no_discord=no_discord)
            state["last_product_run_ts"] = now_utc.timestamp()
        else:
            max_items = 1 if power_mode == "BATTERY_SAVER" else 3
            allowed = set(projects.keys()) | {"general"}
            batch = select_next_batch(backlog_path, max_items=max_items, allowed_projects=allowed)
            if batch:
                last_auto_ts = float(state.get("last_autonomous_run_ts") or 0.0)
                elapsed_min = (now_utc.timestamp() - last_auto_ts) / 60.0 if last_auto_ts > 0 else 9999.0
                if elapsed_min >= cooldown_minutes:
                    action = f"autonomous_batch:{len(batch)}"
                    rc = run_pass_fn("autonomous", dry_run=dry_run, no_discord=no_discord)
                    state["last_autonomous_run_ts"] = now_utc.timestamp()
                else:
                    action = f"cooldown_wait:{elapsed_min:.1f}m"

    state.update({
        "last_tick_at": now_utc.isoformat(timespec="seconds"),
        "last_action": action,
        "last_rc": rc,
        "power_mode": power_mode,
        "daily_tokens": daily_tokens,
        "max_daily_tokens": max_daily_tokens,
        "repo_heads": new_heads,
    })
    if not dry_run or not state_path.exists():
        _save_state(state_path, state)

    return {
        "tick_at": state["last_tick_at"],
        "action": action,
        "rc": rc,
        "power_mode": power_mode,
        "daily_tokens": daily_tokens,
        "changed_repos": changed_repos,
    }


def run_daemon_loop(
    *,
    run_pass_fn: Callable[..., int],
    poll_seconds: int = 300,
    once: bool = False,
    dry_run: bool = False,
    no_discord: bool = False,
    max_daily_tokens: int = DEFAULT_MAX_DAILY_TOKENS,
    cooldown_minutes: int = 30,
) -> int:
    """Run continuous event-driven autonomy loop until SIGTERM/SIGINT or once=True."""
    stop_flag = {"stop": False}

    def _handle_sig(_signum: int, _frame: Any) -> None:
        stop_flag["stop"] = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    while not stop_flag["stop"]:
        summary = run_daemon_tick(
            run_pass_fn=run_pass_fn,
            dry_run=dry_run,
            no_discord=no_discord,
            max_daily_tokens=max_daily_tokens,
            cooldown_minutes=cooldown_minutes,
        )
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        if once or stop_flag["stop"]:
            break
        sleep_s = poll_seconds * 2 if summary.get("power_mode") == "BATTERY_SAVER" else poll_seconds
        deadline = time.monotonic() + max(5, sleep_s)
        while not stop_flag["stop"] and time.monotonic() < deadline:
            time.sleep(min(2.0, max(0.1, deadline - time.monotonic())))
    return 0
