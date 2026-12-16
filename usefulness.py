"""Deterministic product usefulness scanner, focus rotation, and roadmap persistence."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from config import ProjectSpec

_SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "target", "__pycache__",
    "dist", "build", ".next", ".pytest_cache", "logs", "state", "reports",
})
_CODE_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".sh"})
_STUB_RE = re.compile(r"\b(TODO|FIXME|NotImplementedError|placeholder)\b|pass\s*#\s*TODO", re.IGNORECASE)


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_roadmap(path: Path) -> dict[str, Any]:
    """Load product_roadmap.json with safe defaults."""
    if not path.is_file():
        return {"version": 1, "updated_at": _utc_now_iso(), "last_focus_index": 0, "projects": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("projects"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"version": 1, "updated_at": _utc_now_iso(), "last_focus_index": 0, "projects": {}}


def save_roadmap(path: Path, data: dict[str, Any]) -> None:
    """Atomically persist product_roadmap.json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = 1
    data["updated_at"] = _utc_now_iso()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _recent_git_commits(repo_path: Path, limit: int = 5) -> list[str]:
    if not (repo_path / ".git").exists():
        return []
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_path), "log", f"-{limit}", "--format=%h %s"],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if res.returncode == 0:
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return []


def _scan_stubs_and_entries(repo_path: Path) -> tuple[list[str], list[str], bool]:
    """Scan bounded source files for TODO/NotImplementedError stubs, entry points, and tests."""
    stubs: list[str] = []
    entries: list[str] = []
    has_tests = (repo_path / "tests").is_dir() or (repo_path / "src" / "__tests__").is_dir()

    pkg_json = repo_path / "package.json"
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
            scripts = pkg.get("scripts") if isinstance(pkg, dict) else {}
            if isinstance(scripts, dict):
                for k in sorted(scripts.keys())[:8]:
                    entries.append(f"npm:{k}")
        except (OSError, json.JSONDecodeError):
            pass

    files_scanned = 0
    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in sorted(dirs) if d not in _SKIP_DIRS and not d.startswith(".")]
        rel_root = Path(root).relative_to(repo_path)
        for fname in sorted(files):
            if files_scanned >= 250:
                break
            fpath = Path(root) / fname
            rel_path = str(rel_root / fname) if str(rel_root) != "." else fname
            if fname == "page.tsx" or fname == "route.ts":
                if len(entries) < 15:
                    entries.append(rel_path)
            if "test_" in fname or ".test." in fname or ".spec." in fname:
                has_tests = True
            if fpath.suffix.lower() not in _CODE_EXTS:
                continue
            try:
                if fpath.stat().st_size > 200_000:
                    continue
                files_scanned += 1
                if len(stubs) < 12:
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                    for idx, line in enumerate(text.splitlines(), start=1):
                        if _STUB_RE.search(line):
                            stubs.append(f"{rel_path}:{idx}: {line.strip()[:100]}")
                            if len(stubs) >= 12:
                                break
            except OSError:
                continue
        if files_scanned >= 250:
            break

    return stubs, entries[:15], has_tests


_QUICKSTART_FENCE_RE = re.compile(r"```(?:bash|sh|console|shell)\b", re.IGNORECASE)
_VISUAL_DEMO_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)|sample output|example output|\bdemo\b", re.IGNORECASE)


def _find_latest_screenshots(project_name: str, logs_dir: Path | None, limit: int = 4) -> list[str]:
    if logs_dir is None:
        return []
    runs_dir = logs_dir / "runs"
    if not runs_dir.is_dir():
        return []
    for day_dir in sorted([d for d in runs_dir.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True):
        shots_dir = day_dir / "pass4-screenshots"
        if not shots_dir.is_dir():
            continue
        matches = sorted(str(p) for p in shots_dir.glob(f"{project_name}_*.png"))
        if matches:
            return matches[:limit]
    return []


def _audit_first_impression(spec: ProjectSpec, logs_dir: Path | None = None) -> dict[str, Any]:
    """Inspect README quickstart/demo cues and latest UI screenshots for first-impression magnetism."""
    readme_path = spec.path / "README.md"
    has_readme = readme_path.is_file()
    readme_lines = 0
    has_quickstart = False
    has_demo = False
    gaps: list[str] = []

    if has_readme:
        try:
            text = readme_path.read_text(encoding="utf-8", errors="replace")
            readme_lines = len(text.splitlines())
            has_quickstart = bool(_QUICKSTART_FENCE_RE.search(text))
            has_demo = bool(_VISUAL_DEMO_RE.search(text))
        except OSError:
            pass
    else:
        gaps.append("Missing README.md (no 10-second pitch or quickstart)")

    if has_readme and readme_lines < 15:
        gaps.append(f"README.md is very short ({readme_lines} lines)")
    if has_readme and not has_quickstart:
        gaps.append("README.md lacks a copy-pasteable bash/sh quickstart block")
    if has_readme and not has_demo:
        gaps.append("README.md lacks a visual screenshot, GIF, or sample output block")

    latest_screenshots = _find_latest_screenshots(spec.name, logs_dir) if "web-ui" in spec.surfaces else []
    if "web-ui" in spec.surfaces and not latest_screenshots:
        gaps.append("No recent web-ui screenshots found to verify visual appeal")

    return {
        "has_readme": has_readme,
        "readme_lines": readme_lines,
        "has_quickstart_cmd": has_quickstart,
        "has_visual_or_output_demo": has_demo,
        "latest_screenshots": latest_screenshots,
        "gaps": gaps,
    }


def audit_project_usefulness(
    spec: ProjectSpec,
    roadmap_path: Path | None = None,
    logs_dir: Path | None = None,
) -> dict[str, Any]:
    """Run a fast, bounded usefulness and first-impression audit for a single project."""
    if not spec.path.is_dir():
        return {
            "project": spec.name,
            "path": str(spec.path),
            "exists": False,
            "usefulness_goals": list(spec.usefulness_goals),
            "first_impression_goals": list(spec.first_impression_goals),
            "core_promises": list(spec.core_promises),
            "recent_commits": [],
            "todo_stubs": [],
            "entry_points": [],
            "has_readme": False,
            "has_tests": False,
            "first_impression": {"gaps": ["Project directory missing"], "latest_screenshots": []},
            "roadmap_state": {},
        }

    stubs, entries, has_tests = _scan_stubs_and_entries(spec.path)
    roadmap_state: dict[str, Any] = {}
    if roadmap_path is not None:
        rm = load_roadmap(roadmap_path)
        roadmap_state = rm.get("projects", {}).get(spec.name, {})

    return {
        "project": spec.name,
        "path": str(spec.path),
        "exists": True,
        "usefulness_goals": list(spec.usefulness_goals),
        "first_impression_goals": list(spec.first_impression_goals),
        "core_promises": list(spec.core_promises),
        "recent_commits": _recent_git_commits(spec.path, limit=5),
        "todo_stubs": stubs,
        "entry_points": entries,
        "has_readme": (spec.path / "README.md").is_file(),
        "has_tests": has_tests,
        "first_impression": _audit_first_impression(spec, logs_dir=logs_dir),
        "roadmap_state": roadmap_state,
    }


def select_focus_projects(
    projects: dict[str, ProjectSpec],
    roadmap_path: Path,
    *,
    count: int = 2,
) -> list[str]:
    """Pick focus projects that haven't been built most recently, preferring special_focus/low score."""
    if not projects or count <= 0:
        return []
    rm = load_roadmap(roadmap_path)
    rm_projects = rm.get("projects") or {}

    candidates: list[tuple[str, int, int, str]] = []
    for name, spec in projects.items():
        if not spec.path.is_dir():
            continue
        pstate = rm_projects.get(name) if isinstance(rm_projects.get(name), dict) else {}
        last_built = str(pstate.get("last_built_at") or "")
        score = int(pstate.get("score", 50) or 50)
        desirability = int(pstate.get("desirability_score", 50) or 50)
        effective_score = min(score, desirability)
        focus_rank = 0 if spec.special_focus else 1
        candidates.append((last_built, focus_rank, effective_score, name))

    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [c[3] for c in candidates[:count]]


def record_product_outcome(
    roadmap_path: Path,
    *,
    date_str: str,
    shipped_features: list[dict[str, Any]],
    next_roadmap_items: list[dict[str, Any]],
    usefulness_scores: dict[str, Any],
    commits_by_project: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, int]:
    """Persist shipped features, updated usefulness scores, and next planned items to product_roadmap.json."""
    rm = load_roadmap(roadmap_path)
    rm_projects = rm.setdefault("projects", {})
    now_iso = _utc_now_iso()
    shipped_count = 0
    planned_added = 0
    updated_projects: set[str] = set()

    def _ensure_proj(name: str) -> dict[str, Any]:
        entry = rm_projects.get(name)
        if not isinstance(entry, dict):
            entry = {
                "score": 50,
                "desirability_score": 50,
                "biggest_gap": "",
                "first_impression_gap": "",
                "shipped": [],
                "planned": [],
                "last_built_at": "",
            }
            rm_projects[name] = entry
        entry.setdefault("desirability_score", 50)
        entry.setdefault("first_impression_gap", "")
        entry.setdefault("shipped", [])
        entry.setdefault("planned", [])
        return entry

    for feat in shipped_features or []:
        if not isinstance(feat, dict):
            continue
        proj = str(feat.get("project") or "").strip()
        title = str(feat.get("title") or "").strip()
        if not proj or not title:
            continue
        entry = _ensure_proj(proj)
        proj_commits = (commits_by_project or {}).get(proj) or []
        commit_sha = str(proj_commits[-1].get("sha") or "") if proj_commits else ""
        entry["shipped"].append({
            "date": date_str,
            "title": title[:200],
            "how_to_use": str(feat.get("how_to_use") or "")[:300],
            "verification": str(feat.get("verification") or "")[:300],
            "commit": commit_sha,
        })
        entry["shipped"] = entry["shipped"][-30:]
        entry["last_built_at"] = now_iso
        shipped_count += 1
        updated_projects.add(proj)

    for item in next_roadmap_items or []:
        if not isinstance(item, dict):
            continue
        proj = str(item.get("project") or "").strip()
        title = str(item.get("title") or "").strip()
        if not proj or not title:
            continue
        entry = _ensure_proj(proj)
        existing_titles = {str(p.get("title") or "").lower() for p in entry["planned"] if isinstance(p, dict)}
        if title.lower() not in existing_titles:
            entry["planned"].append({
                "title": title[:200],
                "impact": str(item.get("impact") or "")[:240],
                "proposed_fix": str(item.get("proposed_fix") or "")[:300],
            })
            entry["planned"] = entry["planned"][-20:]
            planned_added += 1
            updated_projects.add(proj)

    if isinstance(usefulness_scores, dict):
        for proj, sc in usefulness_scores.items():
            if not isinstance(sc, dict):
                continue
            entry = _ensure_proj(str(proj))
            if "score" in sc:
                try:
                    entry["score"] = max(0, min(100, int(sc["score"])))
                except (TypeError, ValueError):
                    pass
            if "desirability_score" in sc:
                try:
                    entry["desirability_score"] = max(0, min(100, int(sc["desirability_score"])))
                except (TypeError, ValueError):
                    pass
            if sc.get("biggest_gap"):
                entry["biggest_gap"] = str(sc["biggest_gap"])[:300]
            if sc.get("first_impression_gap"):
                entry["first_impression_gap"] = str(sc["first_impression_gap"])[:300]
            if not entry.get("last_built_at"):
                entry["last_built_at"] = now_iso
            updated_projects.add(str(proj))

    save_roadmap(roadmap_path, rm)
    return {
        "shipped_count": shipped_count,
        "planned_added": planned_added,
        "projects_updated": len(updated_projects),
    }
