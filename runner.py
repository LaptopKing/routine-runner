#!/usr/bin/env python3
"""Main CLI and orchestrator for scheduled maintenance, E2E probes, and Persona attacks."""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from autonomy import restart_affected_services, run_daemon_loop
from backlog import (
    apply_batch_results,
    ingest_run_record,
    load_backlog,
    prune_backlog,
    seed_from_recent_runs,
    select_next_batch,
    summarize_backlog,
)
from config import (
    AGY_BIN,
    AGY_EXECUTION_MODE,
    AGY_FALLBACK_MODELS,
    AGY_MODEL,
    AGY_SKIP_PERMISSIONS,
    BACKLOG_PATH,
    DEFAULT_MAX_DAILY_TOKENS,
    FINGERPRINTS_PATH,
    LOCK_PATH,
    LOGS_DIR,
    PASS_SPECS,
    PERSONA_HISTORY_PATH,
    REPORTS_DIR,
    ROADMAP_PATH,
    ROOT_DIR,
    RUNS_DIR,
    ProjectSpec,
    detect_power_governor,
    ensure_runtime_dirs,
    get_active_projects,
    get_config_path,
    get_configured_projects,
    get_git_sync_projects,
    get_projects_root,
    resolve_pass_key,
)
from usefulness import (
    audit_project_usefulness,
    load_roadmap,
    record_product_outcome,
    select_focus_projects,
)
from discord_notify import (
    COLOR_AMBER,
    _human_model_name,
    build_daily_rollup_embed,
    build_pass_embed,
    send_discord_embed,
)
from reports import (
    render_daily_digest_md,
    render_pass_report_md,
    write_report,
)
from e2e_probes import (
    run_all_e2e_probes,
    run_quick_repo_tests,
    run_static_scanner,
)
from git_safety import (
    GitSyncStatus,
    RepoChanges,
    RepoSnapshot,
    collect_run_changes,
    inspect_all_git_sync,
    safe_auto_push,
    should_skip_repo_delta,
    snapshot_all,
)
from personas import (
    format_persona_brief,
    get_recent_persona_history,
    load_persona_history,
    record_persona_findings,
    select_daily_persona,
)

JSON_FENCE_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def acquire_lock(lock_path: Path, wait_seconds: int = 600) -> Any | None:
    """Acquire an exclusive advisory lock file, polling up to wait_seconds."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    deadline = time.monotonic() + max(0, wait_seconds)
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fh.seek(0)
            fh.truncate()
            fh.write(f"pid={os.getpid()} ts={dt.datetime.now(dt.timezone.utc).isoformat()}\n")
            fh.flush()
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(2.0)


def release_lock(fh: Any | None) -> None:
    if fh is None:
        return
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fh.close()
    except OSError:
        pass


def parse_projects_arg(raw: str | None, *, include_git_sync_extras: bool = False) -> dict[str, ProjectSpec]:
    """Filter active project inventory by comma-separated CLI project names."""
    pool = get_active_projects(include_routine_runner=include_git_sync_extras, auto_discover=True)
    if not raw or not raw.strip():
        return dict(pool)
    selected: dict[str, ProjectSpec] = {}
    for token in raw.split(","):
        name = token.strip()
        if not name:
            continue
        if name not in pool:
            valid = ", ".join(pool.keys())
            raise ValueError(f"Unknown project '{name}'. Valid projects: {valid}")
        selected[name] = pool[name]
    if not selected:
        return dict(pool)
    return selected


def extract_summary_json(response_text: str) -> dict[str, Any]:
    """Extract the final fenced JSON summary block from an agy response, with safe fallback."""
    matches = JSON_FENCE_RE.findall(response_text or "")
    for candidate in reversed(matches):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # Fallback: try parsing the last {...} object if response is raw JSON
    stripped = (response_text or "").strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    first_lines = [line.strip() for line in (response_text or "").splitlines() if line.strip()][:3]
    return {
        "summary": " ".join(first_lines)[:300] if first_lines else "Completed pass.",
        "findings": [],
        "fixes": [],
        "feature_and_logic_proposals": [],
        "persona_notes": [],
        "followups": [],
    }


def _apply_parsed_summary(run_record: dict[str, Any], parsed: dict[str, Any]) -> None:
    """Merge structured Phase 2 JSON fields into run_record without duplicate findings."""
    if parsed.get("summary"):
        run_record["summary"] = str(parsed["summary"])
    for f_item in parsed.get("findings") or []:
        if f_item not in run_record["findings"]:
            run_record["findings"].append(f_item)
    run_record["fixes"] = list(parsed.get("fixes") or [])
    proposals = run_record.setdefault("feature_and_logic_proposals", [])
    for p_item in parsed.get("feature_and_logic_proposals") or []:
        if p_item not in proposals:
            proposals.append(p_item)
    run_record["followups"] = list(parsed.get("followups") or [])


def _write_and_attach_report(
    run_record: dict[str, Any],
    date_str: str,
    *,
    write_md: bool = True,
) -> Path | None:
    """Render and persist reports/<date>/pass-<key>.md, recording report_path on run_record."""
    if not write_md:
        return None
    report_path = REPORTS_DIR / date_str / f"pass-{run_record['pass_key']}.md"
    write_report(report_path, render_pass_report_md(run_record))
    run_record["report_path"] = str(report_path)
    return report_path


def _format_project_promises(active_names: list[str], projects: dict[str, ProjectSpec] | None = None) -> list[str]:
    """Render core product promises, critical journeys, and business-logic checks per repo."""
    pool = projects or get_active_projects(include_routine_runner=True, auto_discover=True)
    configured = get_configured_projects()
    out: list[str] = [
        "### Product Promises, Critical Journeys & Business Logic to Audit",
    ]
    for name in active_names:
        spec = pool.get(name) or configured.get(name)
        if spec is None:
            continue
        promises = " | ".join(spec.core_promises) or "Clean behavior"
        journeys = " | ".join(spec.critical_journeys) or "Primary entrypoint"
        logic = " | ".join(spec.business_logic_checks) or "Edge-case inputs"
        out.append(f"- **`{name}`**:")
        out.append(f"  - Core promises: {promises}")
        out.append(f"  - Critical journeys: {journeys}")
        out.append(f"  - Business-logic checks: {logic}")
    return out


def _format_dirty_guardrail(before: dict[str, RepoSnapshot], active_names: list[str]) -> str:
    lines = [
        "### STRICT GIT DIRTY-WORKTREE SAFETY RULE",
        "- NEVER run `git add -A`, `git add .`, or `git checkout .`.",
        "- Before committing in any repo, run its tests/E2E checks. Only stage the EXACT files YOU edited (`git add path/to/file`).",
        "- After tests pass and you commit, push cleanly with `git push` when `behind == 0` and not on a detached HEAD; NEVER force-push.",
        "- Leave all pre-existing user dirty/untracked files untouched and unstaged:",
    ]
    for name in active_names:
        snap = before[name]
        wip = list(snap.dirty_files) + list(snap.untracked_files)
        if wip:
            sample = ", ".join(wip[:12]) + (f" (+{len(wip) - 12} more)" if len(wip) > 12 else "")
            lines.append(f"  - `{name}` pre-existing WIP (DO NOT TOUCH/STAGE): {sample}")
        else:
            lines.append(f"  - `{name}`: clean worktree")
    return "\n".join(lines)


def build_agy_prompt(
    *,
    pass_key: str,
    date_str: str,
    active_names: list[str],
    skipped_repos: dict[str, str],
    before_snapshots: dict[str, RepoSnapshot],
    scans: dict[str, Any],
    quick_tests: dict[str, Any],
    probes: dict[str, Any],
    persona: dict[str, Any] | None,
    recent_personas: list[dict[str, Any]],
) -> str:
    """Build a compact, structured Phase 2 prompt for a fresh agy -p session."""
    spec = PASS_SPECS[pass_key]
    power_mode, max_subagents = detect_power_governor()
    configured = get_configured_projects()
    focus_names = [n for n in active_names if configured.get(n) and configured[n].special_focus]
    focus_note = f" (special focus: {', '.join(focus_names)})" if focus_names else ""

    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Active target repositories{focus_note}: {', '.join(active_names)}.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
    ]
    if skipped_repos:
        lines.append(
            "Skipped unchanged clean repos (<7d baseline): "
            + ", ".join(f"`{k}` ({v})" for k, v in skipped_repos.items())
        )
    lines.append("")
    lines.extend(_format_project_promises(active_names))
    lines.append("")

    if pass_key in ("audit", "perf", "legal"):
        pass_lens = {
            "audit": (
                "- Apply a **Principal-Engineer Builder Review** security lens beyond static scanners: check first-visit/unauthenticated state and settings defaults for leaked webhooks, IDs, or hardcoded secrets, broken core user flows/tests, and product-promise failures."
            ),
            "perf": (
                "- Apply a **Principal-Engineer Builder Review** latency lens: measure real cold TTFC latency, stuck spinners (>5s without skeleton/curated content), synchronous request waterfalls, and algorithmic hotspots BEFORE and AFTER editing."
            ),
            "legal": (
                "- Apply a **Principal-Engineer Builder Review** compliance & truth-in-copy lens: verify privacy-by-default (no pre-enabled third-party webhooks/chat IDs on cold visit), accurate cadence/feature wording vs actual options, licenses, and secret/PII hygiene."
            ),
        }[pass_key]
        lines.extend(
            [
                "### Phase 2 Mission (Builder Review Depth)",
                "- Triage ONLY the active repositories above using Phase 1 deterministic scan, test data, and the Core Promises above.",
                pass_lens,
                "- Avoid reading entire files; read only specific lines around flagged leads, business logic, or failing tests.",
                "- Fix the highest-impact verified bugs or promise gaps cleanly (skip cosmetic/noisy edits). Put non-trivial product/logic ideas into `feature_and_logic_proposals`.",
                "- Re-run the affected repo's tests after editing; revert YOUR own broken edits immediately if checks fail.",
                "",
                "### Phase 1 Deterministic Results",
            ]
        )
        for name in active_names:
            sc = scans.get(name, {})
            qt = quick_tests.get(name, {})
            lines.append(f"#### `{name}`")
            lines.append(f"- Quick unit tests: ok=`{qt.get('ok')}` ({qt.get('detail', '')})")
            compact_scan = {k: v for k, v in sc.items() if k != "leads_preview"}
            lines.append(f"- Scan summary: `{json.dumps(compact_scan, ensure_ascii=False)}`")
            if sc.get("leads_preview"):
                lines.append("```text\n" + sc["leads_preview"] + "\n```")
    else:
        lines.extend(
            [
                "### Phase 2 Mission — Cold-Stranger Builder Review & Adversarial Persona Attack",
                "- Embody the assigned **Attack Persona** AND perform a **Principal-Engineer Builder Review** across UI, UX, DX, cold-stranger onboarding, core promises, and business logic.",
                "- Phase 1 ran BOTH unmocked **Cold-Stranger** incognito checks (default secret/webhook leaks, cold TTFC latency, stuck spinners, real feed/summary quality) AND multi-viewport E2E probes + CLI/unit tests.",
                "- Visually inspect key Playwright screenshots (desktop & mobile) with `read_file` when checking layout, empty states, or contrast.",
                "- Test real core journeys from scratch (API edge cases, real data deduplication/summarization, landing claims vs UI options) and record concrete product/logic ideas in `feature_and_logic_proposals`.",
                "- Fix the **1 to 3 highest-impact real bugs, default leaks, promise gaps, UI/UX flaws, or DX rough edges** you confirm. Re-run affected unit tests AND real E2E probes after editing before committing!",
                "",
            ]
        )
        if persona:
            active_specs = {n: configured[n] for n in active_names if n in configured}
            lines.append(format_persona_brief(persona, recent_personas, active_projects=active_specs or None))
            lines.append("")
        lines.append("### Phase 1 Real-World E2E Probe Results")
        for name in active_names:
            pr = probes.get(name, {})
            lines.append(f"#### `{name}` (ok=`{pr.get('ok')}` {pr.get('passed')}/{pr.get('total')})")
            cs = pr.get("cold_stranger")
            if isinstance(cs, dict) and cs:
                lines.append(
                    "- Cold-Stranger Unmocked Audit: "
                    f"ttfcMs=`{cs.get('ttfcMs')}`, stuckSpinner=`{cs.get('stuckSpinner')}`, "
                    f"defaultLeaks=`{len(cs.get('defaultLeaks') or [])}`, "
                    f"contentQualityIssues=`{len(cs.get('contentQualityIssues') or [])}`"
                )
            for chk in pr.get("checks", []):
                mark = "PASS" if chk.get("passed") else "FAIL"
                detail = f" — {chk['detail']}" if chk.get("detail") else ""
                lines.append(f"- [{mark}] `{chk.get('name')}`{detail}")
            if pr.get("notes"):
                lines.append("- Observed UI/UX/DX/Builder Notes: " + " | ".join(pr["notes"]))
            if pr.get("screenshots"):
                lines.append("- Screenshots: " + ", ".join(pr["screenshots"]))

    lines.append("")
    lines.append(_format_dirty_guardrail(before_snapshots, active_names))
    lines.extend(
        [
            "",
            "### Required Final Output Format",
            "Finish with a concise explanation AND end your response with a fenced ```json block matching this schema:",
            "```json",
            "{",
            '  "summary": "1-2 sentence overview of what was tested, found, and fixed",',
            '  "findings": [',
            '    {',
            '      "project": "repo-name",',
            '      "area": "security|ux|perf|business_logic|legal|dx|ui",',
            '      "severity": "critical|high|medium|low",',
            '      "journey": "route, CLI subcommand, or workflow tested",',
            '      "evidence": "concrete observation, measurement, or symbol/line reference",',
            '      "impact": "why a real first-time user or operator cares",',
            '      "fix": "action taken or proposed",',
            '      "status": "fixed|open"',
            '    }',
            '  ],',
            '  "fixes": ["concrete verified fix implemented (max 5)"],',
            '  "feature_and_logic_proposals": ["concrete feature or business-logic improvement proposal (max 4)"],',
            '  "persona_notes": ["1-line summary of angles attacked today (Pass 4 only)"],',
            '  "followups": ["remaining deferred item if any (max 4)"]',
            "}",
            "```",
        ]
    )
    return "\n".join(lines)


def invoke_agy(
    *,
    prompt: str,
    active_paths: list[Path],
    timeout_s: int,
    log_path: Path,
) -> dict[str, Any]:
    """Execute a fresh isolated `agy -p` session with unattended mode, retries, and fallback models."""
    model_chain: list[str] = [AGY_MODEL]
    for fb in AGY_FALLBACK_MODELS:
        if fb and fb not in model_chain:
            model_chain.append(fb)

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    last_result: dict[str, Any] = {
        "ok": False,
        "error": "agy not invoked",
        "duration_s": 0.0,
        "usage": {},
        "parsed_summary": {},
        "model_used": AGY_MODEL,
        "attempts": 0,
    }

    for attempt_idx, model_name in enumerate(model_chain, start=1):
        if attempt_idx > 1:
            time.sleep(min(15, 3 * (attempt_idx - 1)))

        cmd: list[str] = [
            AGY_BIN,
            "--model",
            model_name,
            "-p",
            prompt,
            "--mode",
            AGY_EXECUTION_MODE,
        ]
        if AGY_SKIP_PERMISSIONS:
            cmd.append("--dangerously-skip-permissions")
        cmd.extend([
            "--output-format",
            "json",
            "--print-timeout",
            f"{timeout_s}s",
        ])
        for p in active_paths:
            cmd.extend(["--add-dir", str(p)])

        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(get_projects_root()),
                capture_output=True,
                text=True,
                timeout=timeout_s + 120,
                env=env,
            )
        except subprocess.TimeoutExpired:
            last_result = {
                "ok": False,
                "error": f"agy subprocess exceeded hard wall timeout ({timeout_s + 120}s) on {model_name}",
                "duration_s": round(time.monotonic() - start, 2),
                "usage": {},
                "parsed_summary": {},
                "model_used": model_name,
                "attempts": attempt_idx,
            }
            continue
        except OSError as exc:
            last_result = {
                "ok": False,
                "error": f"Failed to invoke agy: {exc}",
                "duration_s": round(time.monotonic() - start, 2),
                "usage": {},
                "parsed_summary": {},
                "model_used": model_name,
                "attempts": attempt_idx,
            }
            continue

        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            f"ATTEMPT={attempt_idx} MODEL={model_name} EXIT={proc.returncode}\n"
            f"--- STDOUT ---\n{proc.stdout}\n--- STDERR ---\n{proc.stderr}\n",
            encoding="utf-8",
        )

        elapsed = round(time.monotonic() - start, 2)
        if proc.returncode != 0 and not proc.stdout.strip():
            last_result = {
                "ok": False,
                "error": (proc.stderr or f"agy exited with {proc.returncode}")[-400:],
                "duration_s": elapsed,
                "usage": {},
                "parsed_summary": {},
                "model_used": model_name,
                "attempts": attempt_idx,
            }
            continue

        envelope: dict[str, Any] = {}
        for line in reversed(proc.stdout.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    envelope = json.loads(s)
                    break
                except json.JSONDecodeError:
                    continue

        if not envelope:
            ok_raw = proc.returncode == 0
            last_result = {
                "ok": ok_raw,
                "error": "" if ok_raw else "Unparseable agy JSON output",
                "duration_s": elapsed,
                "usage": {},
                "parsed_summary": extract_summary_json(proc.stdout),
                "model_used": model_name,
                "attempts": attempt_idx,
            }
            if ok_raw:
                return last_result
            continue

        resp_text = str(envelope.get("response") or "")
        status_str = str(envelope.get("status") or "")
        envelope_err = str(envelope.get("error") or "").strip()
        ok = proc.returncode == 0 and status_str in ("", "SUCCESS")
        err_detail = f": {envelope_err[:240]}" if envelope_err else ""
        last_result = {
            "ok": ok,
            "error": "" if ok else f"agy status={status_str or proc.returncode}{err_detail}",
            "conversation_id": envelope.get("conversation_id", ""),
            "duration_s": float(envelope.get("duration_seconds") or elapsed),
            "num_turns": envelope.get("num_turns", 0),
            "usage": envelope.get("usage") or {},
            "parsed_summary": extract_summary_json(resp_text),
            "model_used": model_name,
            "attempts": attempt_idx,
        }
        if ok:
            return last_result

    return last_result


def _run_post_run_hook(content: str, category: str) -> None:
    """Run optional user-configured post-run hook command (ROUTINE_POST_RUN_HOOK)."""
    hook_cmd = os.environ.get("ROUTINE_POST_RUN_HOOK", "").strip()
    if not hook_cmd:
        return
    try:
        subprocess.run(
            [hook_cmd, content[:1200], category],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except Exception:
        pass


def _serialize_repo_changes(changes: dict[str, RepoChanges]) -> dict[str, Any]:
    return {name: asdict(ch) for name, ch in changes.items()}


def _build_git_sync_prompt(
    *,
    date_str: str,
    active_names: list[str],
    clean_repos: dict[str, str],
    sync_before: dict[str, GitSyncStatus],
    selected_projects: dict[str, ProjectSpec],
) -> str:
    """Build a structured Phase 2 prompt for Pass 5 (git-sync) triage, commit, and push."""
    spec = PASS_SPECS["git-sync"]
    power_mode, max_subagents = detect_power_governor()
    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Active repositories with uncommitted or unpublished changes: {', '.join(active_names)}.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
    ]
    if clean_repos:
        lines.append("Already clean & synced repos (skipped): " + ", ".join(f"`{k}`" for k in clean_repos))

    lines.extend([
        "",
        "### Git Sync Triage & Safety Rules",
        "- Review `git status` and `git diff` (and inspect untracked files) in each active repository before staging anything.",
        "- **NEVER** commit secrets/credentials (`.env`, `*.pem`, `*.key`, tokens), build/runtime/cache artifacts (`node_modules/`, `.venv/`, `__pycache__/`, `target/`, `state/`, `logs/`, untracked `reports/`), or broken/half-finished WIP. Leave those unstaged and log them in `findings` (`status: \"open\"`) and `followups`.",
        "- Stage ONLY verified clean files explicitly by path (`git add path/to/file`; **NEVER** `git add -A` or `git add .`).",
        "- Run each repository's unit tests before committing (use its configured `test_cmd`, or its standard `pytest`/`unittest`/`cargo test`/`npm test` suite).",
        "- If tests fail, do NOT commit broken work; report it as an open finding.",
        "- Commit clean, complete changes with concise conventional commit messages.",
        "- **NEVER** force-push (`--force` or `--force-with-lease` are strictly forbidden) and **NEVER** commit or push on a detached HEAD.",
        "- Push cleanly when `behind == 0` and `ahead > 0` (`git push`, or `git push -u origin <branch>` if no upstream).",
        "- If `behind > 0` (diverged), do NOT force-push; only attempt `git pull --rebase` when the worktree is clean and abort immediately (`git rebase --abort`) on any conflict, logging the divergence as an open finding and followup.",
        "- Do NOT make unrelated code edits.",
        "",
        "### Phase 1 Git Sync Inventory",
    ])

    for name in active_names:
        st = sync_before[name]
        lines.append(f"#### `{name}` (`{selected_projects[name].path}`)")
        lines.append(
            f"- Branch: `{st.branch or 'DETACHED'}` (detached=`{st.detached}`) | "
            f"Upstream: `{st.upstream or 'NONE'}` | Ahead=`{st.ahead}` Behind=`{st.behind}` Diverged=`{st.diverged}`"
        )
        if st.fetch_error:
            lines.append(f"- Fetch note: `{st.fetch_error}`")
        if st.unpushed_commits:
            sample = "; ".join(f"`{c['sha']}` {c['subject']}" for c in st.unpushed_commits[:8])
            lines.append(f"- Unpushed commits: {sample}")
        if st.dirty_files:
            lines.append(f"- Dirty tracked files ({len(st.dirty_files)}): {', '.join(st.dirty_files[:20])}")
        if st.untracked_files:
            lines.append(f"- Untracked files ({len(st.untracked_files)}): {', '.join(st.untracked_files[:20])}")
        if st.diff_stat:
            lines.append("```text\n" + st.diff_stat + "\n```")

    lines.extend([
        "",
        "### Required Final Output Format",
        "Finish with a concise explanation AND end your response with a fenced ```json block matching this schema:",
        "```json",
        "{",
        '  "summary": "1-2 sentence overview of what was committed, pushed, or left open",',
        '  "findings": [',
        "    {",
        '      "project": "repo-name",',
        '      "area": "git_sync",',
        '      "severity": "high|medium|low",',
        '      "journey": "branch / working tree",',
        '      "evidence": "concrete observation (e.g. diverged branch, skipped secret/WIP, test failure)",',
        '      "impact": "why it matters",',
        '      "fix": "action taken or proposed",',
        '      "status": "fixed|open"',
        "    }",
        "  ],",
        '  "fixes": ["concrete commit or push completed (max 8)"],',
        '  "feature_and_logic_proposals": [],',
        '  "followups": ["remaining unpushed/diverged/WIP item if any (max 6)"]',
        "}",
        "```",
    ])
    return "\n".join(lines)


def _post_run_auto_push_and_restarts(
    *,
    selected_projects: dict[str, ProjectSpec],
    repo_changes: dict[str, RepoChanges],
    run_record: dict[str, Any],
    dry_run: bool,
) -> None:
    """Auto-push verified clean commits and restart affected systemd user services."""
    auto_push: dict[str, Any] = {}
    for name, rc in repo_changes.items():
        if not rc.commits or rc.dirty_overlap_warning:
            continue
        spec = selected_projects.get(name)
        if spec is None:
            continue
        qt = run_quick_repo_tests(name, spec.path)
        if not qt.get("ok"):
            auto_push[name] = {"pushed": False, "reason": f"post-run tests failed: {qt.get('detail', '')}"}
            continue
        auto_push[name] = safe_auto_push(spec.path, dry_run=dry_run)
    run_record["auto_push"] = auto_push

    restarts = restart_affected_services(repo_changes, dry_run=dry_run)
    run_record["service_restarts"] = restarts
    for r in restarts:
        if not r.get("ok"):
            run_record["findings"].append({
                "project": r.get("repo", "general"),
                "area": "ops",
                "severity": "high",
                "journey": f"systemd restart {r.get('unit')}",
                "evidence": str(r.get("error") or "service restart failed"),
                "impact": "Running daemon may be stale or unhealthy after commit.",
                "fix": "Inspect journalctl --user and fix service startup.",
                "status": "open",
            })


def _build_autonomous_prompt(
    *,
    date_str: str,
    batch: list[dict[str, Any]],
    selected_projects: dict[str, ProjectSpec],
    before_snapshots: dict[str, RepoSnapshot],
    quick_tests: dict[str, Any],
) -> str:
    """Build a focused prompt for Pass 6 (autonomous backlog & self-heal execution)."""
    spec = PASS_SPECS["autonomous"]
    power_mode, max_subagents = detect_power_governor()
    active_names = sorted({str(it.get("project") or "general") for it in batch if str(it.get("project") or "") in selected_projects})

    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
        "",
        "### Autonomous Execution Mission",
        "- Implement, test, commit, and push verified fixes for the selected backlog items below.",
        "- Read only the relevant files/lines; make minimal, surgical, high-confidence changes.",
        "- Run the affected repository's unit tests AFTER editing. Revert your own broken edits if tests fail.",
        "- Commit ONLY the exact files you edited (`git add path/to/file`) and push cleanly (`git push`) when `behind == 0`.",
        "- If an item is blocked by missing credentials, external state, or ambiguity, mark it `blocked` in `backlog_results` with a clear `note`.",
        "",
        "### Selected Backlog Items",
    ]
    for it in batch:
        lines.append(
            f"- **ID `{it['id']}`** | project=`{it['project']}` | kind=`{it['kind']}` | severity=`{it['severity']}` | attempts=`{it.get('attempts', 0)}/{it.get('max_attempts', 3)}`"
        )
        lines.append(f"  - Title: {it['title']}")
        if it.get("evidence"):
            lines.append(f"  - Evidence: {it['evidence']}")
        if it.get("proposed_fix"):
            lines.append(f"  - Proposed fix: {it['proposed_fix']}")

    if active_names:
        lines.append("")
        lines.append("### Phase 1 Quick Test Baseline")
        for name in active_names:
            qt = quick_tests.get(name, {})
            lines.append(f"- `{name}` (`{selected_projects[name].path}`): ok=`{qt.get('ok')}` ({qt.get('detail', '')})")
        lines.append("")
        lines.append(_format_dirty_guardrail(before_snapshots, active_names))

    lines.extend([
        "",
        "### Required Final Output Format",
        "Finish with a concise explanation AND end your response with a fenced ```json block:",
        "```json",
        "{",
        '  "summary": "1-2 sentence overview of backlog items resolved, committed, or blocked",',
        '  "backlog_results": [',
        '    {"id": "item-id", "status": "done|open|blocked", "note": "what was verified or why blocked"}',
        "  ],",
        '  "findings": [],',
        '  "fixes": ["concrete verified fix implemented (max 5)"],',
        '  "feature_and_logic_proposals": [],',
        '  "followups": []',
        "}",
        "```",
    ])
    return "\n".join(lines)


def _run_autonomous_pass(
    *,
    args: argparse.Namespace,
    spec: Any,
    selected_projects: dict[str, ProjectSpec],
    before_snapshots: dict[str, RepoSnapshot],
    run_record: dict[str, Any],
    date_str: str,
    run_start: float,
) -> int:
    power_mode, _ = detect_power_governor()
    max_items = 1 if power_mode == "BATTERY_SAVER" else 3
    all_projects = get_active_projects(include_routine_runner=True, auto_discover=True)
    allowed = set(selected_projects.keys()) | {"general", "routine-runner"}
    batch = select_next_batch(BACKLOG_PATH, max_items=max_items, allowed_projects=allowed)

    if not batch and not args.force:
        run_record["status"] = "skipped_delta"
        run_record["summary"] = "Autonomous backlog has no open actionable items; Phase 2 LLM call skipped (0 tokens)."
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)
        print(json.dumps({"run": run_record, "backlog": summarize_backlog(BACKLOG_PATH)}, indent=2, ensure_ascii=False))
        return 0

    target_names = sorted({str(it.get("project") or "") for it in batch if str(it.get("project") or "") in all_projects})
    for name in target_names:
        run_record["quick_tests"][name] = run_quick_repo_tests(name, all_projects[name].path)

    selected_ids = [str(it["id"]) for it in batch]
    run_record["backlog_batch"] = selected_ids

    if not args.no_agy and batch:
        prompt = _build_autonomous_prompt(
            date_str=date_str,
            batch=batch,
            selected_projects=all_projects,
            before_snapshots=before_snapshots,
            quick_tests=run_record["quick_tests"],
        )
        agy_log = LOGS_DIR / "runs" / date_str / f"pass-{spec.key}-agy.log"
        agy_res = invoke_agy(
            prompt=prompt,
            active_paths=[all_projects[n].path for n in target_names] or [ROOT_DIR],
            timeout_s=spec.timeout_s,
            log_path=agy_log,
        )
        run_record["agy_usage"] = agy_res.get("usage") or {}
        run_record["conversation_id"] = agy_res.get("conversation_id") or ""
        parsed = agy_res.get("parsed_summary") or {}
        _apply_parsed_summary(run_record, parsed)
        if not agy_res.get("ok"):
            run_record["error"] = agy_res.get("error") or "agy invocation failed"
            run_record["status"] = "failed"
    else:
        parsed = {}
        run_record["summary"] = f"Dry/Phase-1-only autonomous run (--no-agy): {len(batch)} backlog item(s) inspected."

    repo_changes = collect_run_changes(all_projects, before_snapshots)
    run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

    _post_run_auto_push_and_restarts(
        selected_projects=all_projects,
        repo_changes=repo_changes,
        run_record=run_record,
        dry_run=bool(args.dry_run),
    )

    commits_by_project = {name: rc.commits for name, rc in repo_changes.items() if rc.commits}
    if not args.dry_run and not args.no_agy and selected_ids:
        b_res = apply_batch_results(
            BACKLOG_PATH,
            selected_ids,
            list(parsed.get("backlog_results") or []),
            commits_by_project=commits_by_project,
            run_error=str(run_record.get("error") or ""),
        )
        run_record["backlog_outcomes"] = b_res
        ingest_run_record(BACKLOG_PATH, run_record)

    if run_record["status"] == "running":
        run_record["status"] = "completed"

    run_record["duration_s"] = round(time.monotonic() - run_start, 2)
    report_path = _write_and_attach_report(run_record, date_str)
    _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)

    commits_count = sum(len(rc.commits) for rc in repo_changes.values())
    if not args.dry_run and (commits_count > 0 or run_record["fixes"] or run_record["findings"]):
        _run_post_run_hook(
            f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
            f"status={run_record['status']}, commits={commits_count}. " + (run_record.get("summary") or ""),
            "maintenance",
        )

    embed = build_pass_embed(run_record)
    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

    print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
    return 1 if run_record["status"] == "failed" else 0


def _build_product_prompt(
    *,
    date_str: str,
    focus_names: list[str],
    audits: dict[str, dict[str, Any]],
    quick_tests: dict[str, Any],
    before_snapshots: dict[str, RepoSnapshot],
) -> str:
    """Build a Product Builder & Feature Shipper prompt for Pass 7."""
    spec = PASS_SPECS["product"]
    power_mode, max_subagents = detect_power_governor()
    lines: list[str] = [
        f"You are running Daily Pass {spec.number}/{len(PASS_SPECS)}: **{spec.title}** on `{date_str}`.",
        f"Focus repositories: {', '.join(focus_names)}.",
        f"Hardware Power Governor: `{power_mode}` — max `{max_subagents}` subagent(s) at once if needed.",
        "",
        "### Product Builder Mission (Ship Real Capabilities, NOT Janitorial Churn)",
        "- You are a **Product Builder & Feature Shipper**, NOT a QA janitor.",
        "- **FORBIDDEN**: cosmetic aria-label tweaks, chasing 404 favicons, README-only edits, or test-only churn without shipping real user value.",
        "- For EACH focus repository below, pick **1 high-impact, user-visible capability or end-to-end workflow** that makes the project genuinely more useful (build a missing feature, replace a stub/mock/TODO with real working code, or complete a half-wired user journey).",
        "- Implement it cleanly, add real tests proving it works, smoke-test it as a user, commit ONLY the exact files you edited (`git add path/to/file`), and push cleanly (`git push`, never force-push).",
        "",
        "### 10-Second Stranger Desirability Test (Make Viewers Want to Try It)",
        "- Ask: *If a curious visitor lands on this project's web UI, README, or CLI for 10 seconds, do they feel an immediate spark to try and use it — or does it feel like an unfinished internal prototype?*",
        "- For **web UIs**: visually inspect any listed `latest_screenshots` with `read_file`; upgrade above-the-fold clarity, typography/contrast, purposeful micro-interactions, real vivid content (no empty states/spinners), and zero-friction 'Try it now' interactivity.",
        "- For **CLI / developer tools**: ship tangible 'try-it-now' magnetism (zero-config `--demo` / sample mode, scannable colorized/structured terminal output, compelling README 'See it in action' real output block + 1-command quickstart).",
        "",
        "### Focus Repository Usefulness & First-Impression Audits",
    ]
    for name in focus_names:
        au = audits.get(name) or {}
        qt = quick_tests.get(name) or {}
        lines.append(f"#### `{name}` (`{au.get('path', '')}`)")
        if au.get("usefulness_goals"):
            lines.append("- Usefulness goals: " + " | ".join(au["usefulness_goals"]))
        if au.get("first_impression_goals"):
            lines.append("- First-impression & desirability goals: " + " | ".join(au["first_impression_goals"]))
        fi = au.get("first_impression") or {}
        if fi.get("gaps"):
            lines.append("- First-impression gaps: " + " | ".join(fi["gaps"]))
        if fi.get("latest_screenshots"):
            lines.append("- Latest UI screenshots (inspect with `read_file`): " + ", ".join(fi["latest_screenshots"]))
        if au.get("core_promises"):
            lines.append("- Core promises: " + " | ".join(au["core_promises"]))
        if au.get("recent_commits"):
            lines.append("- Recent commits: " + "; ".join(au["recent_commits"][:5]))
        if au.get("entry_points"):
            lines.append("- Entry points: " + ", ".join(au["entry_points"][:10]))
        if au.get("todo_stubs"):
            lines.append("- Detected TODO/stub leads:\n  - " + "\n  - ".join(au["todo_stubs"][:6]))
        rm_state = au.get("roadmap_state") or {}
        if rm_state:
            lines.append(
                f"- Current roadmap: score=`{rm_state.get('score', 50)}/100`, "
                f"biggest_gap=`{rm_state.get('biggest_gap', '')}`, "
                f"shipped={len(rm_state.get('shipped') or [])}"
            )
        lines.append(f"- Baseline quick tests: ok=`{qt.get('ok')}` ({qt.get('detail', '')})")

    lines.append("")
    lines.append(_format_dirty_guardrail(before_snapshots, focus_names))
    lines.extend([
        "",
        "### Required Final Output Format",
        "Finish with a concise explanation AND end your response with a fenced ```json block:",
        "```json",
        "{",
        '  "summary": "1-2 sentence overview of the capabilities shipped and verified",',
        '  "shipped_features": [',
        '    {"project": "repo-name", "title": "Feature shipped", "how_to_use": "CLI/UI/API usage", "verification": "test/smoke command + result"}',
        "  ],",
        '  "next_roadmap_items": [',
        '    {"project": "repo-name", "title": "Next high-value capability", "impact": "why users care", "proposed_fix": "implementation sketch"}',
        "  ],",
        '  "usefulness_scores": {',
        '    "repo-name": {"score": 75, "desirability_score": 75, "biggest_gap": "remaining highest-leverage gap", "first_impression_gap": "what still holds back the 10-second spark"}',
        "  },",
        '  "findings": [],',
        '  "fixes": ["concrete capability shipped (max 5)"],',
        '  "feature_and_logic_proposals": [],',
        '  "followups": []',
        "}",
        "```",
    ])
    return "\n".join(lines)


def _run_product_pass(
    *,
    args: argparse.Namespace,
    spec: Any,
    selected_projects: dict[str, ProjectSpec],
    before_snapshots: dict[str, RepoSnapshot],
    run_record: dict[str, Any],
    date_str: str,
    run_start: float,
) -> int:
    power_mode, _ = detect_power_governor()
    focus_count = 1 if power_mode == "BATTERY_SAVER" else 2
    if args.projects and args.projects.strip():
        focus_names = list(selected_projects.keys())
    else:
        focus_names = select_focus_projects(selected_projects, ROADMAP_PATH, count=focus_count)

    audits: dict[str, dict[str, Any]] = {}
    for name in focus_names:
        pspec = selected_projects[name]
        audits[name] = audit_project_usefulness(pspec, ROADMAP_PATH, logs_dir=LOGS_DIR)
        run_record["quick_tests"][name] = run_quick_repo_tests(name, pspec.path)

    run_record["focus_projects"] = focus_names
    run_record["usefulness_audits"] = audits

    parsed: dict[str, Any] = {}
    if not args.no_agy and focus_names:
        prompt = _build_product_prompt(
            date_str=date_str,
            focus_names=focus_names,
            audits=audits,
            quick_tests=run_record["quick_tests"],
            before_snapshots=before_snapshots,
        )
        agy_log = LOGS_DIR / "runs" / date_str / f"pass-{spec.key}-agy.log"
        agy_res = invoke_agy(
            prompt=prompt,
            active_paths=[selected_projects[n].path for n in focus_names],
            timeout_s=spec.timeout_s,
            log_path=agy_log,
        )
        run_record["agy_usage"] = agy_res.get("usage") or {}
        run_record["conversation_id"] = agy_res.get("conversation_id") or ""
        parsed = agy_res.get("parsed_summary") or {}
        _apply_parsed_summary(run_record, parsed)
        run_record["shipped_features"] = list(parsed.get("shipped_features") or [])
        run_record["next_roadmap_items"] = list(parsed.get("next_roadmap_items") or [])
        run_record["usefulness_scores"] = dict(parsed.get("usefulness_scores") or {})
        if not agy_res.get("ok"):
            run_record["error"] = agy_res.get("error") or "agy invocation failed"
            run_record["status"] = "failed"
    else:
        run_record["summary"] = (
            f"Dry/Phase-1-only product usefulness audit (--no-agy) for: {', '.join(focus_names)}."
        )

    repo_changes = collect_run_changes(selected_projects, before_snapshots)
    run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

    _post_run_auto_push_and_restarts(
        selected_projects=selected_projects,
        repo_changes=repo_changes,
        run_record=run_record,
        dry_run=bool(args.dry_run),
    )

    commits_by_project = {name: rc.commits for name, rc in repo_changes.items() if rc.commits}
    if not args.dry_run and not args.no_agy:
        run_record["roadmap_outcomes"] = record_product_outcome(
            ROADMAP_PATH,
            date_str=date_str,
            shipped_features=run_record.get("shipped_features") or [],
            next_roadmap_items=run_record.get("next_roadmap_items") or [],
            usefulness_scores=run_record.get("usefulness_scores") or {},
            commits_by_project=commits_by_project,
        )
        ingest_run_record(BACKLOG_PATH, run_record)

    if run_record["status"] == "running":
        run_record["status"] = "completed"

    run_record["duration_s"] = round(time.monotonic() - run_start, 2)
    report_path = _write_and_attach_report(run_record, date_str)
    _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)

    commits_count = sum(len(rc.commits) for rc in repo_changes.values())
    if not args.dry_run and (commits_count > 0 or run_record.get("shipped_features")):
        _run_post_run_hook(
            f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
            f"shipped={len(run_record.get('shipped_features') or [])}, commits={commits_count}. "
            + (run_record.get("summary") or ""),
            "product_shipped",
        )

    embed = build_pass_embed(run_record)
    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

    print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
    return 1 if run_record["status"] == "failed" else 0


def _run_git_sync_pass(
    *,
    args: argparse.Namespace,
    spec: Any,
    selected_projects: dict[str, ProjectSpec],
    before_snapshots: dict[str, RepoSnapshot],
    run_record: dict[str, Any],
    date_str: str,
    run_start: float,
) -> int:
    before_sync = inspect_all_git_sync(selected_projects, fetch=True)
    active_names: list[str] = []
    clean_repos: dict[str, str] = {}
    for name, st in before_sync.items():
        if st.needs_action:
            active_names.append(name)
        else:
            clean_repos[name] = "clean & synced"

    run_record["skipped_repos"] = clean_repos
    run_record["git_sync"] = {
        "before": {k: asdict(v) for k, v in before_sync.items()},
        "after": {},
    }

    if not active_names and not args.force:
        run_record["status"] = "skipped_delta"
        run_record["summary"] = (
            f"All {len(selected_projects)} repositories are clean and synced with origin; "
            "Phase 2 LLM triage skipped (0 tokens)."
        )
        run_record["git_sync"]["after"] = run_record["git_sync"]["before"]
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path = _write_and_attach_report(run_record, date_str)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)
        embed = build_pass_embed(run_record)
        discord_res = {"ok": True, "skipped": True}
        if not args.no_discord:
            discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)
        print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
        return 0

    if not args.no_agy and active_names:
        prompt = _build_git_sync_prompt(
            date_str=date_str,
            active_names=active_names,
            clean_repos=clean_repos,
            sync_before=before_sync,
            selected_projects=selected_projects,
        )
        agy_log = LOGS_DIR / "runs" / date_str / f"pass-{spec.key}-agy.log"
        agy_res = invoke_agy(
            prompt=prompt,
            active_paths=[selected_projects[n].path for n in active_names],
            timeout_s=spec.timeout_s,
            log_path=agy_log,
        )
        run_record["agy_usage"] = agy_res.get("usage") or {}
        run_record["conversation_id"] = agy_res.get("conversation_id") or ""
        parsed = agy_res.get("parsed_summary") or {}
        _apply_parsed_summary(run_record, parsed)
        if not agy_res.get("ok"):
            run_record["error"] = agy_res.get("error") or "agy invocation failed"
            run_record["status"] = "failed"
    else:
        dirty_cnt = sum(1 for n in active_names if before_sync[n].dirty_files or before_sync[n].untracked_files)
        ahead_cnt = sum(1 for n in active_names if before_sync[n].ahead > 0)
        run_record["summary"] = (
            f"Dry/Phase-1-only git-sync inspection (--no-agy): {len(active_names)}/{len(selected_projects)} "
            f"repos need attention (dirty={dirty_cnt}, unpushed={ahead_cnt})."
        )

    after_sync = inspect_all_git_sync(selected_projects, fetch=False)
    run_record["git_sync"]["after"] = {k: asdict(v) for k, v in after_sync.items()}

    repo_changes = collect_run_changes(selected_projects, before_snapshots)
    for rc in repo_changes.values():
        rc.dirty_overlap_warning = []
    run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

    _post_run_auto_push_and_restarts(
        selected_projects=selected_projects,
        repo_changes=repo_changes,
        run_record=run_record,
        dry_run=bool(args.dry_run),
    )

    if run_record["status"] == "running":
        if not args.no_agy and any(after_sync[n].ahead > 0 or after_sync[n].diverged for n in active_names):
            run_record["status"] = "partial"
        else:
            run_record["status"] = "completed"

    run_record["duration_s"] = round(time.monotonic() - run_start, 2)
    report_path = _write_and_attach_report(run_record, date_str)
    _save_json_atomic(RUNS_DIR / date_str / f"pass-{spec.key}.json", run_record)

    commits_count = sum(len(rc.commits) for rc in repo_changes.values())
    pushed_any = any(
        before_sync[n].ahead > after_sync[n].ahead or (len(repo_changes[n].commits) > 0 and after_sync[n].ahead == 0)
        for n in active_names
    )
    if not args.dry_run and (commits_count > 0 or pushed_any or run_record["findings"] or run_record["fixes"]):
        _run_post_run_hook(
            f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
            f"status={run_record['status']}, commits={commits_count}. " + (run_record.get("summary") or ""),
            "git_sync",
        )

    embed = build_pass_embed(run_record)
    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

    if not args.dry_run:
        ingest_run_record(BACKLOG_PATH, run_record)

    print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
    return 1 if run_record["status"] == "failed" else 0


def run_pass(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    pass_key = resolve_pass_key(args.pass_name)
    spec = PASS_SPECS[pass_key]
    selected_projects = parse_projects_arg(args.projects, include_git_sync_extras=(pass_key in ("git-sync", "autonomous")))

    now_local = dt.datetime.now()
    date_str = now_local.date().isoformat()
    run_start = time.monotonic()

    lock_fh = acquire_lock(LOCK_PATH, wait_seconds=600)
    if lock_fh is None:
        msg = f"Aborted Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}): lock busy for >600s."
        if not args.no_discord:
            send_discord_embed(
                {
                    "title": f"🟡 LOCK TIMEOUT • Pass {spec.number}/{len(PASS_SPECS)}: {spec.title}",
                    "description": msg,
                    "color": COLOR_AMBER,
                    "footer": {"text": f"Model: {_human_model_name(AGY_MODEL)} • {dt.date.today().isoformat()}"},
                },
                dry_run=args.dry_run,
            )
        print(msg, file=sys.stderr)
        return 1

    run_record: dict[str, Any] = {
        "date": date_str,
        "started_at": now_local.isoformat(timespec="seconds"),
        "pass_key": pass_key,
        "pass_number": spec.number,
        "pass_title": spec.title,
        "model": AGY_MODEL,
        "status": "running",
        "skipped_repos": {},
        "scans": {},
        "quick_tests": {},
        "probes": {},
        "persona": None,
        "findings": [],
        "fixes": [],
        "feature_and_logic_proposals": [],
        "followups": [],
        "report_path": "",
        "repo_changes": {},
        "agy_usage": {},
        "conversation_id": "",
        "duration_s": 0.0,
        "error": "",
    }

    try:
        before_snapshots = snapshot_all(selected_projects)
        fingerprints_db = _load_json_dict(FINGERPRINTS_PATH)
        active_names: list[str] = []
        persona: dict[str, Any] | None = None
        recent_personas: list[dict[str, Any]] = []

        if pass_key == "git-sync":
            return _run_git_sync_pass(
                args=args,
                spec=spec,
                selected_projects=selected_projects,
                before_snapshots=before_snapshots,
                run_record=run_record,
                date_str=date_str,
                run_start=run_start,
            )

        if pass_key == "autonomous":
            return _run_autonomous_pass(
                args=args,
                spec=spec,
                selected_projects=selected_projects,
                before_snapshots=before_snapshots,
                run_record=run_record,
                date_str=date_str,
                run_start=run_start,
            )

        if pass_key == "product":
            return _run_product_pass(
                args=args,
                spec=spec,
                selected_projects=selected_projects,
                before_snapshots=before_snapshots,
                run_record=run_record,
                date_str=date_str,
                run_start=run_start,
            )

        if pass_key in ("audit", "perf", "legal"):
            for name, pspec in selected_projects.items():
                sc = run_static_scanner(pass_key, name, pspec.path)
                qt = run_quick_repo_tests(name)
                run_record["scans"][name] = sc
                run_record["quick_tests"][name] = qt

                phase1_ok = bool(sc.get("ok")) and bool(qt.get("ok"))
                if spec.delta_skip and not args.force:
                    skip, reason = should_skip_repo_delta(
                        name,
                        pass_key,
                        before_snapshots[name].fingerprint,
                        fingerprints_db,
                        phase1_ok=phase1_ok,
                        max_skip_days=spec.max_skip_days,
                    )
                    if skip:
                        run_record["skipped_repos"][name] = reason
                        continue
                active_names.append(name)

            if not active_names:
                run_record["status"] = "skipped_delta"
                run_record["summary"] = "All target repositories match their recent clean baseline (<7d); Phase 2 LLM call skipped (0 tokens)."
                run_record["duration_s"] = round(time.monotonic() - run_start, 2)
                _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)
                embed = build_pass_embed(run_record)
                if not args.no_discord:
                    send_discord_embed(embed, dry_run=args.dry_run)
                print(json.dumps({"run": run_record, "embed": embed}, indent=2, ensure_ascii=False))
                return 0
        else:
            persona = select_daily_persona(PERSONA_HISTORY_PATH, date_str=date_str)
            recent_personas = get_recent_persona_history(PERSONA_HISTORY_PATH, limit=5, exclude_date=date_str)
            run_record["persona"] = {
                "id": persona["id"],
                "name": persona["name"],
                "archetype": persona["archetype"],
                "probe_mode": persona["probe_mode"],
                "tagline": persona["tagline"],
            }
            active_names = list(selected_projects.keys())
            shots_dir = LOGS_DIR / "runs" / date_str / "pass4-screenshots"
            probes = run_all_e2e_probes(active_names, shots_dir, persona_mode=str(persona.get("probe_mode") or "default"))
            run_record["probes"] = probes
            for pname, pdata in probes.items():
                for note in pdata.get("notes") or []:
                    run_record["findings"].append(note)
                for chk in pdata.get("checks") or []:
                    if not chk.get("passed"):
                        run_record["findings"].append(f"[{pname}] Failed E2E check `{chk['name']}`: {chk.get('detail', '')}")

        # Phase 2: Fresh isolated agy -p invocation
        if not args.no_agy:
            prompt = build_agy_prompt(
                pass_key=pass_key,
                date_str=date_str,
                active_names=active_names,
                skipped_repos=run_record["skipped_repos"],
                before_snapshots=before_snapshots,
                scans=run_record["scans"],
                quick_tests=run_record["quick_tests"],
                probes=run_record["probes"],
                persona=persona if pass_key == "persona-e2e" else None,
                recent_personas=recent_personas if pass_key == "persona-e2e" else [],
            )
            agy_log = LOGS_DIR / "runs" / date_str / f"pass-{pass_key}-agy.log"
            agy_res = invoke_agy(
                prompt=prompt,
                active_paths=[selected_projects[n].path for n in active_names],
                timeout_s=spec.timeout_s,
                log_path=agy_log,
            )
            run_record["agy_usage"] = agy_res.get("usage") or {}
            run_record["conversation_id"] = agy_res.get("conversation_id") or ""
            parsed = agy_res.get("parsed_summary") or {}
            _apply_parsed_summary(run_record, parsed)

            if not agy_res.get("ok"):
                run_record["error"] = agy_res.get("error") or "agy invocation failed"
                run_record["status"] = "failed"

            if pass_key == "persona-e2e" and run_record["persona"]:
                pnotes = list(parsed.get("persona_notes") or []) or run_record["findings"][:3]
                record_persona_findings(PERSONA_HISTORY_PATH, date_str, run_record["persona"]["id"], pnotes)
        else:
            run_record["summary"] = "Dry/Phase-1-only run (--no-agy); deterministic checks and probes completed without LLM edits."

        # Post-run git verification
        repo_changes = collect_run_changes(selected_projects, before_snapshots)
        run_record["repo_changes"] = _serialize_repo_changes(repo_changes)

        _post_run_auto_push_and_restarts(
            selected_projects=selected_projects,
            repo_changes=repo_changes,
            run_record=run_record,
            dry_run=bool(args.dry_run),
        )

        # Update fingerprint baseline for clean passing repos in passes 1-3 (skipped on dry-run)
        if pass_key in ("audit", "perf", "legal") and not args.dry_run and run_record["status"] != "failed":
            after_snapshots = snapshot_all(selected_projects)
            pass_fp = fingerprints_db.setdefault(pass_key, {})
            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            for name in active_names:
                qt_ok = bool((run_record["quick_tests"].get(name) or {}).get("ok"))
                sc_ok = bool((run_record["scans"].get(name) or {}).get("ok"))
                overlap = bool((repo_changes.get(name) or RepoChanges(name)).dirty_overlap_warning)
                if qt_ok and sc_ok and not overlap:
                    pass_fp[name] = {
                        "fingerprint": after_snapshots[name].fingerprint,
                        "clean": True,
                        "checked_at": now_iso,
                    }
            _save_json_atomic(FINGERPRINTS_PATH, fingerprints_db)

        if run_record["status"] == "running":
            any_probe_fail = any(not p.get("ok", True) for p in run_record["probes"].values())
            any_qt_fail = any(not q.get("ok", True) for q in run_record["quick_tests"].values())
            run_record["status"] = "partial" if (any_probe_fail or any_qt_fail) else "completed"

        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path = _write_and_attach_report(run_record, date_str)
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)

        # Run optional post-run hook only when meaningful findings or verified commits exist
        commits_count = sum(len(rc.commits) for rc in repo_changes.values())
        if not args.dry_run and (commits_count > 0 or run_record["findings"] or run_record["fixes"]):
            cat = {
                "audit": "security",
                "perf": "performance",
                "legal": "compliance",
                "persona-e2e": "ux_e2e",
            }.get(pass_key, "maintenance")
            ceph_msg = (
                f"Daily Pass {spec.number}/{len(PASS_SPECS)} ({spec.title}) [{date_str}]: "
                f"status={run_record['status']}, commits={commits_count}. "
                + (run_record.get("summary") or "")
            )
            _run_post_run_hook(ceph_msg, cat)

        embed = build_pass_embed(run_record)
        discord_res = {"ok": True, "skipped": True}
        if not args.no_discord:
            discord_res = send_discord_embed(embed, attachment_path=report_path, dry_run=args.dry_run)

        if not args.dry_run:
            ingest_run_record(BACKLOG_PATH, run_record)

        print(json.dumps({"run": run_record, "discord": discord_res, "embed": embed}, indent=2, ensure_ascii=False))
        return 1 if run_record["status"] == "failed" else 0
    except Exception as exc:
        run_record["status"] = "failed"
        run_record["error"] = f"Unhandled orchestrator error: {exc}"
        run_record["duration_s"] = round(time.monotonic() - run_start, 2)
        report_path: Path | None = None
        try:
            report_path = _write_and_attach_report(run_record, date_str)
        except Exception:
            report_path = None
        _save_json_atomic(RUNS_DIR / date_str / f"pass-{pass_key}.json", run_record)
        if not args.no_discord:
            send_discord_embed(build_pass_embed(run_record), attachment_path=report_path, dry_run=args.dry_run)
        print(f"Pass failed: {exc}", file=sys.stderr)
        return 1
    finally:
        release_lock(lock_fh)


def cmd_digest(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    date_str = args.date or dt.date.today().isoformat()
    day_dir = RUNS_DIR / date_str
    records: list[dict[str, Any]] = []
    if day_dir.is_dir():
        for path in sorted(day_dir.glob("pass-*.json")):
            rec = _load_json_dict(path)
            if rec:
                records.append(rec)

    digest_path = REPORTS_DIR / date_str / "daily-builder-digest.md"
    write_report(digest_path, render_daily_digest_md(date_str, records))

    embed = build_daily_rollup_embed(date_str, records)
    footer = dict(embed.get("footer") or {})
    footer_text = str(footer.get("text") or "").strip()
    footer["text"] = f"{footer_text} | Report: {digest_path.name}" if footer_text else f"Report: {digest_path.name}"
    embed["footer"] = footer

    discord_res = {"ok": True, "skipped": True}
    if not args.no_discord:
        discord_res = send_discord_embed(embed, attachment_path=digest_path, dry_run=args.dry_run)
    print(
        json.dumps(
            {
                "date": date_str,
                "passes_found": len(records),
                "report_path": str(digest_path),
                "discord": discord_res,
                "embed": embed,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if discord_res.get("ok", True) else 1


def cmd_persona(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    today = dt.date.today().isoformat()
    if args.history:
        hist = load_persona_history(PERSONA_HISTORY_PATH)
        print(json.dumps(hist, indent=2, ensure_ascii=False))
        return 0
    chosen = select_daily_persona(PERSONA_HISTORY_PATH, date_str=today, force_new=bool(args.rotate))
    recent = get_recent_persona_history(PERSONA_HISTORY_PATH, limit=5, exclude_date=today)
    print(format_persona_brief(chosen, recent))
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    selected = parse_projects_arg(args.projects)
    date_str = dt.date.today().isoformat()
    shots_dir = LOGS_DIR / "runs" / date_str / "manual-probe-screenshots"
    results = run_all_e2e_probes(list(selected.keys()), shots_dir, persona_mode=args.persona_mode)
    print(json.dumps(results, indent=2, ensure_ascii=False))
    all_ok = all(r.get("ok", False) for r in results.values())
    return 0 if all_ok else 1


def cmd_test_discord(args: argparse.Namespace) -> int:
    attach_path: Path | None = None
    if getattr(args, "attach", ""):
        attach_path = Path(args.attach).expanduser()
        if not attach_path.is_file():
            res = {"ok": False, "error": f"Attachment not found: {attach_path}"}
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 1
    embed = {
        "title": "🟢 Routine Runner • Discord Integration Online",
        "description": args.message,
        "color": 0x2ECC71,
        "footer": {
            "text": (
                f"Model: {_human_model_name(AGY_MODEL)} • {dt.date.today().isoformat()}"
                + (f" | Report: {attach_path.name}" if attach_path else "")
            )
        },
    }
    res = send_discord_embed(embed, attachment_path=attach_path, dry_run=args.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_backlog(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    if getattr(args, "prune", False):
        pruned = prune_backlog(BACKLOG_PATH, runs_dir=RUNS_DIR, active_passes=set(PASS_SPECS.keys()))
        print(json.dumps({"pruned": pruned, "summary": summarize_backlog(BACKLOG_PATH)}, indent=2, ensure_ascii=False))
        return 0
    if args.seed:
        seeded = seed_from_recent_runs(BACKLOG_PATH, RUNS_DIR, days=args.days)
        print(json.dumps({"seeded": seeded, "summary": summarize_backlog(BACKLOG_PATH)}, indent=2, ensure_ascii=False))
        return 0
    data = load_backlog(BACKLOG_PATH)
    items = data.get("items", [])
    if args.status != "all":
        items = [it for it in items if isinstance(it, dict) and it.get("status") == args.status]
    print(json.dumps({"summary": summarize_backlog(BACKLOG_PATH), "items": items}, indent=2, ensure_ascii=False))
    return 0


def cmd_roadmap(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()
    rm = load_roadmap(ROADMAP_PATH)
    if getattr(args, "project", ""):
        proj = args.project.strip()
        print(json.dumps({"project": proj, "roadmap": rm.get("projects", {}).get(proj, {})}, indent=2, ensure_ascii=False))
        return 0
    print(json.dumps(rm, indent=2, ensure_ascii=False))
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    projects = get_active_projects(include_routine_runner=bool(args.all), auto_discover=True)
    out = [
        {
            "name": p.name,
            "path": str(p.path),
            "special_focus": p.special_focus,
            "surfaces": list(p.surfaces),
            "description": p.description,
        }
        for p in projects.values()
    ]
    print(json.dumps({"count": len(out), "projects": out}, indent=2, ensure_ascii=False))
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    ensure_runtime_dirs()

    def _run_pass_fn(pass_name: str, *, projects: str = "", dry_run: bool = False, no_discord: bool = False) -> int:
        script_path = Path(__file__).resolve()
        cmd = [sys.executable, str(script_path), "run", "--pass", pass_name]
        if projects:
            cmd.extend(["--projects", projects])
        if dry_run:
            cmd.append("--dry-run")
        if no_discord:
            cmd.append("--no-discord")
        proc = subprocess.run(cmd, cwd=str(script_path.parent))
        return int(proc.returncode)

    return run_daemon_loop(
        run_pass_fn=_run_pass_fn,
        poll_seconds=args.poll_seconds,
        once=bool(args.once),
        dry_run=bool(args.dry_run),
        no_discord=bool(args.no_discord),
        max_daily_tokens=args.max_daily_tokens,
        cooldown_minutes=args.cooldown_minutes,
    )


def cmd_init(args: argparse.Namespace) -> int:
    """Scan projects_root for git repositories and write a starter routine.config.json."""
    cfg_path = get_config_path()
    if cfg_path.exists() and not args.force:
        print(f"Config already exists at {cfg_path}. Use --force to overwrite.", file=sys.stderr)
        return 1

    root = Path(args.projects_root).expanduser().resolve() if args.projects_root else get_projects_root()
    discovered: dict[str, Any] = {}
    if root.is_dir():
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and (entry / ".git").exists() and entry.name != "routine-runner":
                discovered[entry.name] = {
                    "path": str(entry),
                    "special_focus": False,
                    "description": f"Repository {entry.name}.",
                }

    payload = {
        "projects_root": str(root),
        "exclude": [],
        "projects": discovered,
        "autonomy": {
            "active_days": 30,
            "max_daily_tokens": DEFAULT_MAX_DAILY_TOKENS,
            "poll_seconds": 300,
            "cooldown_minutes": 30,
        },
    }
    _save_json_atomic(cfg_path, payload)
    print(json.dumps({"config_path": str(cfg_path), "projects_root": str(root), "projects_found": list(discovered.keys())}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Routine Runner — Scheduled multi-pass & Persona E2E orchestrator")
    sub = ap.add_subparsers(dest="command", required=True)

    init_p = sub.add_parser("init", help="Generate a starter routine.config.json from local git repositories")
    init_p.add_argument("--projects-root", default="", help="Workspace directory containing your git repositories")
    init_p.add_argument("--force", action="store_true", help="Overwrite existing routine.config.json")

    run_p = sub.add_parser("run", help="Run a scheduled pass (audit|perf|legal|persona-e2e|git-sync|autonomous|product or 1..7)")
    run_p.add_argument("--pass", dest="pass_name", required=True, help="Pass name or number (audit|perf|legal|persona-e2e|git-sync|autonomous|product|1..7)")
    run_p.add_argument("--force", action="store_true", help="Ignore delta-skip baseline and force Phase 2 execution")
    run_p.add_argument("--dry-run", action="store_true", help="Do not post live to Discord or run post-run hooks")
    run_p.add_argument("--no-discord", action="store_true", help="Skip Discord notification")
    run_p.add_argument("--no-agy", action="store_true", help="Run Phase 1 deterministic scans/E2E probes only (no LLM)")
    run_p.add_argument("--projects", default="", help="Comma-separated subset of projects")

    dig_p = sub.add_parser("digest", help="Send consolidated 0-token daily summary embed to Discord")
    dig_p.add_argument("--date", default="", help="ISO date YYYY-MM-DD (default: today)")
    dig_p.add_argument("--dry-run", action="store_true", help="Print payload without sending to Discord")
    dig_p.add_argument("--no-discord", action="store_true", help="Skip Discord notification")

    per_p = sub.add_parser("persona", help="Inspect or rotate today's adversarial Persona")
    per_p.add_argument("--peek", action="store_true", help="Show today's persona (selecting one if none chosen yet)")
    per_p.add_argument("--rotate", action="store_true", help="Force-pick a fresh persona for today")
    per_p.add_argument("--history", action="store_true", help="Print persona rotation history JSON")

    prb_p = sub.add_parser("probe", help="Run real-world E2E probes directly without calling agy")
    prb_p.add_argument("--projects", default="", help="Comma-separated subset of projects")
    prb_p.add_argument("--persona-mode", default="default", help="Browser probe perturbation mode")

    td_p = sub.add_parser("test-discord", help="Verify Discord notification delivery")
    td_p.add_argument("--message", default="Routine Runner test notification.", help="Message body")
    td_p.add_argument("--attach", default="", help="Optional .md/.txt file to attach to the Discord message")
    td_p.add_argument("--dry-run", action="store_true", help="Validate config & embed without sending")

    bl_p = sub.add_parser("backlog", help="Inspect, seed, or prune the closed-loop autonomous backlog")
    bl_p.add_argument("--seed", action="store_true", help="Seed backlog from recent pass-*.json runs")
    bl_p.add_argument("--prune", action="store_true", help="Prune excluded projects, duplicates, and stale self-heal items")
    bl_p.add_argument("--days", type=int, default=3, help="Number of recent days to seed from")
    bl_p.add_argument("--status", default="open", choices=("open", "done", "blocked", "all"), help="Filter by status")

    rm_p = sub.add_parser("roadmap", help="Inspect product usefulness roadmap and shipped features")
    rm_p.add_argument("--project", default="", help="Optional project name filter")

    pr_p = sub.add_parser("projects", help="List active priority and auto-discovered repositories")
    pr_p.add_argument("--all", action="store_true", help="Include routine-runner itself")

    dm_p = sub.add_parser("daemon", help="Run continuous event-driven autonomy daemon")
    dm_p.add_argument("--poll-seconds", type=int, default=300, help="Seconds between daemon ticks")
    dm_p.add_argument("--once", action="store_true", help="Run a single tick and exit")
    dm_p.add_argument("--dry-run", action="store_true", help="Do not push, restart services, or post to Discord")
    dm_p.add_argument("--no-discord", action="store_true", help="Skip Discord notifications")
    dm_p.add_argument("--max-daily-tokens", type=int, default=DEFAULT_MAX_DAILY_TOKENS, help="Daily LLM token budget")
    dm_p.add_argument("--cooldown-minutes", type=int, default=30, help="Minutes between autonomous backlog batches")
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "run":
        return run_pass(args)
    if args.command == "digest":
        return cmd_digest(args)
    if args.command == "persona":
        return cmd_persona(args)
    if args.command == "probe":
        return cmd_probe(args)
    if args.command == "test-discord":
        return cmd_test_discord(args)
    if args.command == "backlog":
        return cmd_backlog(args)
    if args.command == "roadmap":
        return cmd_roadmap(args)
    if args.command == "projects":
        return cmd_projects(args)
    if args.command == "daemon":
        return cmd_daemon(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
