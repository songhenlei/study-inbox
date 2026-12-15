// 在项目根目录运行 node tests/check_grades_ui.cjs。复用 Windows 虚拟环境里的 Playwright 和本机 Chrome。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("../.venv/Lib/site-packages/playwright/driver/package");

async function checkGrades() {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({ offline: true, viewport: { width: 1380, height: 900 } });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) => route.abort());
    await page.setContent(fs.readFileSync("web/index.html", "utf8"));
    await page.evaluate(() => {
      window.scores = [{ course: "Old", score: 70 }];
      window.fetch = async (url) => {
        let data = [];
        if (url.endsWith("/api/adapters")) data = [{ platform: "yuketang", logged_in: true }];
        if (url.endsWith("/api/ignore")) data = { items: [] };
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
    await page.locator("#sync-button").click();
    await check(2, ["New", "Next"]);
    await page.evaluate(() => { window.scores = []; return loadTasks(); });
    await check(0, []);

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
