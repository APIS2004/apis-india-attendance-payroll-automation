// Page audit (P10): every menu page at 1440 px and 390 px - screenshot, axe-core WCAG 2.1 AA scan, console / API errors,
// broken text ("undefined", "NaN", "null"), heading, overflow and touch-target size. Synthetic data only (tools/uat/).
// Setup once in an empty folder:  npm install axe-core@4   then:  node page_audit.js <out-dir>   (server on :8020)
const { chromium } = require("playwright");
const fs = require("fs");
const AXE = fs.readFileSync(`${__dirname}/node_modules/axe-core/axe.min.js`, "utf8");
const OUT = process.argv[2], BASE = "http://127.0.0.1:8020", PW = "Audit-Strong-Pass-2026!";
const EXTRA = { insights: "?date=2026-11-27", mail: "?date=2026-11-27", "sales-day": "?date=2026-11-27", "sales-mail": "?date=2026-11-27" };
(async () => {
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1440, height: 900 } }); const p = await ctx.newPage();
  await p.goto(BASE + "/"); await p.fill("#username", "root"); await p.fill("#password", PW); await p.click("button[type=submit]");
  await p.waitForTimeout(1500);
  if (await p.locator("#username").count()) {
    await p.fill("#username", "root"); await p.fill("#password", "root"); await p.click("button[type=submit]");
    await p.waitForSelector("#pw-new"); await p.fill("#pw-current", "root"); await p.fill("#pw-new", PW); await p.fill("#pw-repeat", PW);
    await p.click("form[aria-label='Change password'] button[type=submit]"); await p.waitForTimeout(1200);
  }
  const nav = await p.evaluate(() => fetch("/api/v1/auth/me").then((r) => r.json()).then((m) => m.navigation));
  const state = await ctx.storageState(); const report = [];
  for (const [vw, tag] of [[1440, "desktop"], [390, "phone"]]) {
    const c = await b.newContext({ viewport: { width: vw, height: 900 }, storageState: state, bypassCSP: true }); const q = await c.newPage();
    let errs = [], bad = [];
    q.on("console", (m) => m.type() === "error" && !/status of 40[13]/.test(m.text()) && errs.push(m.text().slice(0, 160)));
    q.on("pageerror", (e) => errs.push("PAGEERROR " + String(e).slice(0, 160)));
    q.on("response", (r) => r.url().includes("/api/") && r.status() >= 400 && bad.push(`${r.status()} ${r.url().replace(BASE, "")}`));
    for (const pg of nav) {
      errs = []; bad = [];
      const url = (pg.path || `/${pg.slug}`) + (EXTRA[pg.slug] || "");
      await q.goto(BASE + url); await q.waitForTimeout(1300);
      await q.screenshot({ path: `${OUT}/shots/${tag}_${pg.slug}.png`, fullPage: true });
      const info = await q.evaluate(() => {
        const main = document.querySelector("main"); const text = main ? main.innerText : "";
        const junk = [...new Set((text.match(/\b(undefined|NaN|null|\[object Object\]|Invalid Date)\b/g) || []))];
        const vw = document.documentElement.clientWidth;
        const small = [...document.querySelectorAll("main button, main a, main [role=button], main select, main input")].filter((el) => {
          const r = el.getBoundingClientRect(); return r.width > 0 && (r.height < 24 || r.width < 24);
        }).length;
        return { h1: !!document.querySelector("main h1"), junk, overflow: document.documentElement.scrollWidth - vw, small, chars: text.length };
      });
      let axe = [];
      if (tag === "desktop") {
        await q.addScriptTag({ content: AXE });
        axe = await q.evaluate(async () => {
          const r = await window.axe.run(document.querySelector("main") || document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21aa"] } });
          return r.violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, help: v.help, sample: v.nodes[0]?.target?.join(" ") }));
        });
      }
      report.push({ page: pg.slug, title: pg.title, section: pg.section, view: tag, ...info, axe, errs: [...new Set(errs)], bad: [...new Set(bad)] });
    }
    await c.close();
  }
  fs.writeFileSync(`${OUT}/report.json`, JSON.stringify(report, null, 1));
  await b.close();
})();
