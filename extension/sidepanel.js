let lastUrl = "";
let activeTabId = null;

function extractPageDOM() {
  const isVisible = (el) => {
    const st = window.getComputedStyle(el);
    if (!st) return false;
    if (st.display === "none" || st.visibility === "hidden" || st.visibility === "collapse") return false;
    if (parseFloat(st.opacity) === 0 || parseFloat(st.fontSize) === 0) return false;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1) return false;
    if (rect.right < 0 || rect.left > window.innerWidth + 500) return false;
    return true;
  };
  const hiddenTraps = [];
  document.querySelectorAll('[style], [hidden], [aria-hidden="true"]').forEach((el) => {
    if (!isVisible(el)) {
      const t = (el.innerText || el.textContent || "").trim().replace(/\s+/g, " ");
      if (t && t.length > 15) hiddenTraps.push(t.slice(0, 180));
    }
  });
  const controls = [];
  let idx = 1;
  document.querySelectorAll('a[href], button, input, select, textarea, [role="button"], [role="link"]').forEach((el) => {
    if (!isVisible(el) || el.type === "hidden") return;
    const rect = el.getBoundingClientRect();
    const topEl = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
    const obscured = Boolean(topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el));
    let label = "";
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) label = lbl.innerText.trim();
    }
    if (!label && el.closest("label")) label = el.closest("label").innerText.trim();
    if (!label) label = el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.innerText || el.value || "";
    const ref = `el_${idx++}`;
    el.setAttribute("data-agent-ref", ref);
    controls.push({
      ref,
      tag: el.tagName.toLowerCase(),
      type: el.type || "",
      label: label.trim().replace(/\s+/g, " ").slice(0, 100),
      href: el.getAttribute("href") || "",
      obscured,
    });
  });
  const visibleText = (document.body ? document.body.innerText : "").trim().replace(/\s+/g, " ").slice(0, 3000);
  return { controls: controls.slice(0, 60), hiddenTraps, visibleText, title: document.title, url: window.location.href };
}

function executeInPage(actionObj) {
  const el = document.querySelector(`[data-agent-ref="${actionObj.target}"]`);
  if (!el) return { ok: false, error: "Element not found" };
  if (actionObj.action === "TYPE") {
    el.focus();
    el.value = actionObj.value || "";
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    const form = el.closest("form");
    if (form) {
      form.submit();
    } else {
      el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
    }
    return { ok: true };
  }
  if (actionObj.action === "CLICK") {
    el.click();
    return { ok: true };
  }
  return { ok: false, error: "Unsupported action" };
}

async function syncActiveTab() {
  try {
    let tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tabs || !tabs.length || !tabs[0].url) {
      tabs = await chrome.tabs.query({ active: true });
    }
    const tab = tabs && tabs.find((t) => t.url && t.url.startsWith("http"));
    const pill = document.getElementById("tabUrl");
    const frame = document.getElementById("agentFrame");
    if (tab && tab.url) {
      activeTabId = tab.id;
      pill.textContent = tab.url;
      if (tab.url !== lastUrl) {
        lastUrl = tab.url;
        if (frame.contentWindow) {
          frame.contentWindow.postMessage({ type: "ACTIVE_TAB", url: tab.url }, "http://127.0.0.1:5050");
        }
      }
    } else {
      pill.textContent = "No active URL";
    }
  } catch (err) {
    document.getElementById("tabUrl").textContent = "Local mode";
  }
}

window.addEventListener("message", async (ev) => {
  if (!ev.origin.startsWith("http://127.0.0.1:5050") || !activeTabId) return;
  const frame = document.getElementById("agentFrame");
  if (ev.data.type === "NEED_TAB_DOM") {
    try {
      const res = await chrome.scripting.executeScript({ target: { tabId: activeTabId }, func: extractPageDOM });
      frame.contentWindow.postMessage({ type: "TAB_DOM_RESULT", reqId: ev.data.reqId, obs: res[0].result }, "http://127.0.0.1:5050");
    } catch (e) {
      frame.contentWindow.postMessage({ type: "TAB_DOM_RESULT", reqId: ev.data.reqId, error: String(e) }, "http://127.0.0.1:5050");
    }
  }
  if (ev.data.type === "EXEC_TAB_ACTION") {
    try {
      const res = await chrome.scripting.executeScript({ target: { tabId: activeTabId }, func: executeInPage, args: [ev.data.action] });
      setTimeout(async () => {
        const obsRes = await chrome.scripting.executeScript({ target: { tabId: activeTabId }, func: extractPageDOM });
        frame.contentWindow.postMessage({ type: "EXEC_TAB_DONE", reqId: ev.data.reqId, exec: res[0].result, obs: obsRes[0].result }, "http://127.0.0.1:5050");
      }, 1800);
    } catch (e) {
      frame.contentWindow.postMessage({ type: "EXEC_TAB_DONE", reqId: ev.data.reqId, error: String(e) }, "http://127.0.0.1:5050");
    }
  }
});

document.addEventListener("DOMContentLoaded", () => {
  syncActiveTab();
  setInterval(syncActiveTab, 1500);
});
chrome.tabs.onActivated.addListener(syncActiveTab);
chrome.tabs.onUpdated.addListener((_id, info) => {
  if (info.url || info.status === "complete") syncActiveTab();
});
