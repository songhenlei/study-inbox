// Called only by the foreground "读取课群" button. The session stays in WebView.
(() => {
  const atDashboard = () => location.origin === "https://www.yooc.me"
    && /^\/dashboard\/mygroup\/?$/.test(location.pathname);
  if (!atDashboard()) return false;

  async function read(event) {
    if (event.data !== "inbox.readGroups" || !event.ports[0] || !atDashboard()
        || (event.source && event.source !== window)) return;
    window.removeEventListener("message", read);
    const port = event.ports[0];
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    let result;
    try {
      const response = await fetch("/group/joined?_=" + Date.now() + "&page=1", {
        method: "GET", credentials: "same-origin", mode: "same-origin", cache: "no-store",
        redirect: "manual", signal: controller.signal
      });
      if (response.type === "opaqueredirect" || [401, 403].includes(response.status)) {
        result = {error: "login"};
      } else if (!response.ok) {
        result = {error: "network"};
      } else {
        const body = await response.text();
        if (body.trim().startsWith("<")) {
          result = {error: "login"};
        } else {
          let json;
          try { json = JSON.parse(body); } catch (_) { /* Unexpected response. */ }
          const items = json && json.items;
          if (!Array.isArray(items) || items.length > 100) {
            result = {error: "format"};
          } else {
            const groups = [];
            for (const item of items) {
              const id = item && typeof item.url === "string" &&
                item.url.match(/^(?:https?:\/\/www\.yooc\.me)?\/group\/([0-9]{1,20})(?:[/?#]|$)/);
              if (!id || typeof item.title !== "string") continue;
              const name = item.title.replace(/<[^>]*>/g, "").replace(/^\s*课程\s+/, "")
                .trim().slice(0, 100);
              groups.push({id: id[1], name: name || "课群 " + id[1]});
            }
            result = groups.length === items.length ? {groups} : {error: "format"};
          }
        }
      }
    } catch (_) {
      result = {error: "network"};
    } finally {
      clearTimeout(timeout);
    }
    port.postMessage(JSON.stringify(result));
    port.close();
  }

  window.addEventListener("message", read);
  setTimeout(() => window.removeEventListener("message", read), 15000);
  return true;
})()
