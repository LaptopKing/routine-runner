"""Closed-loop autonomous backlog store for findings, followups, proposals, and self-heal tasks."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from config import PASS_SPECS, get_configured_projects, get_discovery_exclude
from reports import normalize_finding

KIND_PRIORITY = {"self_heal": 0, "feature": 1, "finding": 1, "followup": 2, "proposal": 2}
SEVERITY_ORDER = {"critical": 0, "high": 1, "med": 2, "medium": 2, "low": 3, "info": 4}
_PREFIX_REPO_RE = re.compile(r"^(?:\[([a-zA-Z0-9_-]+)\]|([a-zA-Z0-9_-]+):)\s*(.+)$")
_VIEWPORT_NOISE_RE = re.compile(r"\s*\((?:desktop|mobile)\)\s*", re.IGNORECASE)
_URL_QUERY_RE = re.compile(r"(https?://[^\s?]+)\?[^\s]+")


def _is_transient_quota_error(err: str) -> bool:
    """Return True when an error string represents a transient API quota/rate-limit failure."""
    low = (err or "").lower()
    return any(tok in low for tok in ("resource_exhausted", "quota reached", "code 429", "rate limit", "rate_limit"))


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_backlog(path: Path) -> dict[str, Any]:
    """Load backlog JSON from disk, returning a valid empty structure if missing or corrupt."""
    if not path.is_file():
        return {"version": 1, "updated_at": _utc_now_iso(), "items": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "updated_at": _utc_now_iso(), "items": []}


def save_backlog(path: Path, data: dict[str, Any]) -> None:
    """Atomically persist backlog JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = 1
    data["updated_at"] = _utc_now_iso()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _normalize_probe_title(title: str) -> str:
    """Collapse viewport/query-string noise in probe findings so duplicates merge cleanly."""
    cleaned = _VIEWPORT_NOISE_RE.sub(" ", title)
    cleaned = _URL_QUERY_RE.sub(r"\1", cleaned)
    return " ".join(cleaned.split())


def make_item_id(project: str, kind: str, key_text: str) -> str:
    """Compute deterministic 12-char hex ID from normalized (project, kind, key_text)."""
    norm_text = _normalize_probe_title(key_text).strip().lower()
    norm = f"{project.strip().lower()}|{kind.strip().lower()}|{norm_text}"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _infer_project_and_text(raw: str, default_project: str = "general") -> tuple[str, str]:
    text = raw.strip()
    m = _PREFIX_REPO_RE.match(text)
    if m:
        candidate = (m.group(1) or m.group(2) or "").strip()
        rest = m.group(3).strip()
        if candidate:
            return candidate, rest
    for name in get_configured_projects():
        if text.lower().startswith(f"{name} "):
            return name, text[len(name):].strip()
    return default_project, text


def _upsert_item(
    by_id: dict[str, dict[str, Any]],
    *,
    project: str,
    kind: str,
    severity: str,
    title: str,
    evidence: str,
    proposed_fix: str,
    source_pass: str,
    now_iso: str,
    status_hint: str = "open",
    max_attempts: int = 3,
) -> tuple[int, int, int]:
    """Insert or update a backlog item. Returns (added, updated, closed)."""
    item_id = make_item_id(project, kind, title)
    sev = severity.lower().strip()
    if sev == "medium":
        sev = "med"
    if sev not in SEVERITY_ORDER:
        sev = "med"

    existing = by_id.get(item_id)
    if status_hint == "fixed":
        if existing and existing.get("status") != "done":
            existing["status"] = "done"
            existing["updated_at"] = now_iso
            existing["last_error"] = ""
            return (0, 0, 1)
        return (0, 0, 0)

    if existing is None:
        by_id[item_id] = {
            "id": item_id,
            "project": project,
            "kind": kind,
            "severity": sev,
            "title": title[:220],
            "evidence": evidence[:600],
            "proposed_fix": proposed_fix[:400],
            "source_pass": source_pass,
            "status": "open",
            "attempts": 0,
            "max_attempts": max_attempts,
            "created_at": now_iso,
            "updated_at": now_iso,
            "last_error": "",
            "resolution_commit": "",
        }
        return (1, 0, 0)

    # Preserve done/blocked unless a self_heal item recurs
    if existing.get("status") == "done":
        if kind == "self_heal":
            existing["status"] = "open"
            existing["attempts"] = 0
            existing["updated_at"] = now_iso
            existing["evidence"] = evidence[:600]
            return (0, 1, 0)
        return (0, 0, 0)

    if existing.get("status") == "blocked":
        return (0, 0, 0)

    existing["updated_at"] = now_iso
    if SEVERITY_ORDER.get(sev, 9) < SEVERITY_ORDER.get(str(existing.get("severity", "med")), 9):
        existing["severity"] = sev
    if evidence and len(evidence) > len(str(existing.get("evidence") or "")):
        existing["evidence"] = evidence[:600]
    if proposed_fix and not existing.get("proposed_fix"):
        existing["proposed_fix"] = proposed_fix[:400]
    return (0, 1, 0)


def ingest_run_record(
    backlog_path: Path,
    run_record: dict[str, Any],
    *,
    now_iso: str | None = None,
) -> dict[str, int]:
    """Harvest open findings, followups, proposals, and pass failures into backlog.json."""
    ts = now_iso or _utc_now_iso()
    data = load_backlog(backlog_path)
    by_id: dict[str, dict[str, Any]] = {
        str(item["id"]): item for item in data.get("items", []) if isinstance(item, dict) and item.get("id")
    }
    added = updated = closed = 0
    pass_key = str(run_record.get("pass_key") or "unknown")

    excl = get_discovery_exclude()
    for raw_f in run_record.get("findings") or []:
        f = normalize_finding(raw_f)
        proj = f["project"] or "general"
        if proj in excl:
            continue
        title = _normalize_probe_title(f["journey"] or f["evidence"])
        if not title:
            continue
        a, u, c = _upsert_item(
            by_id,
            project=proj,
            kind="finding",
            severity=f["severity"],
            title=title,
            evidence=f["evidence"],
            proposed_fix=f["fix"],
            source_pass=pass_key,
            now_iso=ts,
            status_hint=f["status"],
        )
        added += a
        updated += u
        closed += c

    for raw_fu in run_record.get("followups") or []:
        text = str(raw_fu or "").strip()
        if not text:
            continue
        proj, clean = _infer_project_and_text(text)
        if proj in excl:
            continue
        a, u, c = _upsert_item(
            by_id,
            project=proj,
            kind="followup",
            severity="med",
            title=clean,
            evidence=text,
            proposed_fix="",
            source_pass=pass_key,
            now_iso=ts,
        )
        added += a
        updated += u
        closed += c

    for raw_prop in run_record.get("feature_and_logic_proposals") or []:
        text = str(raw_prop or "").strip()
        if not text:
            continue
        proj, clean = _infer_project_and_text(text)
        if proj in excl:
            continue
        a, u, c = _upsert_item(
            by_id,
            project=proj,
            kind="proposal",
            severity="low",
            title=clean,
            evidence=text,
            proposed_fix=clean,
            source_pass=pass_key,
            now_iso=ts,
        )
        added += a
        updated += u
        closed += c

    for raw_feat in run_record.get("next_roadmap_items") or []:
        if not isinstance(raw_feat, dict):
            continue
        proj = str(raw_feat.get("project") or "general").strip()
        title = str(raw_feat.get("title") or "").strip()
        if not title or proj in excl:
            continue
        a, u, c = _upsert_item(
            by_id,
            project=proj,
            kind="feature",
            severity="high",
            title=title,
            evidence=str(raw_feat.get("impact") or title),
            proposed_fix=str(raw_feat.get("proposed_fix") or title),
            source_pass=pass_key,
            now_iso=ts,
        )
        added += a
        updated += u
        closed += c

    if run_record.get("status") == "failed" or run_record.get("error"):
        err = str(run_record.get("error") or "pass failed without error message").strip()
        if not _is_transient_quota_error(err):
            a, u, c = _upsert_item(
                by_id,
                project="routine-runner",
                kind="self_heal",
                severity="high",
                title=f"Pass `{pass_key}` failed: {err[:120]}",
                evidence=err,
                proposed_fix="Inspect routine-runner logs/tests and fix the root cause.",
                source_pass=pass_key,
                now_iso=ts,
            )
            added += a
            updated += u
            closed += c
    elif run_record.get("status") in ("completed", "skipped_delta", "partial") and not run_record.get("error"):
        for item in by_id.values():
            if (
                item.get("kind") == "self_heal"
                and item.get("status") == "open"
                and item.get("source_pass") == pass_key
            ):
                item["status"] = "done"
                item["updated_at"] = ts
                item["last_error"] = ""
                closed += 1

    data["items"] = list(by_id.values())
    save_backlog(backlog_path, data)
    return {"added": added, "updated": updated, "closed": closed}


def record_self_heal_item(
    backlog_path: Path,
    *,
    title: str,
    evidence: str,
    source_pass: str = "self-heal",
    severity: str = "high",
) -> dict[str, Any]:
    """Record a self-maintenance/self-heal item for routine-runner."""
    ts = _utc_now_iso()
    data = load_backlog(backlog_path)
    by_id: dict[str, dict[str, Any]] = {
        str(item["id"]): item for item in data.get("items", []) if isinstance(item, dict) and item.get("id")
    }
    _upsert_item(
        by_id,
        project="routine-runner",
        kind="self_heal",
        severity=severity,
        title=title,
        evidence=evidence,
        proposed_fix="Diagnose and fix routine-runner.",
        source_pass=source_pass,
        now_iso=ts,
    )
    data["items"] = list(by_id.values())
    save_backlog(backlog_path, data)
    return by_id[make_item_id("routine-runner", "self_heal", title)]


def select_next_batch(
    backlog_path: Path,
    *,
    max_items: int = 3,
    allowed_projects: set[str] | None = None,
    special_focus_projects: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Select highest-priority open backlog items eligible for autonomous execution."""
    data = load_backlog(backlog_path)
    focus = special_focus_projects or {k for k, v in get_configured_projects().items() if v.special_focus}

    candidates: list[dict[str, Any]] = []
    for item in data.get("items", []):
        if not isinstance(item, dict):
            continue
        if item.get("status") != "open":
            continue
        attempts = int(item.get("attempts", 0) or 0)
        max_att = int(item.get("max_attempts", 3) or 3)
        if attempts >= max_att:
            continue
        proj = str(item.get("project") or "general")
        if allowed_projects is not None and proj not in allowed_projects:
            if not (item.get("kind") == "self_heal" and proj == "routine-runner"):
                continue
        candidates.append(item)

    candidates.sort(
        key=lambda it: (
            KIND_PRIORITY.get(str(it.get("kind", "proposal")), 9),
            SEVERITY_ORDER.get(str(it.get("severity", "med")).lower(), 9),
            0 if str(it.get("project", "")) in focus else 1,
            int(it.get("attempts", 0) or 0),
            str(it.get("created_at", "")),
        )
    )
    if max_items <= 0:
        return []
    if max_items >= 2:
        value_items = [c for c in candidates if c.get("kind") in ("feature", "proposal")]
        if value_items:
            chosen = [value_items[0]]
            chosen_ids = {chosen[0]["id"]}
            for c in candidates:
                if len(chosen) >= max_items:
                    break
                if c["id"] not in chosen_ids:
                    chosen.append(c)
                    chosen_ids.add(c["id"])
            return chosen
    return candidates[:max_items]


def prune_backlog(
    backlog_path: Path,
    *,
    excluded_projects: set[str] | None = None,
    runs_dir: Path | None = None,
    active_passes: set[str] | None = None,
) -> dict[str, int]:
    """Remove excluded projects, collapse normalized probe duplicates, and close stale self-heal items."""
    excl = excluded_projects if excluded_projects is not None else set(get_discovery_exclude())
    active = active_passes if active_passes is not None else set(PASS_SPECS.keys())
    data = load_backlog(backlog_path)
    items = [it for it in data.get("items", []) if isinstance(it, dict)]

    # Check latest passing status per pass_key if runs_dir provided
    passing_passes: set[str] = set()
    if runs_dir and runs_dir.is_dir():
        for d in sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True)[:3]:
            for f in d.glob("pass-*.json"):
                try:
                    rec = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(rec, dict) and rec.get("status") in ("completed", "skipped_delta", "partial") and not rec.get("error"):
                    passing_passes.add(str(rec.get("pass_key") or ""))

    deduped: dict[str, dict[str, Any]] = {}
    removed = 0
    closed = 0
    for it in items:
        proj = str(it.get("project") or "general")
        if proj in excl:
            removed += 1
            continue
        kind = str(it.get("kind") or "finding")
        title = _normalize_probe_title(str(it.get("title") or ""))
        new_id = make_item_id(proj, kind, title)
        it["id"] = new_id
        it["title"] = title[:220]
        src_pass = str(it.get("source_pass") or "")
        if kind == "self_heal" and it.get("status") == "open":
            if src_pass in passing_passes or (src_pass and src_pass not in active):
                it["status"] = "done"
                closed += 1
        if new_id in deduped:
            removed += 1
            continue
        deduped[new_id] = it

    data["items"] = list(deduped.values())
    save_backlog(backlog_path, data)
    return {"remaining": len(data["items"]), "removed": removed, "closed": closed}


def apply_batch_results(
    backlog_path: Path,
    selected_ids: list[str],
    results: list[dict[str, Any]],
    *,
    commits_by_project: dict[str, list[dict[str, str]]] | None = None,
    run_error: str = "",
) -> dict[str, int]:
    """Update backlog item statuses and attempt counts after an autonomous pass."""
    ts = _utc_now_iso()
    data = load_backlog(backlog_path)
    by_id: dict[str, dict[str, Any]] = {
        str(item["id"]): item for item in data.get("items", []) if isinstance(item, dict) and item.get("id")
    }
    res_map: dict[str, dict[str, Any]] = {
        str(r.get("id")): r for r in (results or []) if isinstance(r, dict) and r.get("id")
    }

    done_cnt = blocked_cnt = open_cnt = 0
    for item_id in selected_ids:
        item = by_id.get(item_id)
        if not item:
            continue
        item["attempts"] = int(item.get("attempts", 0) or 0) + 1
        item["updated_at"] = ts
        max_att = int(item.get("max_attempts", 3) or 3)

        r = res_map.get(item_id) or {}
        r_status = str(r.get("status") or "open").strip().lower()
        note = str(r.get("note") or "").strip()

        if r_status == "done":
            item["status"] = "done"
            item["last_error"] = ""
            proj = str(item.get("project") or "")
            proj_commits = (commits_by_project or {}).get(proj) or []
            if proj_commits:
                item["resolution_commit"] = str(proj_commits[-1].get("sha") or "")
            done_cnt += 1
        elif r_status == "blocked" or item["attempts"] >= max_att:
            item["status"] = "blocked"
            item["last_error"] = (note or run_error or "max attempts reached")[:400]
            blocked_cnt += 1
        else:
            item["status"] = "open"
            item["last_error"] = (note or run_error)[:400]
            open_cnt += 1

    data["items"] = list(by_id.values())
    save_backlog(backlog_path, data)
    return {"done": done_cnt, "blocked": blocked_cnt, "open": open_cnt}


def seed_from_recent_runs(backlog_path: Path, runs_dir: Path, *, days: int = 3) -> dict[str, int]:
    """Ingest recent pass-*.json files from runs_dir into backlog_path."""
    totals = {"added": 0, "updated": 0, "closed": 0}
    if not runs_dir.is_dir():
        return totals
    day_dirs = sorted([d for d in runs_dir.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True)[:days]
    for d in reversed(day_dirs):
        for p in sorted(d.glob("pass-*.json")):
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(rec, dict):
                res = ingest_run_record(backlog_path, rec)
                totals["added"] += res["added"]
                totals["updated"] += res["updated"]
                totals["closed"] += res["closed"]
    return totals


def summarize_backlog(backlog_path: Path) -> dict[str, Any]:
    """Return compact counts of backlog items by status, kind, severity, and project."""
    data = load_backlog(backlog_path)
    items = [it for it in data.get("items", []) if isinstance(it, dict)]
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    by_project: dict[str, int] = {}
    for it in items:
        st = str(it.get("status") or "open")
        by_status[st] = by_status.get(st, 0) + 1
        if st == "open":
            k = str(it.get("kind") or "finding")
            p = str(it.get("project") or "general")
            by_kind[k] = by_kind.get(k, 0) + 1
            by_project[p] = by_project.get(p, 0) + 1
    return {
        "total": len(items),
        "updated_at": data.get("updated_at", ""),
        "by_status": by_status,
        "open_by_kind": by_kind,
        "open_by_project": by_project,
    }
