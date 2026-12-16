"""Deterministic real-world E2E, CLI DX, browser Playwright, and static scanner probes."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from config import SCRIPTS_DIR, ProjectSpec, get_active_projects, get_git_sync_projects, get_scanners


def find_free_port() -> int:
    """Bind an ephemeral localhost TCP port and return its port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def stop_process_group(proc: subprocess.Popen[Any] | None) -> None:
    """Terminate an entire process group cleanly without leaving orphan children."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            os.killpg(pgid, signal.SIGKILL)
            proc.wait(timeout=5)
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    timeout: int = 180,
    env: dict[str, str] | None = None,
    max_stdout: int = 200_000,
) -> dict[str, Any]:
    """Run a subprocess in its own session with strict timeout and bounded output capture."""
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    start = time.monotonic()
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=merged_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        stdout, stderr = proc.communicate(timeout=timeout)
        elapsed = round(time.monotonic() - start, 2)
        return {
            "returncode": proc.returncode,
            "stdout": stdout[-max_stdout:],
            "stderr": stderr[-8000:],
            "elapsed_s": elapsed,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        stop_process_group(proc)
        elapsed = round(time.monotonic() - start, 2)
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": f"Command timed out after {timeout}s: {' '.join(cmd)}",
            "elapsed_s": elapsed,
            "timed_out": True,
        }
    except OSError as exc:
        elapsed = round(time.monotonic() - start, 2)
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": f"Failed to launch {' '.join(cmd)}: {exc}",
            "elapsed_s": elapsed,
            "timed_out": False,
        }


def wait_http_ready(url: str, timeout: float = 45.0, proc: subprocess.Popen[Any] | None = None) -> bool:
    """Poll an HTTP endpoint until it responds (any HTTP status < 500) or timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return True
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def _check_result(name: str, ok: bool, detail: str = "") -> dict[str, Any]:
    return {"name": name, "passed": bool(ok), "detail": detail[:240]}


def _collect_browser_notes(project_label: str, checks_list: list[dict[str, Any]], notes: list[str], screenshots: list[str]) -> None:
    """Extract actionable UI, console, page, network, and a11y warnings from browser probe checks."""
    for chk in checks_list:
        shot = chk.get("screenshot")
        if shot and Path(shot).is_file():
            screenshots.append(shot)
        label = f"{project_label} {chk.get('route', '')} ({chk.get('viewport', '')})".replace("  ", " ").strip()
        if chk.get("navError"):
            notes.append(f"{label} navError: {chk['navError'][:120]}")
        for err in (chk.get("pageErrors") or [])[:2]:
            notes.append(f"{label} pageError: {err[:120]}")
        for err in (chk.get("consoleErrors") or [])[:2]:
            notes.append(f"{label} consoleError: {err[:120]}")
        for req in (chk.get("failedRequests") or [])[:2]:
            notes.append(f"{label} failedReq: {req[:120]}")
        dom = chk.get("dom") or {}
        if dom.get("overflowPx", 0) > 2:
            notes.append(f"{label} horizontal overflow {dom['overflowPx']}px")
        if dom.get("unnamedButtons", 0) > 0:
            notes.append(f"{label} has {dom['unnamedButtons']} unnamed button(s)")
        if dom.get("unlabeledInputs", 0) > 0:
            notes.append(f"{label} has {dom['unlabeledInputs']} unlabeled input(s)")
        if dom.get("missingAlt", 0) > 0:
            notes.append(f"{label} has {dom['missingAlt']} img(s) missing alt")
        if dom.get("mainCount", 1) == 0:
            notes.append(f"{label} missing <main> landmark")


def _run_web_probe(
    name: str,
    repo_path: Path,
    web_probe: dict[str, Any],
    screenshots_dir: Path,
    persona_mode: str,
    checks: list[dict[str, Any]],
    notes: list[str],
    screenshots: list[str],
) -> None:
    """Boot an ephemeral web server using configured dev_cmd and run Playwright browser probe."""
    raw_cmd = web_probe.get("dev_cmd")
    if not isinstance(raw_cmd, list) or not raw_cmd:
        return

    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    cmd = [str(part).replace("{port}", str(port)) for part in raw_cmd]
    ready_path = str(web_probe.get("ready_path") or "/")
    routes = web_probe.get("routes") or ["/"]
    routes_str = ",".join(str(r) for r in routes) if isinstance(routes, list) else str(routes)
    api_endpoints = web_probe.get("api_endpoints") or []
    api_str = ",".join(str(e) for e in api_endpoints) if isinstance(api_endpoints, list) else str(api_endpoints)

    server_proc: subprocess.Popen[str] | None = None
    try:
        server_proc = subprocess.Popen(
            cmd,
            cwd=str(repo_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        ready = wait_http_ready(f"{base_url}{ready_path}", timeout=45.0, proc=server_proc)
        checks.append(_check_result("web-server-boot", ready, f"port={port}"))
        if not ready:
            checks.append(_check_result("persona-browser-probe", False, "skipped: server failed to boot"))
            return

        py_probe = SCRIPTS_DIR / "persona_web_probe.py"
        probe_cmd = [
            sys.executable,
            str(py_probe),
            "--base-url",
            base_url,
            "--routes",
            routes_str,
            "--out-dir",
            str(screenshots_dir),
            "--prefix",
            name,
            "--persona-mode",
            persona_mode,
        ]
        if api_str:
            probe_cmd.extend(["--api-endpoints", api_str])

        probe_res = run_cmd(probe_cmd, cwd=repo_path, timeout=120)
        probe_ok = probe_res["returncode"] == 0
        probe_detail = probe_res["stderr"] or ""
        try:
            parsed = json.loads(probe_res["stdout"])
            s = parsed.get("summary", {})
            probe_detail = (
                f"{s.get('passed', 0)}/{s.get('totalChecks', 0)} ok, "
                f"overflow={s.get('overflows', 0)}, a11yWarn={s.get('a11yWarnings', 0)}"
            )
            _collect_browser_notes(name, parsed.get("uiChecks", []), notes, screenshots)
        except json.JSONDecodeError:
            probe_ok = False
        checks.append(_check_result("persona-browser-probe", probe_ok, probe_detail))
    finally:
        stop_process_group(server_proc)


def probe_generic_repo(
    name: str,
    repo_path: Path,
    *,
    spec: ProjectSpec | None = None,
    screenshots_dir: Path | None = None,
    persona_mode: str = "default",
) -> dict[str, Any]:
    """Generic E2E/health probe for configured and auto-discovered repositories."""
    checks: list[dict[str, Any]] = []
    notes: list[str] = []
    screenshots: list[str] = []
    if not repo_path.is_dir():
        return {
            "project": name,
            "ok": False,
            "passed": 0,
            "total": 1,
            "checks": [_check_result("repo-exists", False, f"missing dir: {repo_path}")],
            "notes": [f"[{name}] directory missing: {repo_path}"],
            "screenshots": [],
        }

    checks.append(_check_result("repo-exists", True, str(repo_path)))
    qt = run_quick_repo_tests(name, repo_path, spec=spec)
    checks.append(_check_result("quick-tests", bool(qt.get("ok")), str(qt.get("detail") or "")))
    if not qt.get("ok"):
        notes.append(f"[{name}] quick tests failed: {qt.get('detail', '')}")

    if spec and spec.web_probe and screenshots_dir is not None:
        _run_web_probe(name, repo_path, spec.web_probe, screenshots_dir, persona_mode, checks, notes, screenshots)

    passed = sum(1 for c in checks if c["passed"])
    return {
        "project": name,
        "ok": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:10],
        "screenshots": screenshots,
    }


def run_all_e2e_probes(
    projects_subset: list[str] | None,
    screenshots_dir: Path,
    persona_mode: str = "default",
) -> dict[str, dict[str, Any]]:
    """Execute real-world E2E probes sequentially across requested active projects."""
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    active = get_active_projects(include_routine_runner=False, auto_discover=True)
    selected = projects_subset or list(active.keys())
    results: dict[str, dict[str, Any]] = {}
    for name in selected:
        spec = active.get(name)
        if spec is None:
            continue
        try:
            results[name] = probe_generic_repo(
                name,
                spec.path,
                spec=spec,
                screenshots_dir=screenshots_dir,
                persona_mode=persona_mode,
            )
        except Exception as exc:
            results[name] = {
                "project": name,
                "ok": False,
                "passed": 0,
                "total": 1,
                "checks": [_check_result("probe-exception", False, str(exc)[:200])],
                "notes": [f"[{name}] probe raised exception: {exc}"],
                "screenshots": [],
            }
    return results


def run_static_scanner(pass_key: str, project_name: str, project_path: Path) -> dict[str, Any]:
    """Run optional external static scanner for audit, perf, or legal passes."""
    scanner = get_scanners().get(pass_key)
    if scanner is None or not scanner.is_file():
        return {"ok": True, "skipped": True, "reason": f"no external {pass_key} scanner configured"}

    cmd = [sys.executable, str(scanner), str(project_path)]
    if pass_key == "audit":
        has_tools = any(shutil.which(t) for t in ("semgrep", "gitleaks", "osv-scanner"))
        if not has_tools:
            cmd.append("--no-tools")

    res = run_cmd(cmd, cwd=scanner.parent.parent, timeout=180)
    if res["returncode"] != 0:
        return {"ok": False, "error": (res["stderr"] or res["stdout"])[-300:]}

    lines = [l.strip() for l in res["stdout"].splitlines() if l.strip()]
    facts_path = Path(lines[-1]) if lines else Path()
    if not facts_path.is_file():
        return {"ok": False, "error": f"facts.json path not produced: {res['stdout'][-200:]}"}

    try:
        facts = json.loads(facts_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"Failed to parse facts.json: {exc}"}

    leads_path = facts_path.with_name("leads.txt")
    leads_preview = ""
    if leads_path.is_file():
        leads_preview = "\n".join(leads_path.read_text(encoding="utf-8", errors="replace").splitlines()[:22])

    if pass_key == "audit":
        shape = facts.get("shape") or {}
        sec = facts.get("security") or {}
        dead = shape.get("dead") if isinstance(shape.get("dead"), dict) else {}
        tests = facts.get("tests") or {}
        sec_findings = sec.get("findings") or []
        if not leads_preview:
            preview_lines = []
            for sf in sec_findings[:8]:
                preview_lines.append(
                    f"[sec:{sf.get('severity', '?')}] {sf.get('rule', '?')} @ {sf.get('file', '?')}:{sf.get('line', '?')}"
                )
            for u in (tests.get("untested_largest") or [])[:5]:
                preview_lines.append(f"[untested] {u.get('file', '?')} ({u.get('lines', '?')} lines)")
            leads_preview = "\n".join(preview_lines)
        return {
            "ok": True,
            "facts_path": str(facts_path),
            "grade": shape.get("grade_hint"),
            "grades": shape.get("grades"),
            "sec_count": len(sec_findings),
            "dead_files": len(dead.get("unimported_files") or []),
            "unused_exports": dead.get("unused_export_count", 0),
            "tests": {
                "tested": tests.get("modules_tested"),
                "total": tests.get("modules_total"),
            },
            "leads_preview": leads_preview,
        }

    if pass_key == "perf":
        inv = facts.get("inventory") or {}
        cmds = facts.get("commands") or {}
        tools = cmds.get("tools") or {}
        leads = facts.get("leads") or []
        return {
            "ok": True,
            "facts_path": str(facts_path),
            "files": inv.get("files", 0),
            "lines": inv.get("code_lines", 0),
            "leads_count": len(leads),
            "lead_note": facts.get("lead_note", ""),
            "missing_tools": sorted(k for k, v in tools.items() if not v),
            "hot_files": [h.get("path") for h in (inv.get("hot_files") or [])[:5]],
            "leads_preview": leads_preview,
        }

    hits = facts.get("code_hits", [])
    high_count = sum(1 for h in hits if h.get("sev") == "high")
    med_count = sum(1 for h in hits if h.get("sev") == "med")
    return {
        "ok": True,
        "facts_path": str(facts_path),
        "project_files": facts.get("project_files", {}),
        "manifests": facts.get("manifests", {}),
        "dep_risks_count": len(facts.get("dependency_license_risks", [])),
        "high_count": high_count,
        "med_count": med_count,
        "leads_preview": leads_preview,
    }


def run_quick_repo_tests(
    project_name: str,
    project_path: Path | None = None,
    *,
    spec: ProjectSpec | None = None,
) -> dict[str, Any]:
    """Run fast, non-destructive verification tests for a single repository."""
    resolved_spec = spec
    if project_path is not None:
        root = project_path
    else:
        resolved_spec = resolved_spec or get_git_sync_projects().get(project_name)
        if resolved_spec is None:
            return {"ok": True, "detail": "no configured tests"}
        root = resolved_spec.path
    if not root.is_dir():
        return {"ok": False, "detail": f"project path missing: {root}"}

    if resolved_spec and resolved_spec.test_cmd:
        res = run_cmd(list(resolved_spec.test_cmd), cwd=root, timeout=180)
    elif (root / ".venv" / "bin" / "pytest").is_file() and (root / "tests").is_dir():
        res = run_cmd([str(root / ".venv" / "bin" / "pytest"), "-q"], cwd=root, timeout=120)
    elif shutil.which("pytest") and (root / "tests").is_dir():
        res = run_cmd(["pytest", "-q"], cwd=root, timeout=120)
    elif (root / "tests").is_dir() and any((root / "tests").glob("test_*.py")):
        res = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=root, timeout=120)
    elif (root / "scripts").is_dir() and any((root / "scripts").glob("test_*.py")):
        res = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"], cwd=root, timeout=120)
    elif (root / "Cargo.toml").is_file():
        res = run_cmd(["cargo", "test", "--quiet"], cwd=root, timeout=180)
    elif (root / "go.mod").is_file() and shutil.which("go"):
        res = run_cmd(["go", "test", "./..."], cwd=root, timeout=180)
    elif (root / "package.json").is_file():
        try:
            pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pkg = {}
        scripts = pkg.get("scripts") if isinstance(pkg, dict) else {}
        if isinstance(scripts, dict) and "test" in scripts:
            runner_bin = "bun" if shutil.which("bun") else "npm"
            cmd = [runner_bin, "run", "test"] if runner_bin == "bun" else [runner_bin, "test"]
            res = run_cmd(cmd, cwd=root, timeout=180, env={"NODE_ENV": "test"})
        else:
            return {"ok": True, "detail": "no test script in package.json"}
    else:
        return {"ok": True, "detail": "no test suite detected"}

    tail = (res["stdout"] + "\n" + res["stderr"]).strip().splitlines()
    return {"ok": res["returncode"] == 0, "detail": tail[-1] if tail else f"rc={res['returncode']}"}
