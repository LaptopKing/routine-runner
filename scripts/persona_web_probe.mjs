#!/usr/bin/env node
/**
 * Real-browser UI, UX, Accessibility, and Persona Attack probe for Next.js / web apps (getmynews).
 * Uses @playwright/test already installed in /home/strider/projects/getmynews.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire("/home/strider/projects/getmynews/package.json");
const { chromium } = require("@playwright/test");

function parseArgs(argv) {
  const args = {
    baseUrl: "http://127.0.0.1:3000",
    routes: ["/", "/today", "/workbench", "/channels", "/not-found"],
    outDir: "/tmp/routine-probe-screenshots",
    personaMode: "default",
    prefix: "getmynews",
    coldStranger: true,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === "--base-url" && argv[i + 1]) args.baseUrl = argv[++i];
    else if (a === "--routes" && argv[i + 1]) args.routes = argv[++i].split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--out-dir" && argv[i + 1]) args.outDir = argv[++i];
    else if (a === "--persona-mode" && argv[i + 1]) args.personaMode = argv[++i];
    else if (a === "--prefix" && argv[i + 1]) args.prefix = argv[++i];
    else if (a === "--no-cold-stranger") args.coldStranger = false;
  }
  return args;
}

function buildMockPayload() {
  return {
    success: true,
    generatedAt: new Date().toISOString(),
    editionDate: new Date().toISOString().slice(0, 10),
    topics: [
      {
        topic: "Space & Astrophysics",
        category: "science",
        summary: "JWST detects atmospheric water vapor signatures on K2-18b.",
        articles: [
          {
            id: "art-1",
            title: "James Webb Discovers Atmospheric Water on Exoplanet K2-18b",
            url: "https://example.com/jwst-k2-18b",
            source: "NASA Breakthroughs",
            publishedAt: new Date().toISOString(),
            category: "science",
            summary: "Spectroscopic transit data reveals carbon-bearing molecules and water bands.",
            whyItMatters: "Expands habitable-zone atmospheric characterization techniques.",
          },
        ],
      },
      {
        topic: "Árvíztűrő Cinema & Restorations",
        category: "cinema",
        summary: "4K photochemical restoration notes and archival nitrate preservation.",
        articles: [
          {
            id: "art-2",
            title: "4K Color Grade Restorations in Post-War Cinema — SuperLongUnbrokenTokenCheckForMobileOverflowHandling_1234567890",
            url: "https://example.com/restoration-4k",
            source: "Sight & Sound",
            publishedAt: new Date().toISOString(),
            category: "cinema",
            summary: "Restorers balance archival grain fidelity with modern HDR mastering.",
            whyItMatters: "Preserves classic cinematography for contemporary audiences.",
          },
        ],
      },
    ],
  };
}

async function setupContextRoutes(context, baseUrl, personaMode) {
  const parsed = new URL(baseUrl);
  await context.addCookies([
    {
      name: "better-auth.session_token",
      value: "session_peter_active",
      domain: parsed.hostname,
      path: "/",
      httpOnly: false,
      secure: false,
      sameSite: "Lax",
    },
    {
      name: "gmn_user_role",
      value: "admin",
      domain: parsed.hostname,
      path: "/",
      httpOnly: false,
      secure: false,
      sameSite: "Lax",
    },
  ]);

  const payload = buildMockPayload();
  const delayIfSlow = async () => {
    if (personaMode === "mobile-3g") {
      await new Promise((r) => setTimeout(r, 250));
    }
  };

  await context.route(/\/api\/auth/, async (route) => {
    await delayIfSlow();
    const url = route.request().url();
    if (url.includes("get-session") || url.includes("session")) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { id: "user_peter_admin", name: "Peter Admin", email: "peter@getmynews.net", role: "admin" },
          session: { id: "session_peter_active", userId: "user_peter_admin", expiresAt: new Date(Date.now() + 86400000).toISOString() },
        }),
      });
    } else {
      await route.continue();
    }
  });

  await context.route(/\/api\/digest\/dispatch/, async (route) => {
    await delayIfSlow();
    if (personaMode === "offline") {
      await route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: "Simulated offline mode" }) });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(payload) });
  });

  await context.route(/\/api\/topics\/subscriptions/, async (route) => {
    await delayIfSlow();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        subscriptions: [
          { id: "sub-1", topic: "Space & Astrophysics", category: "science", active: true, frequency: "daily", channels: ["email"] },
          { id: "sub-2", topic: "Árvíztűrő Cinema", category: "cinema", active: true, frequency: "daily", channels: ["telegram"] },
        ],
      }),
    });
  });

  await context.route(/\/api\/user\/saved-stories/, async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ stories: [] }) });
  });

  await context.route(/\/api\/ad\/auction/, async (route) => {
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ad: null }) });
  });

  await context.route(/\/api\/admin\/stats/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        success: true,
        stats: {
          pageviews: { totalViews: 1240, uniqueVisitors: 890 },
          users: { totalRegistered: 34, latest: [] },
          activities: [],
          system: { redisStatus: "connected", dbLatencyMs: 2.1, storageUsageMb: 45.0, queueWaitingCount: 0, queueActiveCount: 0, uptimeSeconds: 86400 },
        },
      }),
    });
  });

  await context.route(/\/api\/health/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "healthy", redisStatus: "connected", dbLatencyMs: 2.1 }),
    });
  });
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

    const smallTouchTargets = Array.from(document.querySelectorAll("a, button")).filter((el) => {
      const style = window.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && (r.height < 28 || r.width < 28);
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
      smallTouchTargets,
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

async function auditContentQuality(page) {
  return page.evaluate(() => {
    const bodyText = document.body?.innerText || "";
    const lower = bodyText.toLowerCase();
    const deadEndPhrases = [
      "publisher gave no summary",
      "no summary available",
      "summary unavailable",
      "no description provided",
    ];
    const deadEnds = deadEndPhrases.filter((p) => lower.includes(p));
    if (/\b(undefined|nan)\b/i.test(bodyText)) {
      deadEnds.push("literal_undefined_or_nan");
    }

    const headings = Array.from(document.querySelectorAll("h2, h3, h4, article h2, article h3"))
      .map((el) => (el.innerText || "").replace(/\s+/g, " ").trim())
      .filter((t) => t.length >= 12);

    const freq = new Map();
    for (const h of headings) {
      freq.set(h, (freq.get(h) || 0) + 1);
    }
    const repeatedGroups = Array.from(freq.entries())
      .filter(([, count]) => count >= 3)
      .map(([text, count]) => `${text.slice(0, 50)} (x${count})`);

    const tokenize = (s) =>
      new Set(
        s
          .toLowerCase()
          .replace(/[^a-z0-9\s]/g, " ")
          .split(/\s+/)
          .filter((w) => w.length >= 3)
      );

    const duplicateStories = [];
    for (let i = 0; i < headings.length; i += 1) {
      for (let j = i + 1; j < headings.length; j += 1) {
        if (headings[i] === headings[j]) continue;
        const a = tokenize(headings[i]);
        const b = tokenize(headings[j]);
        if (a.size < 3 || b.size < 3) continue;
        let inter = 0;
        for (const w of a) if (b.has(w)) inter += 1;
        const union = a.size + b.size - inter;
        if (union > 0 && inter / union >= 0.72) {
          duplicateStories.push(`${headings[i].slice(0, 40)} ~ ${headings[j].slice(0, 40)}`);
          if (duplicateStories.length >= 4) break;
        }
      }
      if (duplicateStories.length >= 4) break;
    }

    return {
      deadEnds,
      repeatedGroups,
      duplicateStories,
    };
  });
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
        const maskedKind = /^\d+$/.test(val) ? `numeric_id(len=${val.length})` : `value(len=${val.length})`;
        leaks.push(`${curRoute}: prefilled sensitive default ${maskedKind} in input (${hint})`);
      }
    }

    for (const sw of Array.from(document.querySelectorAll('[role="switch"][aria-checked="true"], input[type="checkbox"]:checked'))) {
      const containerText = (sw.closest("label, div, section")?.innerText || sw.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
      if (/(telegram|discord|delivery|webhook|instant|email digest)/i.test(containerText)) {
        leaks.push(`${curRoute}: delivery toggle pre-enabled for unauthenticated visitor (${containerText.slice(0, 50)})`);
      }
    }

    const cadenceTokens = new Set();
    const textEls = Array.from(document.querySelectorAll("select option, [role='radio'], [role='tab'], button, label"));
    for (const el of textEls) {
      const t = (el.innerText || el.textContent || "").trim().toLowerCase();
      for (const word of ["instant", "real-time", "realtime", "hourly", "daily", "weekly"]) {
        if (t.includes(word)) cadenceTokens.add(word);
      }
    }

    return {
      leaks,
      cadences: Array.from(cadenceTokens).sort(),
    };
  }, routePath);
}

async function runColdStrangerAudit(browser, baseUrl, outDir, prefix) {
  const result = {
    heroPromise: "",
    ctaLabel: "",
    ttfcMs: 0,
    stuckSpinner: false,
    defaultLeaks: [],
    contentQualityIssues: [],
    channelCadences: [],
    screenshots: [],
    errors: [],
  };

  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
  });
  const page = await context.newPage();
  const webhookRe = /https?:\/\/(?:ptb\.|canary\.)?(?:discord|discordapp)\.com\/api\/webhooks\/[0-9]+\/[A-Za-z0-9._-]+/i;

  const onResponse = async (res) => {
    try {
      const url = res.url();
      const ct = (res.headers()["content-type"] || "").toLowerCase();
      if (url.includes("/api/") && ct.includes("application/json") && res.status() < 400) {
        const txt = await res.text();
        if (txt.length <= 65536) {
          if (webhookRe.test(txt)) {
            result.defaultLeaks.push(`API ${new URL(url).pathname} exposed Discord webhook URL to unauthenticated visitor`);
          }
          const chatMatch = txt.match(/"(?:telegramChatId|chatId|discordWebhookUrl)"\s*:\s*"([^"]{5,})"/i);
          if (chatMatch) {
            result.defaultLeaks.push(`API ${new URL(url).pathname} returned non-empty delivery secret/ID (len=${chatMatch[1].length})`);
          }
        }
      }
    } catch {
      // ignore body read errors
    }
  };
  page.on("response", onResponse);

  try {
    // 1. Homepage -> primary CTA journey & TTFC latency
    await page.goto(`${baseUrl}/`, { waitUntil: "domcontentloaded", timeout: 25000 });
    await page.waitForTimeout(700);
    result.heroPromise = await page.evaluate(() => {
      const h1 = (document.querySelector("h1")?.innerText || "").replace(/\s+/g, " ").trim();
      const sub = (document.querySelector("h1 + p, main p")?.innerText || "").replace(/\s+/g, " ").trim();
      return `${h1} | ${sub}`.slice(0, 240);
    });

    const cta = page.locator("a, button").filter({ hasText: /start reading|open reader|today's briefing|today/i }).first();
    if ((await cta.count()) > 0) {
      result.ctaLabel = ((await cta.innerText().catch(() => "")) || "").trim().slice(0, 60);
      const t0 = Date.now();
      await cta.click({ timeout: 5000 }).catch(() => {});
      await page
        .waitForFunction(
          () => {
            const txt = (document.body?.innerText || "").toLowerCase();
            const hasSpinner = txt.includes("synchronizing") || txt.includes("loading");
            const cards = document.querySelectorAll("article, [data-testid*='story'], [data-testid*='article']").length;
            return cards > 0 || (!hasSpinner && txt.length > 250);
          },
          null,
          { timeout: 5000 }
        )
        .catch(() => {});
      result.ttfcMs = Date.now() - t0;

      const coldState = await page.evaluate(() => {
        const txt = (document.body?.innerText || "").toLowerCase();
        const cards = document.querySelectorAll("article, [data-testid*='story'], [data-testid*='article']").length;
        const stuck = (txt.includes("synchronizing") || txt.includes("loading...")) && cards === 0;
        return { stuck, cards };
      });
      result.stuckSpinner = coldState.stuck;
      const coldShot = path.join(outDir, `${prefix}_cold_start_desktop.png`);
      await page.screenshot({ path: coldShot, fullPage: false });
      result.screenshots.push(coldShot);
    }

    // 2. Cold unauthenticated audit on /channels, /today, /workbench
    for (const r of ["/channels", "/today", "/workbench"]) {
      try {
        await page.goto(`${baseUrl}${r}`, { waitUntil: "domcontentloaded", timeout: 25000 });
        await page.waitForTimeout(1000);
        const dl = await auditDefaultLeaks(page, r);
        result.defaultLeaks.push(...dl.leaks);
        if (r === "/channels") {
          result.channelCadences = dl.cadences;
          const chShot = path.join(outDir, `${prefix}_cold_channels_desktop.png`);
          await page.screenshot({ path: chShot, fullPage: false });
          result.screenshots.push(chShot);
        }
        const cq = await auditContentQuality(page);
        for (const de of cq.deadEnds) result.contentQualityIssues.push(`${r}: dead-end text '${de}'`);
        for (const rg of cq.repeatedGroups) result.contentQualityIssues.push(`${r}: repeated group '${rg}'`);
        for (const ds of cq.duplicateStories) result.contentQualityIssues.push(`${r}: duplicate story '${ds}'`);
      } catch (err) {
        result.errors.push(`${r}: ${String(err).slice(0, 140)}`);
      }
    }
  } catch (err) {
    result.errors.push(String(err).slice(0, 180));
  } finally {
    page.off("response", onResponse);
    await context.close();
  }

  result.defaultLeaks = Array.from(new Set(result.defaultLeaks));
  result.contentQualityIssues = Array.from(new Set(result.contentQualityIssues));
  return result;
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
    coldStranger: null,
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
    if (args.coldStranger) {
      report.coldStranger = await runColdStrangerAudit(browser, args.baseUrl, args.outDir, args.prefix);
    }

    for (const vp of viewports) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        isMobile: vp.isMobile,
        hasTouch: vp.hasTouch,
        reducedMotion: args.personaMode === "zoom-200" ? "reduce" : "no-preference",
      });
      await setupContextRoutes(context, args.baseUrl, args.personaMode);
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
          const url = res.url();
          if (res.status() >= 400) {
            if (routePath === "/not-found" && url.endsWith("/not-found") && res.status() === 404) return;
            if (args.personaMode === "offline" && url.includes("/api/digest/dispatch") && res.status() === 503) return;
            failedRequests.push(`${res.status()} ${url}`);
          }
        };

        page.on("console", onConsole);
        page.on("pageerror", onPageError);
        page.on("response", onResponse);

        const slug = routePath === "/" ? "home" : routePath.replace(/[^a-zA-Z0-9]+/g, "_").replace(/^_+|_+$/g, "");
        const shotPath = path.join(args.outDir, `${args.prefix}_${slug}_${vp.name}.png`);

        let httpStatus = 0;
        let domAudit = {};
        let contentQuality = {};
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
              await input.fill("Árvíztűrő tükörfúrógép <script>alert(1)</script>").catch(() => {});
              await page.waitForTimeout(150);
            }
          }

          domAudit = await auditPageDom(page);
          contentQuality = await auditContentQuality(page);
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
          contentQuality,
          keyboardProbe,
          screenshot: shotPath,
        });
      }
      await context.close();
    }
  } finally {
    await browser.close();
  }

  const hasLeaks = (report.coldStranger?.defaultLeaks?.length || 0) > 0;
  console.log(JSON.stringify(report, null, 2));
  process.exit(report.summary.failed > 0 || hasLeaks ? 1 : 0);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
