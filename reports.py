"""Structured Builder Review Markdown report generator and finding normalizer."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from config import PASS_SPECS

_PREFIX_REPO_RE = re.compile(r"^(?:\[([a-zA-Z0-9_.-]+)\]|([a-zA-Z0-9_.-]+):)\s*(.+)$")

SEVERITY_ORDER = {"critical": 0, "high": 1, "med": 2, "medium": 2, "low": 3, "info": 4}


def normalize_finding(item: Any) -> dict[str, str]:
    """Normalize either a structured finding dict or legacy plain string into canonical fields."""
    if isinstance(item, dict):
        sev = str(item.get("severity") or "med").strip().lower()
        if sev == "medium":
            sev = "med"
        return {
            "project": str(item.get("project") or "general").strip(),
            "area": str(item.get("area") or "general").strip(),
            "severity": sev,
            "journey": str(item.get("journey") or "").strip(),
            "evidence": str(item.get("evidence") or item.get("detail") or item.get("summary") or "").strip(),
            "impact": str(item.get("impact") or "").strip(),
            "fix": str(item.get("fix") or "").strip(),
            "status": str(item.get("status") or "open").strip(),
        }
    text = str(item or "").strip()
    sev = "high" if any(tag in text.upper() for tag in ("COLD-LEAK", "FAILED", "REGRESS")) else "med"
    proj = "general"
    m = _PREFIX_REPO_RE.match(text)
    if m:
        proj = (m.group(1) or m.group(2) or "general").strip()
    return {
        "project": proj,
        "area": "probe",
        "severity": sev,
        "journey": "",
        "evidence": text,
        "impact": "",
        "fix": "",
        "status": "open",
    }


def format_finding_one_liner(item: Any) -> str:
    """Format a finding cleanly for concise Discord embed summaries."""
    f = normalize_finding(item)
    sev_tag = f["severity"].upper()
    parts = [f"[{sev_tag}]"]
    if f["project"] != "general":
        parts.append(f"**{f['project']}**")
    if f["area"] and f["area"] != "general":
        parts.append(f"({f['area']})")
    body = f["evidence"] or f["journey"] or f["impact"]
    if f["journey"] and f["evidence"] and f["journey"] not in f["evidence"]:
        body = f"{f['journey']}: {f['evidence']}"
    if f["fix"]:
        body = f"{body} -> Fix: {f['fix']}"
    if f["status"] and f["status"] not in ("open", ""):
        body = f"{body} [{f['status']}]"
    return f"{' '.join(parts)} {body}".strip()


def _sorted_findings(raw_findings: list[Any]) -> list[dict[str, str]]:
    norm = [normalize_finding(item) for item in (raw_findings or []) if str(item or "").strip()]
    return sorted(norm, key=lambda x: SEVERITY_ORDER.get(x["severity"], 9))


def render_pass_report_md(run_record: dict[str, Any]) -> str:
    """Render a detailed Builder Review Markdown report for one routine pass."""
    date_str = str(run_record.get("date") or "")
    pass_num = run_record.get("pass_number", "?")
    total_passes = len(PASS_SPECS)
    pass_title = str(run_record.get("pass_title") or "Routine Pass")
    status = str(run_record.get("status") or "unknown")
    model = str(run_record.get("model") or "")
    dur = float(run_record.get("duration_s", 0) or 0)
    tok = int((run_record.get("agy_usage") or {}).get("total_tokens", 0) or 0)

    lines: list[str] = [
        f"# Builder Review Report — Pass {pass_num}/{total_passes}: {pass_title}",
        "",
        f"- **Date:** `{date_str}`",
        f"- **Status:** `{status}`",
        f"- **Model:** `{model}`",
        f"- **Duration:** `{dur:.1f}s` | **LLM Tokens:** `{tok}`",
    ]

    persona = run_record.get("persona")
    if isinstance(persona, dict) and persona.get("name"):
        lines.append(
            f"- **Attack Persona:** **{persona.get('name')}** (`{persona.get('archetype')}`) — {persona.get('tagline', '')}"
        )

    if run_record.get("summary"):
        lines.extend(["", "## Executive Summary", "", str(run_record["summary"])])

    # Scoreboard
    lines.extend(["", "## Project Scoreboard & Telemetry", ""])
    skipped = run_record.get("skipped_repos") or {}
    probes = run_record.get("probes") or {}
    scans = run_record.get("scans") or {}
    quick_tests = run_record.get("quick_tests") or {}
    git_sync = run_record.get("git_sync")

    if isinstance(git_sync, dict) and git_sync.get("before"):
        b_sync = git_sync.get("before") or {}
        a_sync = git_sync.get("after") or b_sync
        lines.extend([
            "### Git Sync Scoreboard (Before -> After)",
            "",
            "| Repo | Branch | Dirty/Untracked | Ahead/Behind | Outcome |",
            "| --- | --- | --- | --- | --- |",
        ])
        for repo_name, b_st in b_sync.items():
            a_st = a_sync.get(repo_name) or b_st
            b_dirty = len(b_st.get("dirty_files") or []) + len(b_st.get("untracked_files") or [])
            a_dirty = len(a_st.get("dirty_files") or []) + len(a_st.get("untracked_files") or [])
            b_ab = f"+{b_st.get('ahead', 0)}/-{b_st.get('behind', 0)}"
            a_ab = f"+{a_st.get('ahead', 0)}/-{a_st.get('behind', 0)}"
            if a_st.get("diverged"):
                outcome = "diverged (manual rebase)"
            elif not a_st.get("needs_action"):
                outcome = "clean & synced"
            else:
                outcome = "open items"
            lines.append(
                f"| `{repo_name}` | `{a_st.get('branch') or 'DETACHED'}` | `{b_dirty}` -> `{a_dirty}` | `{b_ab}` -> `{a_ab}` | {outcome} |"
            )
    if not (isinstance(git_sync, dict) and git_sync.get("before")):
      ordered_names = list(dict.fromkeys([*skipped.keys(), *probes.keys(), *scans.keys()]))
      for name in ordered_names:
        if name in skipped:
            lines.append(f"- **{name}**: skipped ({skipped[name]})")
        elif name in probes:
            pr = probes[name]
            lines.append(f"- **{name}**: E2E `{pr.get('passed', 0)}/{pr.get('total', 0)}` passed")
            for chk in pr.get("checks") or []:
                mark = "PASS" if chk.get("passed") else "FAIL"
                det = f" ({chk['detail']})" if chk.get("detail") else ""
                lines.append(f"  - [{mark}] `{chk.get('name')}`{det}")
            cs = pr.get("cold_stranger") or {}
            if isinstance(cs, dict) and cs:
                lines.append(
                    f"  - Cold Stranger: `ttfcMs={cs.get('ttfcMs', 0)}`, `stuckSpinner={cs.get('stuckSpinner')}`, "
                    f"`defaultLeaks={len(cs.get('defaultLeaks') or [])}`, `cadences={cs.get('channelCadences') or []}`"
                )
                if cs.get("heroPromise"):
                    lines.append(f"  - Hero Promise: `{cs['heroPromise']}`")
        elif name in scans:
            sc = scans[name]
            qt = quick_tests.get(name) or {}
            lines.append(f"- **{name}**: scan={sc.get('ok')} | unit_tests={qt.get('ok')} ({qt.get('detail', '')})")
            if "grade" in sc:
                lines.append(
                    f"  - Grade: `{sc.get('grade')}` ({sc.get('grades')}), security hits: `{sc.get('sec_count', 0)}`, "
                    f"tests: `{sc.get('tests')}`"
                )
            elif "leads_count" in sc:
                lines.append(
                    f"  - Files: `{sc.get('files', 0)}`, lines: `{sc.get('lines', 0)}`, perf leads: `{sc.get('leads_count', 0)}`"
                )
            elif "high_count" in sc:
                lines.append(
                    f"  - Legal hits: high=`{sc.get('high_count', 0)}` med=`{sc.get('med_count', 0)}`, "
                    f"dep_risks=`{sc.get('dep_risks_count', 0)}`"
                )

    # Detailed Builder Findings
    findings = _sorted_findings(run_record.get("findings") or [])
    lines.extend(["", "## Detailed Builder Findings", ""])
    if not findings:
        lines.append("No actionable defects found in this pass.")
    else:
        for idx, f in enumerate(findings, start=1):
            lines.append(f"### {idx}. [{f['severity'].upper()}] `{f['project']}` — {f['area']}")
            if f["journey"]:
                lines.append(f"- **Journey / Surface:** {f['journey']}")
            if f["evidence"]:
                lines.append(f"- **Observed Evidence:** {f['evidence']}")
            if f["impact"]:
                lines.append(f"- **User / Business Impact:** {f['impact']}")
            if f["fix"]:
                lines.append(f"- **Recommended / Applied Fix:** {f['fix']}")
            lines.append(f"- **Status:** `{f['status']}`")
            lines.append("")

    # Fixes & Commits
    fixes = [str(x).strip() for x in (run_record.get("fixes") or []) if str(x).strip()]
    lines.extend(["## Verified Fixes & Commits", ""])
    for fix in fixes:
        lines.append(f"- {fix}")
    has_commits = False
    for repo_name, rc in (run_record.get("repo_changes") or {}).items():
        for c in rc.get("commits") or []:
            has_commits = True
            stat = f" ({c['shortstat']})" if c.get("shortstat") else ""
            lines.append(f"- Commit `{repo_name}` `{c.get('sha')}`: {c.get('subject')}{stat}")
        if rc.get("dirty_overlap_warning"):
            lines.append(f"- WARNING `{repo_name}` touched pre-existing WIP: {', '.join(rc['dirty_overlap_warning'])}")
    if not fixes and not has_commits:
        lines.append("No code changes committed in this run.")

    # Feature & Business-Logic Proposals
    proposals = [str(x).strip() for x in (run_record.get("feature_and_logic_proposals") or []) if str(x).strip()]
    if proposals:
        lines.extend(["", "## Product, UX & Business-Logic Proposals", ""])
        for p in proposals:
            lines.append(f"- {p}")

    # Follow-ups
    followups = [str(x).strip() for x in (run_record.get("followups") or []) if str(x).strip()]
    if followups:
        lines.extend(["", "## Deferred Follow-ups", ""])
        for fu in followups:
            lines.append(f"- {fu}")

    shipped_features = run_record.get("shipped_features") or []
    usefulness_scores = run_record.get("usefulness_scores") or {}
    if shipped_features or usefulness_scores:
        lines.extend(["", "## Shipped Features & Usefulness Gains", ""])
        for feat in shipped_features:
            if isinstance(feat, dict):
                lines.append(
                    f"- **{feat.get('project', 'general')}**: {feat.get('title', '')} "
                    f"(Use: `{feat.get('how_to_use', '')}` | Verified: `{feat.get('verification', '')}`)"
                )
        if isinstance(usefulness_scores, dict) and usefulness_scores:
            lines.append("")
            for proj, sc in usefulness_scores.items():
                if isinstance(sc, dict):
                    des = sc.get("desirability_score")
                    des_str = f" | desirability: **{des}/100**" if des is not None else ""
                    fi_gap = f" | First-impression gap: {sc.get('first_impression_gap')}" if sc.get("first_impression_gap") else ""
                    lines.append(
                        f"- `{proj}` usefulness score: **{sc.get('score', '?')}/100**{des_str} — Gap: {sc.get('biggest_gap', '')}{fi_gap}"
                    )

    auto_push = run_record.get("auto_push") or {}
    if auto_push:
        lines.extend(["", "## Auto-Push Results", ""])
        for repo, res in auto_push.items():
            if res.get("pushed"):
                lines.append(f"- `{repo}`: pushed `{res.get('branch')}` (+{res.get('ahead', 0)})")
            else:
                reason = res.get("error") or res.get("reason") or ("dry-run" if res.get("dry_run") else "skipped")
                lines.append(f"- `{repo}`: not pushed ({reason})")

    restarts = run_record.get("service_restarts") or []
    if restarts:
        lines.extend(["", "## Service Restarts & Health Checks", ""])
        for r in restarts:
            mark = "OK" if r.get("ok") else "FAIL"
            detail = r.get("error") or ("restarted" if r.get("restarted") else r.get("action", "checked"))
            lines.append(f"- [{mark}] `{r.get('unit')}` (`{r.get('repo')}`): {detail}")

    backlog_outcomes = run_record.get("backlog_outcomes")
    if isinstance(backlog_outcomes, dict) and backlog_outcomes:
        lines.extend([
            "",
            "## Autonomous Backlog Outcomes",
            "",
            f"- Done: `{backlog_outcomes.get('done', 0)}` | Open: `{backlog_outcomes.get('open', 0)}` | Blocked: `{backlog_outcomes.get('blocked', 0)}`",
        ])

    if run_record.get("error"):
        lines.extend(["", "## Errors", "", f"```text\n{run_record['error']}\n```"])

    return "\n".join(lines).rstrip() + "\n"


def render_daily_digest_md(date_str: str, pass_records: list[dict[str, Any]]) -> str:
    """Render the consolidated daily Builder Review Markdown digest across all 5 passes."""
    by_key = {str(r.get("pass_key")): r for r in pass_records}
    expected_order = [
        ("audit", "Pass 1 (02:00 Security & Maintenance)"),
        ("perf", "Pass 2 (06:00 Performance & Resource)"),
        ("legal", "Pass 3 (10:00 Legal & Compliance)"),
        ("persona-e2e", "Pass 4 (14:00 Real-World E2E & Daily Persona Attack)"),
        ("git-sync", "Pass 5 (17:30 Git Sync & Publish)"),
    ]

    lines = [
        f"# Daily Builder Review Digest — {date_str}",
        "",
        "Consolidated engineering, security, latency, legal, UX, and business-logic report across all active repositories.",
        "",
        "## Pass Execution",
        "",
    ]

    all_findings: list[dict[str, str]] = []
    all_commits: list[str] = []
    all_proposals: list[str] = []

    for key, label in expected_order:
        rec = by_key.get(key)
        if not rec:
            lines.append(f"- **{label}**: `missed / not recorded`")
            continue
        dur = float(rec.get("duration_s", 0) or 0)
        tok = int((rec.get("agy_usage") or {}).get("total_tokens", 0) or 0)
        lines.append(f"- **{label}**: `{rec.get('status')}` ({dur:.0f}s, {tok} tokens) — {rec.get('summary', '')}")

        for f in _sorted_findings(rec.get("findings") or []):
            f["pass_key"] = key
            all_findings.append(f)

        for repo_name, rc in (rec.get("repo_changes") or {}).items():
            for c in rc.get("commits") or []:
                all_commits.append(f"- `{repo_name}` `{c.get('sha')}` ({key}): {c.get('subject')}")

        for p in rec.get("feature_and_logic_proposals") or []:
            if str(p).strip():
                all_proposals.append(f"- [{key}] {str(p).strip()}")

    lines.extend(["", "## Verified Commits Today", ""])
    lines.extend(all_commits if all_commits else ["No commits recorded today."])

    lines.extend(["", "## Top Builder Findings Across Passes", ""])
    sorted_all = sorted(all_findings, key=lambda x: SEVERITY_ORDER.get(x["severity"], 9))
    if not sorted_all:
        lines.append("No findings recorded today.")
    else:
        for idx, f in enumerate(sorted_all[:25], start=1):
            pk = f.get("pass_key", "")
            lines.append(f"{idx}. [{f['severity'].upper()}] `{f['project']}` ({pk}/{f['area']}): {f['evidence']}")
            if f["fix"]:
                lines.append(f"   - Fix: {f['fix']} (`{f['status']}`)")

    if all_proposals:
        lines.extend(["", "## Feature, UX & Business-Logic Proposals", ""])
        lines.extend(all_proposals[:15])

    return "\n".join(lines).rstrip() + "\n"


def write_report(path: Path, content: str) -> Path:
    """Atomically write a Markdown report file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)
    return path
