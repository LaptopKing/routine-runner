#!/usr/bin/env python3
"""Real-browser Playwright + API contract probe for Python-served UIs (Cephalo DeepWiki, Quadrel Landing)."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright


def _http_json(url: str, method: str = "GET", body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return 0, str(exc)


def run_quadrel_api_tests(base_url: str, store_path: Path | None) -> list[dict[str, Any]]:
    """Exercise Quadrel landing POST /api/topic-suggestions happy, edge, and hostile cases."""
    endpoint = f"{base_url.rstrip('/')}/api/topic-suggestions"
    results: list[dict[str, Any]] = []

    cases = [
        ("valid-unicode", "POST", json.dumps({"topic": "Árvíztűrő tükörfúrógép manufacturing", "track": "craft", "email": ""}).encode(), {"Content-Type": "application/json"}, 201),
        ("empty-topic", "POST", json.dumps({"topic": "   "}).encode(), {"Content-Type": "application/json"}, 400),
        ("too-long-topic", "POST", json.dumps({"topic": "x" * 1005}).encode(), {"Content-Type": "application/json"}, 400),
        ("malformed-json", "POST", b"{bad-json", {"Content-Type": "application/json"}, 400),
        ("wrong-type-json", "POST", b"[1, 2, 3]", {"Content-Type": "application/json"}, 400),
        ("xss-payload", "POST", json.dumps({"topic": "<script>alert(1)</script> alloy casting"}).encode(), {"Content-Type": "application/json"}, 201),
        ("options-cors", "OPTIONS", None, {}, 204),
        ("unknown-post-path", "POST", b"{}", {"Content-Type": "application/json"}, 404),
    ]

    for name, method, body, hdrs, expected_status in cases:
        url = f"{base_url.rstrip('/')}/api/nope" if name == "unknown-post-path" else endpoint
        status, resp_body = _http_json(url, method=method, body=body, headers=hdrs)
        results.append(
            {
                "name": name,
                "status": status,
                "expected": expected_status,
                "passed": status == expected_status,
                "snippet": resp_body[:160],
            }
        )

    if store_path is not None and store_path.is_file():
        lines = store_path.read_text(encoding="utf-8", errors="replace").splitlines()
        results.append(
            {
                "name": "store-persisted-jsonl",
                "status": 200 if len(lines) == 2 else 500,
                "expected": 200,
                "passed": len(lines) == 2,
                "snippet": f"lines={len(lines)}",
            }
        )
    return results


def run_cephalo_api_tests(base_url: str) -> list[dict[str, Any]]:
    """Verify Cephalo DeepWiki read-only API endpoints respond with valid JSON."""
    results: list[dict[str, Any]] = []
    for ep in ("/api/timeline", "/api/heatmap"):
        status, body = _http_json(f"{base_url.rstrip('/')}{ep}")
        valid_json = False
        try:
            json.loads(body)
            valid_json = True
        except json.JSONDecodeError:
            valid_json = False
        results.append(
            {
                "name": f"GET {ep}",
                "status": status,
                "expected": 200,
                "passed": status == 200 and valid_json,
                "snippet": body[:140],
            }
        )
    return results


def audit_dom(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const doc = document.documentElement;
            const bodyText = (document.body?.innerText || "").trim();
            const overflowPx = Math.max(0, Math.round(doc.scrollWidth - window.innerWidth));
            const mainCount = document.querySelectorAll("main").length;
            const h1Els = Array.from(document.querySelectorAll("h1"));
            const imgs = Array.from(document.querySelectorAll("img"));
            const missingAlt = imgs.filter((i) => !i.hasAttribute("alt")).length;
            const brokenImages = imgs.filter((i) => i.complete && i.naturalWidth === 0).length;
            const unnamedButtons = Array.from(document.querySelectorAll("button, [role='button']")).filter((btn) => {
                const st = window.getComputedStyle(btn);
                if (st.display === "none" || st.visibility === "hidden") return false;
                const r = btn.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) return false;
                const txt = (btn.innerText || btn.textContent || "").trim();
                const aria = (btn.getAttribute("aria-label") || btn.getAttribute("title") || "").trim();
                return !(txt || aria);
            }).length;
            const unlabeledInputs = Array.from(document.querySelectorAll("input, textarea, select")).filter((el) => {
                if (el.getAttribute("type") === "hidden") return false;
                const st = window.getComputedStyle(el);
                if (st.display === "none" || st.visibility === "hidden") return false;
                const id = el.getAttribute("id");
                const hasFor = id ? Boolean(document.querySelector(`label[for="${CSS.escape(id)}"]`)) : false;
                const wrapped = Boolean(el.closest("label"));
                const aria = (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || "").trim();
                return !(hasFor || wrapped || aria);
            }).length;
            return {
                title: document.title,
                bodyTextLength: bodyText.length,
                overflowPx,
                mainCount,
                h1Count: h1Els.length,
                missingAlt,
                brokenImages,
                unnamedButtons,
                unlabeledInputs,
            };
        }"""
    )


def audit_default_leaks_and_quality(page: Any) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const leaks = [];
            const quality = [];
            const webhookRe = /https?:\\/\\/(?:ptb\\.|canary\\.)?(?:discord|discordapp)\\.com\\/api\\/webhooks\\/[0-9]+\\/[A-Za-z0-9._-]+/i;
            const secretHintRe = /(webhook|chat.?id|telegram|token|api.?key|secret)/i;

            for (const el of Array.from(document.querySelectorAll("input, textarea"))) {
                const val = (el.value || "").trim();
                if (!val) continue;
                const hint = `${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""}`.trim();
                if (webhookRe.test(val)) {
                    leaks.push(`prefilled Discord webhook URL in input (${hint || "unnamed"})`);
                } else if (secretHintRe.test(hint) && val.length >= 5) {
                    const kind = /^\\d+$/.test(val) ? `numeric_id(len=${val.length})` : `value(len=${val.length})`;
                    leaks.push(`prefilled sensitive default ${kind} in input (${hint})`);
                }
            }

            const bodyText = document.body?.innerText || "";
            if (/\\b(undefined|nan)\\b/i.test(bodyText)) {
                quality.push("literal undefined/NaN rendered in visible DOM");
            }
            return { leaks, quality };
        }"""
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--prefix", default="site")
    ap.add_argument("--persona-mode", default="default")
    ap.add_argument("--quadrel-api-test", action="store_true")
    ap.add_argument("--quadrel-store-path", default="")
    ap.add_argument("--cephalo-api-test", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    api_checks: list[dict[str, Any]] = []
    if args.quadrel_api_test:
        store = Path(args.quadrel_store_path) if args.quadrel_store_path else None
        api_checks.extend(run_quadrel_api_tests(args.base_url, store))
    if args.cephalo_api_test:
        api_checks.extend(run_cephalo_api_tests(args.base_url))

    viewports = [
        {"name": "desktop", "width": 1440, "height": 900, "is_mobile": False, "has_touch": False},
        {"name": "mobile", "width": 375, "height": 812, "is_mobile": True, "has_touch": True},
    ]

    ui_checks: list[dict[str, Any]] = []
    console_errors_total = 0
    page_errors_total = 0
    overflow_total = 0
    a11y_warnings = 0
    default_leaks: list[str] = []
    quality_issues: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            for vp in viewports:
                context = browser.new_context(
                    viewport={"width": vp["width"], "height": vp["height"]},
                    is_mobile=vp["is_mobile"],
                    has_touch=vp["has_touch"],
                    reduced_motion="reduce" if args.persona_mode == "zoom-200" else "no-preference",
                )
                page = context.new_page()
                console_errs: list[str] = []
                page_errs: list[str] = []
                failed_reqs: list[str] = []

                page.on("console", lambda msg: console_errs.append(msg.text[:200]) if msg.type == "error" else None)
                page.on("pageerror", lambda err: page_errs.append(str(err)[:200]))
                page.on("response", lambda res: failed_reqs.append(f"{res.status} {res.url}") if res.status >= 400 else None)

                status = 0
                dom: dict[str, Any] = {}
                nav_err = ""
                ttfc_ms = 0
                shot = out_dir / f"{args.prefix}_{vp['name']}.png"
                try:
                    import time as _time
                    t0 = _time.monotonic()
                    resp = page.goto(args.base_url, wait_until="domcontentloaded", timeout=25000)
                    status = resp.status if resp else 0
                    page.wait_for_timeout(400)
                    ttfc_ms = int((_time.monotonic() - t0) * 1000)
                    if args.persona_mode == "zoom-200":
                        page.evaluate("document.documentElement.style.zoom = '2'")
                        page.wait_for_timeout(120)
                    if args.persona_mode == "keyboard" and vp["name"] == "desktop":
                        for _ in range(5):
                            page.keyboard.press("Tab")
                    dom = audit_dom(page)
                    if vp["name"] == "desktop":
                        lq = audit_default_leaks_and_quality(page)
                        default_leaks.extend(lq.get("leaks") or [])
                        quality_issues.extend(lq.get("quality") or [])
                    page.screenshot(path=str(shot), full_page=False)
                except Exception as exc:
                    nav_err = str(exc)[:220]
                finally:
                    context.close()

                passed = not nav_err and 200 <= status < 400 and not page_errs and dom.get("bodyTextLength", 0) > 20
                console_errors_total += len(console_errs)
                page_errors_total += len(page_errs)
                if dom.get("overflowPx", 0) > 2:
                    overflow_total += 1
                a11y_warnings += (
                    dom.get("missingAlt", 0)
                    + dom.get("unnamedButtons", 0)
                    + dom.get("unlabeledInputs", 0)
                    + (1 if dom.get("mainCount", 0) == 0 else 0)
                )
                ui_checks.append(
                    {
                        "viewport": vp["name"],
                        "httpStatus": status,
                        "ttfcMs": ttfc_ms,
                        "passed": passed,
                        "navError": nav_err,
                        "consoleErrors": console_errs,
                        "pageErrors": page_errs,
                        "failedRequests": failed_reqs,
                        "dom": dom,
                        "screenshot": str(shot),
                    }
                )
        finally:
            browser.close()

    total_checks = len(ui_checks) + len(api_checks)
    passed_checks = sum(1 for c in ui_checks if c["passed"]) + sum(1 for c in api_checks if c["passed"])
    failed_checks = total_checks - passed_checks

    report = {
        "tool": "persona_web_probe.py",
        "prefix": args.prefix,
        "baseUrl": args.base_url,
        "personaMode": args.persona_mode,
        "uiChecks": ui_checks,
        "apiChecks": api_checks,
        "defaultLeaks": sorted(set(default_leaks)),
        "contentQualityIssues": sorted(set(quality_issues)),
        "summary": {
            "totalChecks": total_checks,
            "passed": passed_checks,
            "failed": failed_checks,
            "consoleErrors": console_errors_total,
            "pageErrors": page_errors_total,
            "overflows": overflow_total,
            "a11yWarnings": a11y_warnings,
            "defaultLeaks": len(set(default_leaks)),
        },
    }
    print(json.dumps(report, indent=2))
    return 1 if (failed_checks > 0 or len(default_leaks) > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
