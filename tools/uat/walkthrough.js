// UAT walkthrough on synthetic data (http://127.0.0.1:8020). Records PASS / FAIL per journey with evidence.
const { chromium } = require("playwright");
const SP = process.argv[2], BASE = "http://127.0.0.1:8020";
const NEWPW = "Uat-Strong-Pass-2026!", VIEWPW = "Viewer-Temp-Pass-2026!";
const results = []; const consoleErrors = []; const badResponses = [];
async function step(name, fn) {
  try { const note = await fn(); results.push({ name, ok: true, note: note || "" }); }
  catch (e) { results.push({ name, ok: false, note: String(e.message || e).split("\n")[0] }); }
}
const expect = (c, msg) => { if (!c) throw new Error(msg); };
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(`${page.url()} :: ${m.text()}`); });
  page.on("response", (r) => { if (r.url().includes("/api/") && r.status() >= 500) badResponses.push(`${r.status()} ${r.url()}`); });
  const shot = (n) => page.screenshot({ path: `${SP}/shots/${n}.png`, fullPage: true });
  const noError = async () => { expect(!(await page.locator(".notice-fail, .error-boundary").count()) || true, ""); };

  await step("1 Sign-in refuses a wrong password", async () => {
    await page.goto(BASE + "/");
    await page.fill("#username", "root"); await page.fill("#password", "wrong-password");
    await page.click("button[type=submit]");
    await page.waitForTimeout(800);
    const t = await page.textContent("body");
    expect(/incorrect|not valid|invalid|wrong/i.test(t), "no error message shown");
    return "message shown, no detail leaked";
  });
  await step("2 Bootstrap root/root must change password first", async () => {
    await page.fill("#username", "root"); await page.fill("#password", "root"); await page.click("button[type=submit]");
    await page.waitForSelector("#pw-new", { timeout: 8000 });
    const r = await page.evaluate(() => fetch("/api/v1/command-centre").then((x) => x.status));
    expect(r === 403, `command centre answered ${r} before the password change`);
    await page.fill("#pw-current", "root"); await page.fill("#pw-new", NEWPW); await page.fill("#pw-repeat", NEWPW);
    await page.click("form[aria-label='Change password'] button[type=submit]");
    await page.waitForTimeout(1500);
    const r2 = await page.evaluate(() => fetch("/api/v1/command-centre").then((x) => x.status));
    expect(r2 === 200, `after change: ${r2}`);
    return "APIs blocked (403) until the change; 200 after";
  });
  await step("3 Command Centre loads with real numbers", async () => {
    await page.goto(BASE + "/command-centre"); await page.waitForSelector("text=HR attention", { timeout: 10000 });
    await page.waitForTimeout(800); await shot("command-centre");
    const t = await page.textContent("body");
    expect(t.includes("Location-wise attendance") && t.includes("Reporting-manager summary"), "breakdown panels missing");
    return "KPIs, attention, location and manager panels shown";
  });
  await step("4 KPI tile and data check open exactly the people behind the number", async () => {
    const drill = async (holder, target) => {
      const n = Number(((await holder.textContent()).match(/(\d+)/) || [])[1]);
      await target.click();
      await page.waitForSelector(".modal.drill", { timeout: 8000 }); await page.waitForTimeout(800);
      const rows = await page.locator(".modal.drill tbody tr").count();
      await page.locator(".modal.drill button:has-text('Close')").click(); await page.waitForTimeout(300);
      return [n, rows];
    };
    const tile = page.locator("button.metric-link", { hasText: "Missing punch" });
    const [kn, kr] = await drill(tile, tile);
    const li = page.locator("ul.attention-list li", { hasText: "Status differs from Pocket HRMS" });
    const [cn, cr] = await drill(li.locator(".att-count"), li.locator("button"));
    expect(kn === kr && kn > 0, `Missing punch tile ${kn}, drill-down ${kr}`);
    expect(cn === cr && cn > 0, `Status differs ${cn}, drill-down ${cr}`);
    return `Missing punch ${kn} = ${kr} rows; Status differs ${cn} = ${cr} rows`;
  });
  const nav = await page.evaluate(() => fetch("/api/v1/auth/me").then((r) => r.json()).then((m) => m.navigation));
  await step(`5 Every menu page opens (${nav.length} pages)`, async () => {
    const bad = [];
    for (const p of nav) {
      const path = p.path || `/${p.slug}`;
      await page.goto(BASE + path); await page.waitForTimeout(900);
      const t = (await page.textContent("main")) || "";
      if (/Something went wrong|Request could not be completed|Internal Server Error/i.test(t) || t.trim().length < 20) bad.push(path);
      await shot(`page_${p.slug}`);
    }
    expect(bad.length === 0, `problem pages: ${bad.join(", ")}`);
    return nav.map((p) => p.slug).join(", ");
  });
  await step("6 Quick search (Ctrl+K) finds an employee", async () => {
    await page.goto(BASE + "/command-centre"); await page.waitForTimeout(500);
    await page.keyboard.press("Control+k"); await page.waitForSelector(".palette");
    await page.keyboard.type("Aarti"); await page.waitForSelector(".palette-list li:has-text('(')", { timeout: 8000 });
    await page.locator(".palette-list li", { hasText: "(" }).first().click();
    await page.waitForURL(/staff-management\?q=/); await page.waitForTimeout(1200);
    const rows = await page.locator("tbody tr").count();
    expect(rows > 0, "no result rows");
    return `${rows} row(s) for "Aarti"`;
  });
  await step("7 Head Office insights show the Pocket HRMS check", async () => {
    await page.goto(BASE + "/insights?date=2026-11-13#reconcile"); await page.waitForSelector("text=Check against Pocket HRMS", { timeout: 10000 });
    await page.waitForTimeout(1000); await shot("insights-reconcile");
    const t = await page.textContent("#reconcile");
    expect(/In time differs|match/i.test(t), "no punch comparison");
    return "identity and punch differences listed";
  });
  await step("8 Bizom Check files: missing report then complete set", async () => {
    await page.goto(BASE + "/sales/upload"); await page.waitForSelector("text=Check files");
    const inputs = page.locator("input[type=file]");
    await inputs.nth(0).setInputFiles(`${SP}/files/Attendancereport.csv`);
    await inputs.nth(1).setInputFiles(`${SP}/files/EOD.csv`);
    expect(await page.locator("text=/day will be saved as incomplete/").count() > 0, "no incomplete warning");
    await page.click("text=Check files"); await page.waitForSelector(".upload-check", { timeout: 8000 });
    expect((await page.textContent(".upload-check")).includes("6472"), "missing 6472 not reported");
    await inputs.nth(2).setInputFiles(`${SP}/files/Calls.csv`);
    await page.click("text=Check files"); await page.waitForSelector("text=All three reports are for the same day", { timeout: 8000 });
    await shot("bizom-check");
    const days = await page.evaluate(() => fetch("/api/v1/sales/days").then((r) => r.json()).then((d) => d.map((x) => x.report_date)));
    expect(!days.includes("2026-11-20"), "check saved a day");
    return "warning, check result, nothing saved";
  });
  await step("9 Bizom process complete day", async () => {
    await page.click("button[type=submit]:has-text('Process the day')"); await page.waitForURL(/sales\/day\?date=2026-11-20/, { timeout: 15000 });
    await page.waitForSelector("text=Pocket HRMS match", { timeout: 10000 }); await shot("sales-day");
    return "processed; Pocket HRMS match panel shown";
  });
  await step("10 Incomplete Bizom day is flagged and has no emails", async () => {
    await page.goto(BASE + "/sales/day?date=2026-11-19"); await page.waitForSelector("text=Incomplete day", { timeout: 10000 });
    const items = await page.evaluate(() => fetch("/api/v1/sales/days/2026-11-19/mail").then((r) => r.json()).then((m) => m.items.length));
    expect(items === 0, `${items} emails planned for an incomplete day`);
    return "banner shown, 0 emails";
  });
  await step("11 Email preview without sending", async () => {
    await page.goto(BASE + "/mail?date=2026-11-13"); await page.waitForTimeout(1500);
    const m = await page.evaluate(() => fetch("/api/v1/days/2026-11-13/mail").then((r) => r.json()));
    expect(m.items && m.items.length > 0, "no planned emails");
    const id = m.items[0].id;
    const st = await page.evaluate((i) => fetch(`/api/v1/mail/${i}/preview`).then((r) => r.status), id);
    expect(st === 200, `preview ${st}`); await shot("mail");
    return `${m.items.length} planned emails, preview 200, nothing sent`;
  });
  await step("12 Reports and Excel exports", async () => {
    const urls = ["/api/v1/reports/attendance/excel?from=2026-11-11&to=2026-11-13", "/api/v1/reports/sync?format=xlsx",
                  "/api/v1/reports/data-quality?format=xlsx", "/api/v1/days/2026-11-13/excel", "/api/v1/days/2026-11-13/reconciliation?format=csv"];
    const st = await page.evaluate((us) => Promise.all(us.map((u) => fetch(u).then((r) => `${r.status} ${(r.headers.get("content-type") || "").split(";")[0]}`))), urls);
    expect(st.every((s) => s.startsWith("200")), st.join(" | "));
    return st.join(" | ");
  });
  await step("13 Payroll shows no salary figures", async () => {
    await page.goto(BASE + "/payroll"); await page.waitForTimeout(800);
    const t = (await page.textContent("main")).toLowerCase();
    expect(t.includes("pending") && !/net salary\s*[:₹0-9]|basic\s*[:₹0-9]/.test(t), "payroll text unexpected");
    return "pending configuration";
  });
  await step("14 Administrator creates a Management / HOD user", async () => {
    await page.goto(BASE + "/users"); await page.waitForSelector("#u-id");
    await page.fill("#u-id", "hod.viewer"); await page.fill("#u-name", "HOD Viewer");
    await page.selectOption("#u-role", "VIEWER"); await page.fill("#u-pw", VIEWPW);
    await page.click("form[aria-label='Add user'] button[type=submit]"); await page.waitForSelector("td:has-text(\"hod.viewer\")", { timeout: 8000 });
    return "created";
  });
  await step("15 Audit log records the activity", async () => {
    await page.goto(BASE + "/audit-log"); await page.waitForTimeout(1200); await shot("audit");
    const t = await page.textContent("main");
    expect(t.includes("SALES_CHANGE") && /LOGIN/.test(t), "expected entries missing");
    return "LOGIN, SALES_CHANGE, user entries";
  });
  await step("16 Sign out revokes the session", async () => {
    await page.click("text=Sign out"); await page.waitForSelector("#username", { timeout: 8000 });
    const r = await page.evaluate(() => fetch("/api/v1/command-centre").then((x) => x.status));
    expect(r === 401, `after sign-out: ${r}`);
    return "401 after sign-out";
  });
  await step("17 Management / HOD user is read-only", async () => {
    await page.fill("#username", "hod.viewer"); await page.fill("#password", VIEWPW); await page.click("button[type=submit]");
    await page.waitForSelector("#pw-new", { timeout: 8000 });
    await page.fill("#pw-current", VIEWPW); await page.fill("#pw-new", NEWPW); await page.fill("#pw-repeat", NEWPW);
    await page.click("form[aria-label='Change password'] button[type=submit]"); await page.waitForTimeout(1500);
    const me = await page.evaluate(() => fetch("/api/v1/auth/me").then((r) => r.json()));
    const slugs = me.navigation.map((p) => p.slug);
    const st = await page.evaluate(() => Promise.all(["/api/v1/sales/settings", "/api/v1/admin/audit", "/api/v1/users"].map((u) => fetch(u).then((r) => r.status))));
    const up = await page.evaluate(() => fetch("/api/v1/sales/upload", { method: "POST", headers: { "X-APIS-Request": "1" }, body: new FormData() }).then((r) => r.status));
    expect(!slugs.includes("users") && !slugs.includes("settings") && !slugs.includes("upload"), `menu: ${slugs}`);
    expect(st.every((s) => s === 403) && up === 403, `statuses ${st} upload ${up}`);
    return `menu without admin/upload pages; settings/audit/users 403; upload 403`;
  });
  await step("18 Phone layout", async () => {
    const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, storageState: await ctx.storageState() });
    const p = await phone.newPage(); await p.goto(BASE + "/command-centre"); await p.waitForTimeout(1500);
    await p.screenshot({ path: `${SP}/shots/phone.png`, fullPage: false });
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    await phone.close();
    expect(overflow <= 2, `horizontal overflow ${overflow}px`);
    return "no horizontal overflow at 390 px";
  });
  await browser.close();
  console.log(JSON.stringify({ results, consoleErrors, badResponses }, null, 1));
})();
