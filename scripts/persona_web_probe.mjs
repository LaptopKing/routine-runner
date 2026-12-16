#!/usr/bin/env node
/**
 * Real-browser UI, UX, Accessibility, and Persona Attack probe for web apps.
 * Resolves @playwright/test from the current working directory.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(path.join(process.cwd(), "package.json"));
const { chromium } = require("@playwright/test");

function parseArgs(argv) {
  const args = {
    baseUrl: "http://127.0.0.1:3000",
    routes: ["/"],
    outDir: "/tmp/routine-probe-screenshots",
    personaMode: "default",
    prefix: "app",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === "--base-url" && argv[i + 1]) args.baseUrl = argv[++i];
    else if (a === "--routes" && argv[i + 1]) args.routes = argv[++i].split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--out-dir" && argv[i + 1]) args.outDir = argv[++i];
    else if (a === "--persona-mode" && argv[i + 1]) args.personaMode = argv[++i];
    else if (a === "--prefix" && argv[i + 1]) args.prefix = argv[++i];
  }
  return args;
}

async function auditPageDom(page) {
  return page.evaluate(() => {
    const doc = document.documentElement;
    const bodyText = (document.body?.innerText || "").trim();
    const overflowPx = Math.max(0, Math.round(doc.scrollWidth - window.innerWidth));
    const mainCount = document.querySelectorAll("main").length;
    const h1Els = Array.from(document.querySelectorAll("h1"));
    const h1Texts = h1Els.map((el) => (el.innerText || "").trim()).filter(Boolean);

    const imgs = Array.from(document.querySelectorAll("img"));
    const missingAlt = imgs.filter((img) => !img.hasAttribute("alt")).length;
    const brokenImages = imgs.filter((img) => img.complete && img.naturalWidth === 0).length;

    const unnamedButtons = Array.from(document.querySelectorAll("button, [role='button']")).filter((btn) => {
      const style = window.getComputedStyle(btn);
      if (style.display === "none" || style.visibility === "hidden") return false;
      const rect = btn.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return false;
      const text = (btn.innerText || btn.textContent || "").trim();
      const aria = (btn.getAttribute("aria-label") || btn.getAttribute("title") || "").trim();
      const imgAlt = btn.querySelector("img[alt]")?.getAttribute("alt")?.trim() || "";
      return !(text || aria || imgAlt);
    }).length;

    const unlabeledInputs = Array.from(document.querySelectorAll("input, textarea, select")).filter((el) => {
      if (el.getAttribute("type") === "hidden") return false;
      const style = window.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") return false;
      const id = el.getAttribute("id");
      const hasForLabel = id ? Boolean(document.querySelector(`label[for="${CSS.escape(id)}"]`)) : false;
      const wrappedByLabel = Boolean(el.closest("label"));
      const aria = (el.getAttribute("aria-label") || el.getAttribute("aria-labelledby") || "").trim();
      return !(hasForLabel || wrappedByLabel || aria);
    }).length;

    return {
      title: document.title,
      bodyTextLength: bodyText.length,
      overflowPx,
      mainCount,
      h1Count: h1Els.length,
      h1Text: h1Texts[0] || "",
      missingAlt,
      brokenImages,
      unnamedButtons,
      unlabeledInputs,
    };
  });
}

async function runKeyboardProbe(page) {
  const focusHistory = [];
  for (let i = 0; i < 6; i += 1) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const el = document.activeElement;
      if (!el || el === document.body) return "BODY";
      const label = (el.getAttribute("aria-label") || el.innerText || el.getAttribute("href") || "").trim().slice(0, 40);
      return `${el.tagName.toLowerCase()}:${label}`;
    });
    focusHistory.push(info);
  }
  const uniqueFocused = new Set(focusHistory.filter((x) => x !== "BODY")).size;
  return { focusHistory, uniqueFocused };
}

async function auditDefaultLeaks(page, routePath) {
  return page.evaluate((curRoute) => {
    const leaks = [];
    const webhookRe = /https?:\/\/(?:ptb\.|canary\.)?(?:discord|discordapp)\.com\/api\/webhooks\/[0-9]+\/[A-Za-z0-9._-]+/i;
    const secretKeyRe = /(webhook|chat.?id|telegram|token|api.?key|secret)/i;

    for (const el of Array.from(document.querySelectorAll("input, textarea"))) {
      const val = (el.value || "").trim();
      if (!val) continue;
      const hint = `${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${el.getAttribute("aria-label") || ""}`.trim();
      if (webhookRe.test(val)) {
        leaks.push(`${curRoute}: prefilled Discord webhook URL in input (${hint || "unnamed"})`);
      } else if (secretKeyRe.test(hint) && val.length >= 5) {
        leaks.push(`${curRoute}: prefilled sensitive default (len=${val.length}) in input (${hint})`);
      }
    }
    return leaks;
  }, routePath);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  fs.mkdirSync(args.outDir, { recursive: true });

  const viewports = [
    { name: "desktop", width: 1440, height: 900, isMobile: false, hasTouch: false },
    { name: "mobile", width: 375, height: 812, isMobile: true, hasTouch: true },
  ];

  const report = {
    tool: "persona_web_probe.mjs",
    baseUrl: args.baseUrl,
    personaMode: args.personaMode,
    defaultLeaks: [],
    checks: [],
    summary: {
      totalChecks: 0,
      passed: 0,
      failed: 0,
      consoleErrors: 0,
      pageErrors: 0,
      overflows: 0,
      a11yWarnings: 0,
    },
  };

  const browser = await chromium.launch({ headless: true });
  try {
    for (const vp of viewports) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        isMobile: vp.isMobile,
        hasTouch: vp.hasTouch,
        reducedMotion: args.personaMode === "zoom-200" ? "reduce" : "no-preference",
      });
      const page = await context.newPage();

      for (const routePath of args.routes) {
        const consoleErrors = [];
        const pageErrors = [];
        const failedRequests = [];

        const onConsole = (msg) => {
          if (msg.type() === "error") consoleErrors.push(msg.text().slice(0, 220));
        };
        const onPageError = (err) => {
          pageErrors.push(String(err).slice(0, 220));
        };
        const onResponse = (res) => {
          if (res.status() >= 400) {
            if (routePath === "/not-found" && res.url().endsWith("/not-found") && res.status() === 404) return;
            failedRequests.push(`${res.status()} ${res.url()}`);
          }
        };

        page.on("console", onConsole);
        page.on("pageerror", onPageError);
        page.on("response", onResponse);

        const slug = routePath === "/" ? "home" : routePath.replace(/[^a-zA-Z0-9]+/g, "_").replace(/^_+|_+$/g, "");
        const shotPath = path.join(args.outDir, `${args.prefix}_${slug}_${vp.name}.png`);

        let httpStatus = 0;
        let domAudit = {};
        let keyboardProbe = null;
        let navError = "";

        try {
          const resp = await page.goto(`${args.baseUrl}${routePath}`, { waitUntil: "domcontentloaded", timeout: 35000 });
          httpStatus = resp ? resp.status() : 0;
          await page.waitForTimeout(450);

          if (args.personaMode === "zoom-200") {
            await page.evaluate(() => {
              document.documentElement.style.zoom = "2";
            });
            await page.waitForTimeout(150);
          }

          if (args.personaMode === "rage-click" && vp.name === "desktop") {
            const firstBtn = page.locator("button:visible").first();
            if ((await firstBtn.count()) > 0) {
              await firstBtn.dblclick({ timeout: 2000 }).catch(() => {});
              await page.waitForTimeout(150);
            }
          }

          if (args.personaMode === "keyboard" && vp.name === "desktop") {
            keyboardProbe = await runKeyboardProbe(page);
          }

          if (args.personaMode === "unicode" && vp.name === "desktop") {
            const input = page.locator("input[type='text']:visible, input[type='search']:visible").first();
            if ((await input.count()) > 0) {
              await input.fill("Sample Unicode & XSS check <script>alert(1)</script>").catch(() => {});
              await page.waitForTimeout(150);
            }
          }

          domAudit = await auditPageDom(page);
          if (vp.name === "desktop") {
            const leaks = await auditDefaultLeaks(page, routePath);
            report.defaultLeaks.push(...leaks);
          }
          await page.screenshot({ path: shotPath, fullPage: false });
        } catch (err) {
          navError = String(err).slice(0, 240);
        } finally {
          page.off("console", onConsole);
          page.off("pageerror", onPageError);
          page.off("response", onResponse);
        }

        const expectedOk = routePath === "/not-found" ? httpStatus === 404 : httpStatus >= 200 && httpStatus < 400;
        const passed = !navError && expectedOk && pageErrors.length === 0 && (domAudit.bodyTextLength || 0) > 20;

        report.summary.totalChecks += 1;
        if (passed) report.summary.passed += 1;
        else report.summary.failed += 1;
        report.summary.consoleErrors += consoleErrors.length;
        report.summary.pageErrors += pageErrors.length;
        if ((domAudit.overflowPx || 0) > 2) report.summary.overflows += 1;
        report.summary.a11yWarnings +=
          (domAudit.missingAlt || 0) +
          (domAudit.unnamedButtons || 0) +
          (domAudit.unlabeledInputs || 0) +
          (domAudit.mainCount === 0 ? 1 : 0);

        report.checks.push({
          route: routePath,
          viewport: vp.name,
          httpStatus,
          passed,
          navError,
          consoleErrors,
          pageErrors,
          failedRequests,
          dom: domAudit,
          keyboardProbe,
          screenshot: shotPath,
        });
      }
      await context.close();
    }
  } finally {
    await browser.close();
  }

  report.defaultLeaks = Array.from(new Set(report.defaultLeaks));
  console.log(JSON.stringify(report, null, 2));
  process.exit(report.summary.failed > 0 || report.defaultLeaks.length > 0 ? 1 : 0);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
