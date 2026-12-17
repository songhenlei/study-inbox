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
    await page.evaluate(() => {
      window.scores = [{ source: "yuketang", course: "Old", score: 70 }];
      window.summary = null;
      window.fetch = async (url) => {
        let data = [];
        if (url.endsWith("/api/adapters")) data = [{ platform: "yuketang", logged_in: true }];
        if (url.endsWith("/api/ignore")) data = { items: [] };
        if (url.endsWith("/api/academic-summary")) data = { source: "jw", summary: window.summary };
        if (url.endsWith("/api/sync/yuketang")) {
          window.scores = [{ course: "New", score: 75 }, { course: "Next", score: 80 }, { course: "Zero", score: 0 }];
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
    await check(1, ["Old"]);
    assert.equal(await page.locator('[aria-label="教务官方学业汇总"]').count(), 0);
    const platformMeta = await page.locator(".grade-card .card-meta").innerText();
    assert.match(platformMeta, /平台成绩（非教务官方，仅供参考）/);
    assert.doesNotMatch(platformMeta, /学分|绩点/);

    await page.evaluate(() => {
      window.summary = {
        gpa: "3.99", earned_credits: "12.5", required_credits: "120.0",
        scope: "当前所有课程", fetched_at: "2040-01-01T00:00:00",
      };
      return refreshGradesCount();
    });
    const summaryCard = page.locator('[aria-label="教务官方学业汇总"]');
    await summaryCard.waitFor();
    await page.setViewportSize({ width: 320, height: 720 });
    assert.match(await summaryCard.innerText(), /平均学分绩点 3\.99（当前所有课程）/);
    assert.match(await summaryCard.innerText(), /已获学分 12\.5 \/ 要求 120\.0/);
    assert.match(await summaryCard.innerText(), /获取于 2040-01-01 00:00:00/);
    assert.equal(await summaryCard.evaluate((card) =>
      card.scrollWidth <= card.clientWidth && card.getBoundingClientRect().right <= innerWidth
    ), true);
    console.log(await summaryCard.evaluate((card) => card.outerHTML));
    await page.setViewportSize({ width: 1380, height: 900 });
    await page.locator("#sync-button").click();
    await check(2, ["New", "Next"]);
    await page.evaluate(() => { window.scores = []; return loadTasks(); });
    await check(0, []);
    assert.equal(await summaryCard.count(), 1);

    // 旧请求可以更新角标，但不能覆盖已切换的作业页，也不能覆盖更新的响应。
    await page.evaluate(() => {
      window.scores = [{ course: "Late", score: 91 }];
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
