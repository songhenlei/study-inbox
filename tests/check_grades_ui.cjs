// 在项目根目录运行 node tests/check_grades_ui.cjs。复用 Windows 虚拟环境里的 Playwright 和本机 Chrome。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || "../.venv/Lib/site-packages/playwright/driver/package");

async function checkGrades() {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({ offline: true, viewport: { width: 1380, height: 900 } });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) => route.abort());
    await page.setContent(fs.readFileSync("web/index.html", "utf8"));
    await page.addStyleTag({ path: "web/style.css" });
    await page.addStyleTag({ path: "web/timetable.css" });
    await page.evaluate(() => {
      window.scores = [{ source: "yuketang", course: "Old", score: 70 }];
      window.summary = null;
      window.fetch = async (url) => {
        let data = [];
        if (url.endsWith("/api/adapters")) data = [{ platform: "yuketang", logged_in: true }];
        if (url.endsWith("/api/ignore")) data = { items: [] };
        if (url.endsWith("/api/academic-summary")) data = { source: "jw", summary: window.summary };
        if (url.endsWith("/api/sync/yuketang")) {
          window.scores = [
            { source: "jw", course: "New", score: 75, max_score: 100, gpa: "2.50", credit: "2.0", gpa_credit: "5.00" },
            { source: "jw", course: '<img src=x onerror="window.gradeXss=true">', score: 80 },
            { source: "mooc", course: "Platform", score: 95 },
            { source: "chaoxing", course: "Chaoxing", score: 90 },
            { source: "jw", course: "Zero", score: 0 },
          ];
          data = { platform: "yuketang", synced: 0 };
        }
        if (url.endsWith("/api/grades")) {
          data = window.scores;
          if (window.delayNext) {
            window.delayNext = false;
            await new Promise((resolve) => { window.finishRequest = resolve; });
          }
        }
        return Response.json(data);
      };
    });
    await page.addScriptTag({ path: "web/app.js" });
    async function check(count, titles) {
      await page.waitForFunction((n) => document.querySelector('[data-tab-count="grades"]').textContent === String(n), count);
      assert.deepEqual(await page.locator(".grade-card h3").allTextContents(), titles);
    }

    await page.locator('.side-item[data-tab="grades"]').click();
    await check(0, []);
    await page.getByText("教务暂未公布课程成绩").waitFor();
    const summaryCard = page.locator('[aria-label="教务官方学业汇总"]');
    assert.equal(await summaryCard.count(), 0);

    await page.evaluate(() => {
      window.summary = {
        gpa: "3.99", earned_credits: "4.0", required_credits: "163.0",
        scope: "当前所有课程", fetched_at: "2040-01-01T00:00:00",
      };
      return refreshGradesCount();
    });
    await summaryCard.waitFor();
    assert.equal(await summaryCard.locator("h2").innerText(), "教务官方");
    assert.equal(await summaryCard.locator(".grade-summary-value").innerText(), "3.99");
    assert.match(await summaryCard.innerText(), /平均学分绩点（当前所有课程）/);
    assert.match(await summaryCard.innerText(), /已获学分 \/ 要求学分/);
    assert.match(await summaryCard.innerText(), /4\.0\s*\/\s*163\.0/);
    assert.match(await summaryCard.innerText(), /获取于 2040-01-01 00:00:00/);
    const progress = summaryCard.getByRole("progressbar");
    assert.equal(await progress.evaluate((bar) => bar.position), 4 / 163);

    await page.locator("#sync-button").click();
    await check(2, ["New", '<img src=x onerror="window.gradeXss=true">']);
    const meta = await page.locator(".grade-card .card-meta").first().innerText();
    assert.match(meta, /成绩 75 \/ 100/);
    assert.match(meta, /绩点 2\.5/);
    assert.match(meta, /学分绩点 5\.0/);
    assert.match(meta, /学分 2\.0/);
    assert.equal(await page.getByText("成绩以教务官网为准").count(), 0);
    assert.equal(await page.locator('[aria-label="成绩与绩点来源说明"]').count(), 0);
    assert.equal(await page.getByText("平台成绩（非教务官方，仅供参考）").count(), 0);

    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 720 });
      assert.equal(await page.evaluate(() =>
        document.documentElement.scrollWidth <= innerWidth &&
        [...document.querySelectorAll(".grade-summary, .grade-card")].every((card) =>
          card.scrollWidth <= card.clientWidth && card.getBoundingClientRect().right <= innerWidth)
      ), true, `grades overflow at ${width}px`);
    }
    await page.setViewportSize({ width: 1380, height: 900 });
    await page.evaluate(() => {
      window.summary.earned_credits = "200";
      return refreshGradesCount();
    });
    assert.equal(await progress.evaluate((bar) => bar.position), 1);
    await page.evaluate(() => {
      window.summary.required_credits = null;
      window.summary.scope = '<svg onload="window.gradeXss=true">';
      return refreshGradesCount();
    });
    await summaryCard.getByText("—", { exact: true }).waitFor();
    assert.equal(await progress.count(), 0);
    assert.match(await summaryCard.innerText(), /<svg onload=/);
    assert.equal(await page.locator(".grade-summary svg, .grade-card img").count(), 0);
    assert.equal(await page.evaluate(() => window.gradeXss), undefined);
    await page.evaluate(() => { window.scores = []; return loadTasks(); });
    await check(0, []);
    await page.getByText("教务暂未公布课程成绩").waitFor();
    assert.equal(await summaryCard.count(), 1);

    // 旧请求可以更新角标，但不能覆盖已切换的作业页，也不能覆盖更新的响应。
    await page.evaluate(() => {
      window.scores = [{ source: "jw", course: "Late", score: 91 }];
      window.delayNext = true;
      window.pending = refreshGradesCount();
    });
    await page.locator('.side-item[data-tab="homework"]').click();
    await page.evaluate(() => { window.finishRequest(); return window.pending; });
    await check(1, []);
    await page.evaluate(() => {
      window.delayNext = true;
      window.pending = refreshGradesCount();
      window.scores = [];
      return refreshGradesCount();
    });
    await page.evaluate(() => { window.finishRequest(); return window.pending; });
    await check(0, []);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

process.exitCode = 1;
checkGrades().then(() => {
  console.log("Grades UI checks passed");
  process.exitCode = 0;
}).catch(console.error);
