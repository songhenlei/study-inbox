const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const script = fs.readFileSync(path.join(__dirname, "../app/src/main/assets/read-groups.js"), "utf8");

function page(response, origin = "https://www.yooc.me", pathname = "/dashboard/mygroup") {
  const requests = [];
  const location = { origin, pathname };
  let listener;
  const window = {
    addEventListener(name, fn) { listener = fn; },
    removeEventListener(name, fn) { if (listener === fn) listener = null; }
  };
  const started = vm.runInNewContext(script, {
    window, location, AbortController, setTimeout() {}, clearTimeout() {},
    async fetch(url, options) {
      requests.push({url, options});
      if (response instanceof Error) throw response;
      return response;
    }
  });
  return {
    started, requests, location,
    async read(source = null) {
      let reply;
      const port = { postMessage(s) { reply = JSON.parse(s); }, close() {} };
      if (listener) await listener({source, data: "inbox.readGroups", ports: [port]});
      return reply;
    }
  };
}
const json = data => ({ok: true, status: 200, text: async () => JSON.stringify(data)});

test("reads one page once and returns only id and plain text", async () => {
  const p = page(json({items: [
    {url: "/group/123", title: "课程 <b>课程甲</b>", extra: "ignored"},
    {url: "https://www.yooc.me/group/234/homeworks", title: "课程乙"}
  ]}));
  assert.equal(p.started, true);
  assert.equal(p.requests.length, 0);
  assert.deepEqual(await p.read(), {groups: [{id: "123", name: "课程甲"}, {id: "234", name: "课程乙"}]});
  assert.equal(await p.read(), undefined);
  assert.equal(p.requests.length, 1);
  const {url, options} = p.requests[0];
  assert.match(url, /^\/group\/joined\?_=\d+&page=1$/);
  assert.equal(options.credentials, "same-origin");
  assert.equal(options.mode, "same-origin");
  assert.equal(options.redirect, "manual");
  assert.equal(options.method, "GET");
});

test("rejects lookalike origins, wrong paths and foreign messages", async () => {
  for (const [origin, path] of [["https://www.yooc.me.invalid"], ["http://www.yooc.me"],
      ["https://www.yiban.cn"], ["https://www.yooc.me", "/login"]]) {
    const p = page(null, origin, path);
    assert.equal(p.started, false);
    assert.equal(await p.read(), undefined);
  }
  const p = page(null);
  assert.equal(await p.read({}), undefined);
  p.location.pathname = "/login";
  assert.equal(await p.read(), undefined);
  assert.equal(p.requests.length, 0);
});

test("an explicit empty items array is a successful empty page", async () => {
  assert.deepEqual(await page(json({items: []})).read(), {groups: []});
});

test("login page, access denied and redirects request reauthentication", async () => {
  for (const response of [{ok: true, text: async () => " <html>login"}, {status: 401},
      {status: 403}, {type: "opaqueredirect"}]) {
    assert.deepEqual(await page(response).read(), {error: "login"});
  }
});

test("network errors and throttling are not empty results and never retry", async () => {
  for (const response of [new Error("offline"), {status: 429}, {status: 503}]) {
    const p = page(response);
    assert.deepEqual(await p.read(), {error: "network"});
    assert.equal(p.requests.length, 1);
  }
});

test("unknown JSON, malformed rows and oversized pages are rejected", async () => {
  for (const data of [{}, null, {items: [null]}, {items: new Array(101).fill({})},
      {items: [{title: "x", url: "https://example.org/group/1"}]}, {items: "none"}]) {
    assert.deepEqual(await page(json(data)).read(), {error: "format"});
  }
  assert.deepEqual(await page({ok: true, text: async () => "bad JSON"}).read(), {error: "format"});
});
