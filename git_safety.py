"""Git worktree snapshotting, delta-skip gating, and dirty-worktree-safe commit verification."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class RepoSnapshot:
    """Point-in-time state of a git repository prior to a routine run."""

    name: str
    path: str
    is_git: bool
    head_sha: str
    branch: str
    dirty_files: tuple[str, ...]
    untracked_files: tuple[str, ...]
    fingerprint: str


@dataclass
class RepoChanges:
    """Verified changes produced in a repository during a routine run."""

    name: str
    commits: list[dict[str, str]] = field(default_factory=list)
    new_dirty_files: list[str] = field(default_factory=list)
    preexisting_dirty_files: list[str] = field(default_factory=list)
    dirty_overlap_warning: list[str] = field(default_factory=list)


def _git(repo_path: Path, *args: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def _parse_porcelain(porcelain_output: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    dirty: list[str] = []
    untracked: list[str] = []
    for line in porcelain_output.splitlines():
        if len(line) < 4:
            continue
        code = line[:2]
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        if raw_path.startswith('"') and raw_path.endswith('"') and len(raw_path) >= 2:
            raw_path = raw_path[1:-1]
        if code == "??":
            untracked.append(raw_path)
        else:
            dirty.append(raw_path)
    return tuple(sorted(set(dirty))), tuple(sorted(set(untracked)))


def snapshot_repo(name: str, repo_path: Path) -> RepoSnapshot:
    """Capture git HEAD, branch, pre-existing dirty/untracked files, and a deterministic fingerprint."""
    if not (repo_path / ".git").exists():
        h = hashlib.sha256(f"non-git:{repo_path}".encode("utf-8")).hexdigest()[:16]
        return RepoSnapshot(
            name=name,
            path=str(repo_path),
            is_git=False,
            head_sha="",
            branch="",
            dirty_files=(),
            untracked_files=(),
            fingerprint=h,
        )

    head_res = _git(repo_path, "rev-parse", "HEAD")
    head_sha = head_res.stdout.strip() if head_res.returncode == 0 else ""

    branch_res = _git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""

    status_res = _git(repo_path, "status", "--porcelain=v1")
    porcelain = status_res.stdout if status_res.returncode == 0 else ""
    dirty_files, untracked_files = _parse_porcelain(porcelain)

    diff_res = _git(repo_path, "diff", "HEAD") if head_sha else _git(repo_path, "diff")
    diff_text = diff_res.stdout if diff_res.returncode == 0 else ""

    hasher = hashlib.sha256()
    hasher.update(head_sha.encode("utf-8", errors="replace"))
    hasher.update(b"\n--PORCELAIN--\n")
    hasher.update(porcelain.encode("utf-8", errors="replace"))
    hasher.update(b"\n--DIFF--\n")
    hasher.update(diff_text.encode("utf-8", errors="replace"))

    return RepoSnapshot(
        name=name,
        path=str(repo_path),
        is_git=True,
        head_sha=head_sha,
        branch=branch,
        dirty_files=dirty_files,
        untracked_files=untracked_files,
        fingerprint=hasher.hexdigest()[:20],
    )


def snapshot_all(projects: dict[str, Any]) -> dict[str, RepoSnapshot]:
    """Snapshot every configured repository."""
    return {name: snapshot_repo(name, spec.path) for name, spec in projects.items()}


def _commit_touched_files(repo_path: Path, commit_sha: str) -> set[str]:
    res = _git(repo_path, "diff-tree", "--no-commit-id", "--name-only", "-r", commit_sha)
    if res.returncode != 0:
        return set()
    return {line.strip() for line in res.stdout.splitlines() if line.strip()}


def _commit_shortstat(repo_path: Path, commit_sha: str) -> str:
    res = _git(repo_path, "show", "--shortstat", "--format=", commit_sha)
    if res.returncode != 0:
        return ""
    for line in res.stdout.splitlines():
        s = line.strip()
        if s:
            return s
    return ""


def _matches_preexisting(path: str, preexisting_set: set[str]) -> bool:
    if path in preexisting_set:
        return True
    return any(entry.endswith("/") and path.startswith(entry) for entry in preexisting_set)


def collect_run_changes(projects: dict[str, Any], before: dict[str, RepoSnapshot]) -> dict[str, RepoChanges]:
    """Compare post-run repo state against pre-run snapshots to attribute commits and detect WIP overlap."""
    changes: dict[str, RepoChanges] = {}
    for name, spec in projects.items():
        prev = before[name]
        cur = snapshot_repo(name, spec.path)
        item = RepoChanges(
            name=name,
            preexisting_dirty_files=sorted(set(prev.dirty_files) | set(prev.untracked_files)),
        )
        if not prev.is_git or not cur.is_git:
            changes[name] = item
            continue

        preexisting_set = set(prev.dirty_files) | set(prev.untracked_files)
        if prev.head_sha and cur.head_sha and prev.head_sha != cur.head_sha:
            log_res = _git(spec.path, "log", "--reverse", "--format=%H\x1f%h\x1f%s", f"{prev.head_sha}..{cur.head_sha}")
            if log_res.returncode == 0:
                for row in log_res.stdout.splitlines():
                    parts = row.split("\x1f", 2)
                    if len(parts) != 3:
                        continue
                    full_sha, short_sha, subject = parts
                    touched = _commit_touched_files(spec.path, full_sha)
                    overlap = sorted(p for p in touched if _matches_preexisting(p, preexisting_set))
                    if overlap:
                        item.dirty_overlap_warning.extend(overlap)
                    item.commits.append(
                        {
                            "sha": short_sha,
                            "subject": subject,
                            "shortstat": _commit_shortstat(spec.path, full_sha),
                        }
                    )

        current_dirty = set(cur.dirty_files) | set(cur.untracked_files)
        item.new_dirty_files = sorted(p for p in current_dirty if not _matches_preexisting(p, preexisting_set))
        item.dirty_overlap_warning = sorted(set(item.dirty_overlap_warning))
        changes[name] = item
    return changes


def should_skip_repo_delta(
    repo_name: str,
    pass_key: str,
    current_fp: str,
    fingerprints_db: dict[str, Any],
    *,
    phase1_ok: bool,
    max_skip_days: int = 7,
    now: dt.datetime | None = None,
) -> tuple[bool, str]:
    """Determine if a repository can skip Phase 2 LLM triage based on unchanged fingerprint and clean age."""
    if not phase1_ok:
        return False, "Phase 1 deterministic checks reported failures or new alerts"

    entry = fingerprints_db.get(pass_key, {}).get(repo_name)
    if not isinstance(entry, dict):
        return False, "no prior clean baseline recorded"

    if entry.get("fingerprint") != current_fp:
        return False, "repository state changed since last clean run"

    if not entry.get("clean", False):
        return False, "previous run was not clean"

    last_ts_raw = str(entry.get("checked_at") or "").strip()
    if not last_ts_raw:
        return False, "missing previous check timestamp"

    try:
        last_ts = dt.datetime.fromisoformat(last_ts_raw)
    except ValueError:
        return False, "invalid previous check timestamp"

    ref_now = now or dt.datetime.now(dt.timezone.utc)
    if last_ts.tzinfo is None:
        last_ts = last_ts.replace(tzinfo=dt.timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=dt.timezone.utc)

    age_days = (ref_now - last_ts).total_seconds() / 86400.0
    if age_days >= max_skip_days:
        return False, f"clean baseline expired ({age_days:.1f}d >= {max_skip_days}d)"

    return True, f"unchanged & clean ({age_days:.1f}d ago)"


@dataclass(frozen=True)
class GitSyncStatus:
    """Repository working-tree and upstream publish status for daily git-sync."""

    name: str
    path: str
    is_git: bool
    branch: str
    detached: bool
    remotes: tuple[str, ...]
    upstream: str
    ahead: int
    behind: int
    dirty_files: tuple[str, ...]
    untracked_files: tuple[str, ...]
    unpushed_commits: tuple[dict[str, str], ...]
    diff_stat: str
    needs_action: bool
    diverged: bool
    fetch_error: str = ""


def _parse_commit_log(output: str) -> tuple[dict[str, str], ...]:
    commits: list[dict[str, str]] = []
    for row in output.splitlines():
        parts = row.split("\x1f", 1)
        if len(parts) != 2:
            continue
        commits.append({"sha": parts[0].strip(), "subject": parts[1].strip()})
    return tuple(commits)


def inspect_repo_git_sync(name: str, repo_path: Path, *, fetch: bool = False) -> GitSyncStatus:
    """Inspect uncommitted changes and unpushed/diverged commits for a repository."""
    if not (repo_path / ".git").exists():
        return GitSyncStatus(
            name=name,
            path=str(repo_path),
            is_git=False,
            branch="",
            detached=False,
            remotes=(),
            upstream="",
            ahead=0,
            behind=0,
            dirty_files=(),
            untracked_files=(),
            unpushed_commits=(),
            diff_stat="",
            needs_action=False,
            diverged=False,
        )

    rem_res = _git(repo_path, "remote")
    remotes = tuple(r.strip() for r in rem_res.stdout.splitlines() if r.strip()) if rem_res.returncode == 0 else ()

    fetch_error = ""
    if fetch and remotes:
        try:
            f_res = _git(repo_path, "fetch", "--prune", "--quiet", timeout=20)
            if f_res.returncode != 0:
                fetch_error = (f_res.stderr or f_res.stdout or f"git fetch exited {f_res.returncode}").strip()[:200]
        except subprocess.TimeoutExpired:
            fetch_error = "git fetch timed out (20s)"

    head_res = _git(repo_path, "rev-parse", "HEAD")
    has_head = head_res.returncode == 0 and bool(head_res.stdout.strip())

    branch_res = _git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    detached = branch == "HEAD" or not branch

    up_res = _git(repo_path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    upstream = up_res.stdout.strip() if up_res.returncode == 0 else ""

    status_res = _git(repo_path, "status", "--porcelain=v1")
    porcelain = status_res.stdout if status_res.returncode == 0 else ""
    dirty_files, untracked_files = _parse_porcelain(porcelain)

    ahead = 0
    behind = 0
    unpushed_commits: tuple[dict[str, str], ...] = ()

    if has_head and upstream:
        ab_res = _git(repo_path, "rev-list", "--left-right", "--count", "@{u}...HEAD")
        if ab_res.returncode == 0:
            parts = ab_res.stdout.strip().split()
            if len(parts) == 2:
                try:
                    behind = int(parts[0])
                    ahead = int(parts[1])
                except ValueError:
                    behind, ahead = 0, 0
        if ahead > 0:
            log_res = _git(repo_path, "log", "--reverse", "--format=%h\x1f%s", "@{u}..HEAD", "-n", "20")
            if log_res.returncode == 0:
                unpushed_commits = _parse_commit_log(log_res.stdout)
    elif has_head and remotes and not detached:
        cnt_res = _git(repo_path, "rev-list", "--count", "HEAD")
        if cnt_res.returncode == 0:
            try:
                ahead = int(cnt_res.stdout.strip())
            except ValueError:
                ahead = 0
        if ahead > 0:
            log_res = _git(repo_path, "log", "--reverse", "--format=%h\x1f%s", "-n", "10")
            if log_res.returncode == 0:
                unpushed_commits = _parse_commit_log(log_res.stdout)

    diff_stat = ""
    if dirty_files:
        stat_parts: list[str] = []
        d_res = _git(repo_path, "diff", "--stat", "HEAD") if has_head else _git(repo_path, "diff", "--stat")
        if d_res.returncode == 0 and d_res.stdout.strip():
            stat_parts.append(d_res.stdout.strip())
        c_res = _git(repo_path, "diff", "--cached", "--stat")
        if c_res.returncode == 0 and c_res.stdout.strip() and not has_head:
            stat_parts.append(c_res.stdout.strip())
        diff_stat = "\n".join(stat_parts)[:1500]

    diverged = behind > 0 and ahead > 0
    needs_action = bool(dirty_files or untracked_files or ahead > 0 or (remotes and not upstream and not detached))

    return GitSyncStatus(
        name=name,
        path=str(repo_path),
        is_git=True,
        branch=branch,
        detached=detached,
        remotes=remotes,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        dirty_files=dirty_files,
        untracked_files=untracked_files,
        unpushed_commits=unpushed_commits,
        diff_stat=diff_stat,
        needs_action=needs_action,
        diverged=diverged,
        fetch_error=fetch_error,
    )


def inspect_all_git_sync(projects: dict[str, Any], *, fetch: bool = False) -> dict[str, GitSyncStatus]:
    """Inspect git-sync status across all configured repositories."""
    return {name: inspect_repo_git_sync(name, spec.path, fetch=fetch) for name, spec in projects.items()}


def safe_auto_push(repo_path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Safely push ahead commits on a non-diverged, non-detached branch without force-pushing."""
    st = inspect_repo_git_sync(repo_path.name, repo_path, fetch=True)
    if not st.is_git:
        return {"pushed": False, "reason": "not a git repository"}
    if st.detached or not st.branch:
        return {"pushed": False, "reason": "detached HEAD"}
    if not st.remotes:
        return {"pushed": False, "reason": "no git remotes configured"}
    if st.diverged or st.behind > 0:
        return {"pushed": False, "reason": f"branch diverged/behind (ahead={st.ahead}, behind={st.behind})"}
    if st.ahead <= 0:
        return {"pushed": False, "reason": "nothing ahead to push"}

    if dry_run:
        return {
            "pushed": False,
            "dry_run": True,
            "would_push": True,
            "branch": st.branch,
            "ahead": st.ahead,
        }

    if st.upstream:
        args = ("push",)
    else:
        remote = "origin" if "origin" in st.remotes else st.remotes[0]
        args = ("push", "-u", remote, st.branch)

    try:
        res = _git(repo_path, *args, timeout=30)
    except subprocess.TimeoutExpired:
        return {"pushed": False, "branch": st.branch, "ahead": st.ahead, "error": "git push timed out (30s)"}

    if res.returncode == 0:
        return {"pushed": True, "branch": st.branch, "ahead": st.ahead, "error": ""}
    err = (res.stderr or res.stdout or f"git push exited {res.returncode}").strip()[:240]
    return {"pushed": False, "branch": st.branch, "ahead": st.ahead, "error": err}
