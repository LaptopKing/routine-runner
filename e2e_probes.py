"""Deterministic real-world E2E, CLI DX, browser Playwright, and static scanner probes."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from config import PRIORITY_PROJECTS, SCANNERS, SCRIPTS_DIR, get_git_sync_projects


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


def _http_get_json(url: str, timeout: float = 5.0) -> tuple[int, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return 0, str(exc)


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
        cq = chk.get("contentQuality") or {}
        for de in (cq.get("deadEnds") or [])[:2]:
            notes.append(f"{label} dead-end copy: {de}")
        for rg in (cq.get("repeatedGroups") or [])[:2]:
            notes.append(f"{label} repeated group title: {rg}")
        for ds in (cq.get("duplicateStories") or [])[:2]:
            notes.append(f"{label} duplicate story title: {ds}")


def probe_getmynews(screenshots_dir: Path, persona_mode: str = "default") -> dict[str, Any]:
    """Run GetMyNews typecheck, unit tests, ephemeral Next.js server, Playwright E2E, and persona web audit."""
    root = PRIORITY_PROJECTS["getmynews"].path
    checks: list[dict[str, Any]] = []
    notes: list[str] = []
    screenshots: list[str] = []

    tc = run_cmd(["bun", "run", "typecheck"], cwd=root, timeout=120)
    checks.append(_check_result("typecheck", tc["returncode"] == 0, tc["stderr"] or tc["stdout"][-200:]))

    ut = run_cmd(["bun", "run", "test"], cwd=root, timeout=180, env={"NODE_ENV": "test"})
    ut_tail = "\n".join((ut["stdout"] + "\n" + ut["stderr"]).strip().splitlines()[-8:])
    checks.append(_check_result("unit-tests", ut["returncode"] == 0, ut_tail))
    if ut["returncode"] != 0:
        notes.append(f"bun unit tests failed: {ut_tail.splitlines()[-1] if ut_tail else 'non-zero exit'}")

    port = find_free_port()
    base_url = f"http://localhost:{port}"
    server_proc: subprocess.Popen[str] | None = None
    try:
        server_proc = subprocess.Popen(
            ["bunx", "next", "dev", "-H", "127.0.0.1", "-p", str(port)],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        ready = wait_http_ready(f"{base_url}/", timeout=50.0, proc=server_proc)
        checks.append(_check_result("next-dev-boot", ready, f"port={port}"))
        if ready:
            pw_env = {"TEST_BASE_URL": base_url, "CI": "1"}
            pw = run_cmd(
                [
                    str(root / "node_modules" / ".bin" / "playwright"),
                    "test",
                    "tests/e2e/canonical-briefing.spec.ts",
                    "tests/e2e/sources-rss-flow.spec.ts",
                    "--project=desktop",
                    "--project=mobile",
                    "--reporter=json",
                ],
                cwd=root,
                timeout=180,
                env=pw_env,
            )
            pw_detail = ""
            try:
                pw_json = json.loads(pw["stdout"])
                stats = pw_json.get("stats", {})
                pw_detail = f"expected={stats.get('expected', 0)} unexpected={stats.get('unexpected', 0)} skipped={stats.get('skipped', 0)}"
            except Exception:
                pw_detail = (pw["stderr"] or pw["stdout"])[-200:]
            checks.append(_check_result("playwright-e2e", pw["returncode"] == 0, pw_detail))

            probe_res = run_cmd(
                [
                    "node",
                    str(SCRIPTS_DIR / "persona_web_probe.mjs"),
                    "--base-url",
                    base_url,
                    "--routes",
                    "/,/today,/workbench,/channels,/not-found",
                    "--out-dir",
                    str(screenshots_dir),
                    "--persona-mode",
                    persona_mode,
                    "--prefix",
                    "getmynews",
                ],
                cwd=root,
                timeout=150,
            )
            probe_ok = probe_res["returncode"] == 0
            probe_detail = probe_res["stderr"] or ""
            cold_stranger: dict[str, Any] = {}
            try:
                parsed = json.loads(probe_res["stdout"])
                s = parsed.get("summary", {})
                probe_detail = (
                    f"{s.get('passed', 0)}/{s.get('totalChecks', 0)} ok, "
                    f"consoleErr={s.get('consoleErrors', 0)}, pageErr={s.get('pageErrors', 0)}, "
                    f"overflow={s.get('overflows', 0)}, a11yWarn={s.get('a11yWarnings', 0)}"
                )
                _collect_browser_notes("getmynews", parsed.get("checks", []), notes, screenshots)
                cold_stranger = parsed.get("coldStranger") or {}
                if isinstance(cold_stranger, dict) and cold_stranger:
                    for shot in cold_stranger.get("screenshots") or []:
                        if shot and Path(shot).is_file():
                            screenshots.append(shot)
                    leaks = cold_stranger.get("defaultLeaks") or []
                    checks.append(
                        _check_result(
                            "cold-stranger-default-leak",
                            len(leaks) == 0,
                            "; ".join(leaks[:3]) if leaks else "no leaked defaults",
                        )
                    )
                    for leak in leaks[:3]:
                        notes.append(f"getmynews COLD-LEAK: {leak}")
                    ttfc_ms = int(cold_stranger.get("ttfcMs") or 0)
                    stuck = bool(cold_stranger.get("stuckSpinner"))
                    checks.append(
                        _check_result(
                            "cold-stranger-latency-ux",
                            not stuck and ttfc_ms <= 5000,
                            f"ttfcMs={ttfc_ms} stuckSpinner={stuck}",
                        )
                    )
                    if stuck:
                        notes.append(f"getmynews cold Start Reading stuck on loading spinner after {ttfc_ms}ms")
                    elif ttfc_ms > 3000:
                        notes.append(f"getmynews cold Start Reading slow TTFC ({ttfc_ms}ms)")
                    for cq in (cold_stranger.get("contentQualityIssues") or [])[:3]:
                        notes.append(f"getmynews cold content: {cq}")
            except json.JSONDecodeError:
                probe_ok = False
            checks.append(_check_result("persona-browser-probe", probe_ok, probe_detail))
        else:
            checks.append(_check_result("playwright-e2e", False, "skipped: next dev failed to boot"))
            checks.append(_check_result("persona-browser-probe", False, "skipped: next dev failed to boot"))
            cold_stranger = {}
    finally:
        stop_process_group(server_proc)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "getmynews",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:10],
        "screenshots": screenshots,
        "cold_stranger": cold_stranger,
    }


def probe_cephalo(screenshots_dir: Path, persona_mode: str = "default") -> dict[str, Any]:
    """Run Cephalo safe pytest suite, real CLI DX checks, Rust daemon health check, and DeepWiki UI probe."""
    root = PRIORITY_PROJECTS["cephalo"].path
    py = str(root / ".venv" / "bin" / "python")
    pytest_bin = str(root / ".venv" / "bin" / "pytest")
    checks: list[dict[str, Any]] = []
    notes: list[str] = []
    screenshots: list[str] = []

    pt = run_cmd(
        [
            pytest_bin,
            "-q",
            "tests/test_mcp_server.py",
            "tests/test_token_efficiency.py",
            "tests/test_memory_cleaner.py",
            "tests/test_multilingual_quarantine.py",
            "tests/test_preference_reconciler.py",
            "tests/test_script_anything.py",
            "tests/test_installer_updater_releases.py",
            "tests/test_migration.py",
            "tests/test_tsetlin_gatekeeper.py",
            "tests/test_memos_improvements.py",
        ],
        cwd=root,
        timeout=180,
    )
    pt_tail = (pt["stdout"] or pt["stderr"]).strip().splitlines()
    checks.append(_check_result("pytest-core", pt["returncode"] == 0, pt_tail[-1] if pt_tail else ""))

    help_res = run_cmd([py, "-m", "cephalo.cli", "--help"], cwd=root, timeout=30)
    checks.append(_check_result("cli-help", help_res["returncode"] == 0 and "usage:" in help_res["stdout"].lower()))

    search_res = run_cmd([py, "-m", "cephalo.cli", "search", "quadrel", "--json"], cwd=root, timeout=45)
    search_json_ok = False
    if search_res["returncode"] == 0:
        try:
            payload = json.loads(search_res["stdout"])
            search_json_ok = isinstance(payload, dict) and "results" in payload
        except json.JSONDecodeError:
            search_json_ok = False
    checks.append(_check_result("cli-search-json", search_json_ok, "strict stdout JSON" if search_json_ok else search_res["stderr"][:140]))

    bad_res = run_cmd([py, "-m", "cephalo.cli", "__nonexistent_subcommand__"], cwd=root, timeout=20)
    bad_clean = bad_res["returncode"] != 0 and "Traceback (most recent call last)" not in bad_res["stderr"]
    checks.append(_check_result("cli-invalid-cmd-dx", bad_clean, f"rc={bad_res['returncode']}"))

    h_code, h_body = _http_get_json("http://127.0.0.1:7434/health", timeout=4.0)
    daemon_ok = h_code == 200 and isinstance(h_body, dict)
    checks.append(_check_result("rust-daemon-health", daemon_ok, f"http={h_code}"))

    port = find_free_port()
    wiki_proc: subprocess.Popen[str] | None = None
    try:
        wiki_proc = subprocess.Popen(
            [py, "-m", "cephalo.cli", "wiki", "serve", "--no-open", "--port", str(port)],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        ready = wait_http_ready(f"{base_url}/", timeout=20.0, proc=wiki_proc)
        checks.append(_check_result("wiki-serve-boot", ready, f"port={port}"))
        if ready:
            wp = run_cmd(
                [
                    py,
                    str(SCRIPTS_DIR / "persona_web_probe.py"),
                    "--base-url",
                    base_url,
                    "--out-dir",
                    str(screenshots_dir),
                    "--prefix",
                    "cephalo_wiki",
                    "--persona-mode",
                    persona_mode,
                    "--cephalo-api-test",
                ],
                cwd=root,
                timeout=60,
            )
            wp_ok = wp["returncode"] == 0
            wp_detail = wp["stderr"] or ""
            try:
                parsed = json.loads(wp["stdout"])
                s = parsed.get("summary", {})
                wp_detail = (
                    f"{s.get('passed', 0)}/{s.get('totalChecks', 0)} ok, "
                    f"overflow={s.get('overflows', 0)}, a11yWarn={s.get('a11yWarnings', 0)}"
                )
                _collect_browser_notes("cephalo wiki", parsed.get("uiChecks", []), notes, screenshots)
                for leak in (parsed.get("defaultLeaks") or [])[:2]:
                    notes.append(f"cephalo wiki default-leak: {leak}")
                for cq in (parsed.get("contentQualityIssues") or [])[:2]:
                    notes.append(f"cephalo wiki quality: {cq}")
            except json.JSONDecodeError:
                wp_ok = False
            checks.append(_check_result("wiki-browser-api-probe", wp_ok, wp_detail))
        else:
            checks.append(_check_result("wiki-browser-api-probe", False, "skipped: wiki server failed to boot"))
    finally:
        stop_process_group(wiki_proc)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "cephalo",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": screenshots,
    }


def probe_quadrel(screenshots_dir: Path, persona_mode: str = "default") -> dict[str, Any]:
    """Run Quadrel unittest suite, CLI DX checks, and ephemeral landing UI + API probe."""
    root = PRIORITY_PROJECTS["quadrel"].path
    q_py = str(root / ".venv" / "bin" / "python")
    cephalo_py = str(PRIORITY_PROJECTS["cephalo"].path / ".venv" / "bin" / "python")
    checks: list[dict[str, Any]] = []
    notes: list[str] = []
    screenshots: list[str] = []

    ut = run_cmd([q_py, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=root, timeout=180)
    ut_tail = (ut["stderr"] or ut["stdout"]).strip().splitlines()
    checks.append(_check_result("unittest-suite", ut["returncode"] == 0, ut_tail[-1] if ut_tail else ""))

    help_res = run_cmd([q_py, "quadrel.py", "--help"], cwd=root, timeout=30)
    checks.append(_check_result("cli-help", help_res["returncode"] == 0))

    ch_res = run_cmd([q_py, "quadrel.py", "channel", "list"], cwd=root, timeout=30)
    checks.append(_check_result("cli-channel-list", ch_res["returncode"] == 0))

    art_res = run_cmd([q_py, "quadrel.py", "art", "catalog"], cwd=root, timeout=30)
    checks.append(_check_result("cli-art-catalog", art_res["returncode"] == 0))

    bad_res = run_cmd([q_py, "quadrel.py", "__invalid_cmd__"], cwd=root, timeout=20)
    bad_clean = bad_res["returncode"] != 0 and "Traceback (most recent call last)" not in bad_res["stderr"]
    checks.append(_check_result("cli-invalid-cmd-dx", bad_clean, f"rc={bad_res['returncode']}"))

    tmp_dir = Path(tempfile.mkdtemp(prefix="quadrel_probe_"))
    tmp_store = tmp_dir / "suggestions.jsonl"
    port = find_free_port()
    srv_proc: subprocess.Popen[str] | None = None
    try:
        srv_code = (
            "from pathlib import Path\n"
            "from src.landing_server import serve_landing\n"
            f"serve_landing('127.0.0.1', {port}, landing_dir=Path('landing'), store_path=Path({str(tmp_store)!r}))\n"
        )
        srv_proc = subprocess.Popen(
            [q_py, "-u", "-c", srv_code],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        ready = wait_http_ready(f"{base_url}/", timeout=15.0, proc=srv_proc)
        checks.append(_check_result("landing-server-boot", ready, f"port={port}"))
        if ready:
            lp = run_cmd(
                [
                    cephalo_py,
                    str(SCRIPTS_DIR / "persona_web_probe.py"),
                    "--base-url",
                    base_url,
                    "--out-dir",
                    str(screenshots_dir),
                    "--prefix",
                    "quadrel_landing",
                    "--persona-mode",
                    persona_mode,
                    "--quadrel-api-test",
                    "--quadrel-store-path",
                    str(tmp_store),
                ],
                cwd=root,
                timeout=60,
            )
            lp_ok = lp["returncode"] == 0
            lp_detail = lp["stderr"] or ""
            try:
                parsed = json.loads(lp["stdout"])
                s = parsed.get("summary", {})
                lp_detail = (
                    f"{s.get('passed', 0)}/{s.get('totalChecks', 0)} ok, "
                    f"overflow={s.get('overflows', 0)}, a11yWarn={s.get('a11yWarnings', 0)}"
                )
                _collect_browser_notes("quadrel landing", parsed.get("uiChecks", []), notes, screenshots)
                for leak in (parsed.get("defaultLeaks") or [])[:2]:
                    notes.append(f"quadrel landing default-leak: {leak}")
                for cq in (parsed.get("contentQualityIssues") or [])[:2]:
                    notes.append(f"quadrel landing quality: {cq}")
                for ac in parsed.get("apiChecks", []):
                    if not ac.get("passed"):
                        notes.append(f"quadrel API {ac['name']} expected {ac['expected']} got {ac['status']}")
            except json.JSONDecodeError:
                lp_ok = False
            checks.append(_check_result("landing-browser-api-probe", lp_ok, lp_detail))
        else:
            checks.append(_check_result("landing-browser-api-probe", False, "skipped: landing server failed to boot"))
    finally:
        stop_process_group(srv_proc)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "quadrel",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": screenshots,
    }


def _create_scanner_fixture_repo() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="routine_scanner_fixture_"))
    (tmp / "src").mkdir()
    (tmp / "empty_dir").mkdir()
    (tmp / "src" / "clean.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (tmp / "src" / "hotspot.py").write_text(
        "import json\n"
        "def process_items(items):\n"
        "    out = []\n"
        "    for item in items:\n"
        "        for sub in item:\n"
        "            with open('/dev/null', 'r') as fh:\n"
        "                data = fh.read()\n"
        "            out.append(json.loads(json.dumps({'x': sub, 'd': data})))\n"
        "    return out\n",
        encoding="utf-8",
    )
    (tmp / "src" / "árvíz.py").write_text("GREETING = 'Árvíztűrő tükörfúrógép'\n", encoding="utf-8")
    (tmp / "src" / "broken_syntax.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    return tmp


def probe_code_audit() -> dict[str, Any]:
    """Run code-audit unit tests plus real fixture-repo scan & render DX checks."""
    root = PRIORITY_PROJECTS["code-audit"].path
    checks: list[dict[str, Any]] = []
    notes: list[str] = []

    ut = run_cmd(["python3", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"], cwd=root, timeout=60)
    ut_tail = (ut["stderr"] or ut["stdout"]).strip().splitlines()
    checks.append(_check_result("unittest-suite", ut["returncode"] == 0, ut_tail[-1] if ut_tail else ""))

    fixture = _create_scanner_fixture_repo()
    try:
        sc = run_cmd(["python3", "scripts/scan.py", str(fixture), "--no-tools"], cwd=root, timeout=60)
        facts_path = Path(sc["stdout"].strip().splitlines()[-1]) if sc["stdout"].strip() else Path()
        facts_ok = sc["returncode"] == 0 and facts_path.is_file()
        checks.append(_check_result("fixture-scan-e2e", facts_ok, str(facts_path) if facts_ok else sc["stderr"][:140]))

        if facts_ok:
            r80 = run_cmd(
                ["python3", "scripts/render.py", str(facts_path), "--page", "overview", "--cols", "80"],
                cwd=root,
                timeout=30,
                env={"NO_COLOR": "1"},
            )
            max_w = max((len(line) for line in r80["stdout"].splitlines()), default=0)
            checks.append(_check_result("render-overview-80col", r80["returncode"] == 0 and max_w <= 88, f"max_cols={max_w}"))
            if max_w > 82:
                notes.append(f"code-audit overview exceeded 80 cols (max={max_w})")

            rsec = run_cmd(
                ["python3", "scripts/render.py", str(facts_path), "--page", "security", "--cols", "130"],
                cwd=root,
                timeout=30,
            )
            checks.append(_check_result("render-security-page", rsec["returncode"] == 0))

        bad = run_cmd(["python3", "scripts/scan.py", str(fixture / "does_not_exist"), "--no-tools"], cwd=root, timeout=20)
        bad_ok = bad["returncode"] != 0 and "Traceback (most recent call last)" not in bad["stderr"]
        checks.append(_check_result("invalid-scope-dx", bad_ok, f"rc={bad['returncode']}"))
    finally:
        shutil.rmtree(fixture, ignore_errors=True)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "code-audit",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": [],
    }


def probe_code_performance() -> dict[str, Any]:
    """Run code-performance unit tests plus real fixture-repo scan & render DX checks."""
    root = PRIORITY_PROJECTS["code-performance"].path
    checks: list[dict[str, Any]] = []
    notes: list[str] = []

    ut = run_cmd(["python3", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"], cwd=root, timeout=60)
    ut_tail = (ut["stderr"] or ut["stdout"]).strip().splitlines()
    checks.append(_check_result("unittest-suite", ut["returncode"] == 0, ut_tail[-1] if ut_tail else ""))

    fixture = _create_scanner_fixture_repo()
    try:
        sc = run_cmd(["python3", "scripts/scan.py", str(fixture)], cwd=root, timeout=60)
        facts_path = Path(sc["stdout"].strip().splitlines()[-1]) if sc["stdout"].strip() else Path()
        facts_ok = sc["returncode"] == 0 and facts_path.is_file()
        checks.append(_check_result("fixture-scan-e2e", facts_ok, str(facts_path) if facts_ok else sc["stderr"][:140]))

        if facts_ok:
            r80 = run_cmd(
                ["python3", "scripts/render.py", str(facts_path), "--page", "overview", "--cols", "80"],
                cwd=root,
                timeout=30,
                env={"NO_COLOR": "1"},
            )
            max_w = max((len(line) for line in r80["stdout"].splitlines()), default=0)
            checks.append(_check_result("render-overview-80col", r80["returncode"] == 0 and max_w <= 88, f"max_cols={max_w}"))
            if max_w > 82:
                notes.append(f"code-performance overview exceeded 80 cols (max={max_w})")

            rhot = run_cmd(
                ["python3", "scripts/render.py", str(facts_path), "--page", "hotpaths", "--cols", "130"],
                cwd=root,
                timeout=30,
            )
            checks.append(_check_result("render-hotpaths-page", rhot["returncode"] == 0))

        bad = run_cmd(["python3", "scripts/scan.py", str(fixture / "does_not_exist")], cwd=root, timeout=20)
        bad_ok = bad["returncode"] != 0 and "Traceback (most recent call last)" not in bad["stderr"]
        checks.append(_check_result("invalid-scope-dx", bad_ok, f"rc={bad['returncode']}"))
    finally:
        shutil.rmtree(fixture, ignore_errors=True)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "code-performance",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": [],
    }


def probe_code_legal() -> dict[str, Any]:
    """Run code-legal unit tests plus real fixture-repo scan & invalid-scope DX checks."""
    root = PRIORITY_PROJECTS["code-legal"].path
    checks: list[dict[str, Any]] = []
    notes: list[str] = []

    ut = run_cmd(["python3", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"], cwd=root, timeout=60)
    ut_tail = (ut["stderr"] or ut["stdout"]).strip().splitlines()
    checks.append(_check_result("unittest-suite", ut["returncode"] == 0, ut_tail[-1] if ut_tail else ""))

    fixture = _create_scanner_fixture_repo()
    try:
        (fixture / "package.json").write_text('{"name":"legal-fixture","dependencies":{"gplpkg":"1.0.0"}}\n', encoding="utf-8")
        (fixture / "package-lock.json").write_text(
            json.dumps({"packages": {"node_modules/gplpkg": {"license": "GPL-3.0"}}}),
            encoding="utf-8",
        )
        (fixture / "src" / "tracker.py").write_text("from playwright.sync_api import sync_playwright\nposthog = 'sdk'\n", encoding="utf-8")

        sc = run_cmd(["python3", "scripts/scan.py", str(fixture)], cwd=root, timeout=60)
        facts_path = Path(sc["stdout"].strip().splitlines()[-1]) if sc["stdout"].strip() else Path()
        facts_ok = sc["returncode"] == 0 and facts_path.is_file() and facts_path.with_name("leads.txt").is_file()
        detail = str(facts_path) if facts_ok else sc["stderr"][:140]
        if facts_ok:
            facts = json.loads(facts_path.read_text(encoding="utf-8"))
            has_gpl = any(d.get("license") == "GPL-3.0" for d in facts.get("dependency_license_risks", []))
            missing_lic = facts.get("project_files", {}).get("license") == []
            has_hits = len(facts.get("code_hits", [])) >= 2
            facts_ok = has_gpl and missing_lic and has_hits
            detail = f"gpl={has_gpl} missing_lic={missing_lic} hits={len(facts.get('code_hits', []))}"
        checks.append(_check_result("fixture-scan-e2e", facts_ok, detail))

        bad = run_cmd(["python3", "scripts/scan.py", str(fixture / "does_not_exist")], cwd=root, timeout=20)
        bad_ok = bad["returncode"] != 0 and "Traceback (most recent call last)" not in bad["stderr"]
        checks.append(_check_result("invalid-scope-dx", bad_ok, f"rc={bad['returncode']}"))
    finally:
        shutil.rmtree(fixture, ignore_errors=True)

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "code-legal",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": [],
    }


def probe_script_anything() -> dict[str, Any]:
    """Run ScriptAnything pytest suite, Tier A Token/Time/Precision benchmark, and CLI/installer DX checks."""
    root = PRIORITY_PROJECTS["script-anything"].path
    pytest_bin = str(PRIORITY_PROJECTS["cephalo"].path / ".venv" / "bin" / "pytest")
    if not Path(pytest_bin).is_file():
        pytest_bin = shutil.which("pytest") or "pytest"
    checks: list[dict[str, Any]] = []
    notes: list[str] = []

    pt = run_cmd([pytest_bin, "-q", "tests/"], cwd=root, timeout=90)
    pt_tail = (pt["stdout"] or pt["stderr"]).strip().splitlines()
    checks.append(_check_result("pytest-suite", pt["returncode"] == 0, pt_tail[-1] if pt_tail else ""))

    bench = run_script_anything_measure(repeats=3)
    bench_ok = bool(bench.get("ok"))
    bench_detail = bench.get("detail") or bench.get("error", "")
    checks.append(_check_result("benchmark-measure", bench_ok, bench_detail))
    if bench_ok:
        for w in (bench.get("report", {}).get("precision", {}).get("weakest_checks") or [])[:3]:
            if w.get("f1_pct", 100.0) < 100.0:
                notes.append(f"script-anything {w['name']} F1={w['f1_pct']}% missed={','.join(w.get('missed', [])[:3])}")

    h_res = run_cmd(["python3", "scripts/sa.py", "--help"], cwd=root, timeout=20)
    checks.append(_check_result("cli-help", h_res["returncode"] == 0 and "ScriptAnything" in h_res["stdout"]))

    p_res = run_cmd(["python3", "scripts/sa.py", "probe", "--tools", "python3,git", "--json"], cwd=root, timeout=20)
    p_ok = False
    if p_res["returncode"] == 0:
        try:
            p_ok = "os" in json.loads(p_res["stdout"])
        except json.JSONDecodeError:
            p_ok = False
    checks.append(_check_result("cli-probe-json", p_ok))

    bad_res = run_cmd(["python3", "scripts/sa.py", "__invalid_cmd__"], cwd=root, timeout=20)
    bad_ok = bad_res["returncode"] != 0 and "Traceback (most recent call last)" not in bad_res["stderr"]
    checks.append(_check_result("cli-invalid-cmd-dx", bad_ok, f"rc={bad_res['returncode']}"))

    inst_res = run_cmd(["python3", "scripts/install.py", "--dry-run", "--json"], cwd=root, timeout=20)
    inst_ok = False
    if inst_res["returncode"] == 0:
        try:
            inst_ok = "results" in json.loads(inst_res["stdout"])
        except json.JSONDecodeError:
            inst_ok = False
    checks.append(_check_result("installer-dry-run-json", inst_ok))

    passed_count = sum(1 for c in checks if c["passed"])
    return {
        "project": "script-anything",
        "ok": passed_count == len(checks),
        "passed": passed_count,
        "total": len(checks),
        "checks": checks,
        "notes": notes[:8],
        "screenshots": [],
        "benchmark": bench.get("report"),
    }


def run_script_anything_measure(repeats: int = 5) -> dict[str, Any]:
    """Run ScriptAnything Tier A deterministic Token/Time/Precision benchmark."""
    root = PRIORITY_PROJECTS["script-anything"].path
    res = run_cmd(["python3", "benchmarks/measure.py", "--repeats", str(repeats), "--json"], cwd=root, timeout=120)
    if res["returncode"] != 0 or not res["stdout"].strip():
        return {"ok": False, "error": (res["stderr"] or res["stdout"])[-240:]}
    try:
        report = json.loads(res["stdout"])
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid measure JSON: {exc}"}
    tok = report.get("tokens", {})
    tm = report.get("time", {})
    pr = report.get("precision", {})
    detail = (
        f"tok_save={tok.get('context_token_savings_pct')}%, "
        f"speedup={tm.get('batch_speedup_x')}x, "
        f"P/R/F1={pr.get('precision_pct')}/{pr.get('recall_pct')}/{pr.get('f1_pct')}%"
    )
    return {"ok": True, "detail": detail, "report": report}


def run_script_anything_ab(
    *,
    date_str: str | None = None,
    task_ids: list[str] | None = None,
    count: int = 2,
    timeout_s: int = 180,
) -> dict[str, Any]:
    """Run ScriptAnything Tier B live paired agy A/B benchmark."""
    root = PRIORITY_PROJECTS["script-anything"].path
    cmd = ["python3", "benchmarks/agent_ab.py", "--timeout", str(timeout_s), "--json"]
    if task_ids:
        cmd.extend(["--tasks", ",".join(task_ids)])
    else:
        cmd.extend(["--count", str(count)])
        if date_str:
            cmd.extend(["--date", date_str])
    res = run_cmd(cmd, cwd=root, timeout=(timeout_s * 2 * max(1, len(task_ids or []) or count)) + 120, max_stdout=400_000)
    if res["returncode"] != 0 or not res["stdout"].strip():
        return {"ok": False, "error": (res["stderr"] or res["stdout"])[-240:]}
    try:
        report = json.loads(res["stdout"])
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid A/B JSON: {exc}"}
    return {"ok": True, "report": report}


def run_all_e2e_probes(
    projects_subset: list[str] | None,
    screenshots_dir: Path,
    persona_mode: str = "default",
) -> dict[str, dict[str, Any]]:
    """Execute real-world E2E probes sequentially across requested priority projects."""
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    runners = {
        "getmynews": lambda: probe_getmynews(screenshots_dir, persona_mode),
        "cephalo": lambda: probe_cephalo(screenshots_dir, persona_mode),
        "quadrel": lambda: probe_quadrel(screenshots_dir, persona_mode),
        "code-audit": probe_code_audit,
        "code-performance": probe_code_performance,
        "code-legal": probe_code_legal,
        "script-anything": probe_script_anything,
    }
    selected = projects_subset or list(PRIORITY_PROJECTS.keys())
    results: dict[str, dict[str, Any]] = {}
    for name in selected:
        fn = runners.get(name)
        if fn is None:
            continue
        results[name] = fn()
    return results


def run_static_scanner(pass_key: str, project_name: str, project_path: Path) -> dict[str, Any]:
    """Run deterministic code-audit, code-performance, or code-legal scanner and extract compact facts."""
    scanner = SCANNERS.get(pass_key)
    if scanner is None or not scanner.is_file():
        return {"ok": False, "error": f"Scanner missing for pass {pass_key}"}

    cmd = ["python3", str(scanner), str(project_path)]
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

    # legal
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


def run_quick_repo_tests(project_name: str) -> dict[str, Any]:
    """Run fast, non-destructive verification tests for a single repository."""
    spec = get_git_sync_projects()[project_name]
    root = spec.path
    if project_name == "getmynews":
        res = run_cmd(["bun", "run", "test"], cwd=root, timeout=180, env={"NODE_ENV": "test"})
    elif project_name == "cephalo":
        res = run_cmd(
            [
                str(root / ".venv" / "bin" / "pytest"),
                "-q",
                "tests/test_mcp_server.py",
                "tests/test_token_efficiency.py",
                "tests/test_memory_cleaner.py",
            ],
            cwd=root,
            timeout=90,
        )
    elif project_name == "quadrel":
        res = run_cmd([str(root / ".venv" / "bin" / "python"), "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=root, timeout=180)
    elif project_name in ("code-audit", "code-performance", "code-legal"):
        res = run_cmd(["python3", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"], cwd=root, timeout=60)
    elif project_name == "script-anything":
        pytest_bin = str(PRIORITY_PROJECTS["cephalo"].path / ".venv" / "bin" / "pytest")
        if not Path(pytest_bin).is_file():
            pytest_bin = shutil.which("pytest") or "pytest"
        res = run_cmd([pytest_bin, "-q", "tests/"], cwd=root, timeout=90)
    elif project_name == "routine-runner":
        res = run_cmd(["python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=root, timeout=60)
    else:
        return {"ok": True, "detail": "no configured tests"}

    tail = (res["stdout"] + "\n" + res["stderr"]).strip().splitlines()
    return {"ok": res["returncode"] == 0, "detail": tail[-1] if tail else f"rc={res['returncode']}"}
