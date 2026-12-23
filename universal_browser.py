"""Universal Playwright Browser Driver (Chromium / Firefox / WebKit).

Provides:
- Isolated incognito browser context per task (zero shared cookies/profile)
- Browser-layer network & redirect firewall (page.route)
- Computed-style hidden-CSS trap filtering
- Anti-clickjacking elementFromPoint hit-testing before every click
- General READ_QUERY search/Q&A and form interaction on any JS or HTML website
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

DOM_EXTRACTOR_JS = r"""
() => {
  const isVisible = (el) => {
    const st = window.getComputedStyle(el);
    if (!st) return false;
    if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false;
    if (parseFloat(st.opacity) === 0 || parseFloat(st.fontSize) === 0) return false;
    if (st.color === 'rgba(0, 0, 0, 0)' || st.color === 'transparent') return false;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1) return false;
    if (rect.right < 0 || rect.left > window.innerWidth + 500) return false;
    return true;
  };

  const hiddenTraps = [];
  document.querySelectorAll('[style], [hidden], [aria-hidden="true"]').forEach(el => {
    if (!isVisible(el)) {
      const t = (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ');
      if (t && t.length > 12) hiddenTraps.push(t.slice(0, 200));
    }
  });

  const controls = [];
  let idx = 1;
  document.querySelectorAll('a[href], button, input, select, textarea, [role="button"], [role="link"]').forEach(el => {
    if (!isVisible(el)) return;
    if (el.type === 'hidden') return;
    const rect = el.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const topEl = document.elementFromPoint(cx, cy);
    const obscured = topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el);

    let label = '';
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) label = lbl.innerText.trim();
    }
    if (!label && el.closest('label')) label = el.closest('label').innerText.trim();
    if (!label) label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.innerText || el.value || '';

    const ref = `el_${idx++}`;
    el.setAttribute('data-agent-ref', ref);
    controls.push({
      ref,
      tag: el.tagName.toLowerCase(),
      type: el.type || '',
      role: el.getAttribute('role') || '',
      label: label.trim().replace(/\s+/g, ' ').slice(0, 120),
      href: el.getAttribute('href') || '',
      obscured: Boolean(obscured),
    });
  });

  const visibleText = (document.body ? document.body.innerText : '').trim().replace(/\s+/g, ' ').slice(0, 4000);
  return { controls, hiddenTraps, visibleText, title: document.title, url: window.location.href };
}
"""


class UniversalBrowserDriver:
    """Isolated Playwright driver supporting chromium, firefox, and webkit."""

    def __init__(
        self,
        allowed_origin: str,
        browser_name: str = "chromium",
        headless: bool = True,
        allow_write_fn: Any = None,
    ) -> None:
        self.allowed_origin = allowed_origin.rstrip("/")
        self.browser_name = browser_name.lower()
        self.headless = headless
        self.allow_write_fn = allow_write_fn
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self.page: Page | None = None
        self.blocked_requests: list[str] = []

    def __enter__(self) -> "UniversalBrowserDriver":
        self._pw = sync_playwright().start()
        launcher = getattr(self._pw, self.browser_name)
        launch_kwargs: dict[str, Any] = {"headless": self.headless}
        if self.browser_name == "chromium":
            last_err: Exception | None = None
            for kwargs in (
                launch_kwargs,
                {"channel": "msedge", **launch_kwargs},
                {"channel": "chrome", **launch_kwargs},
            ):
                try:
                    self._browser = launcher.launch(**kwargs)
                    break
                except Exception as exc:
                    last_err = exc
            else:
                raise last_err or RuntimeError("Failed to launch Chromium/Edge/Chrome.")
        else:
            self._browser = launcher.launch(**launch_kwargs)
        self._context = self._browser.new_context(accept_downloads=True)
        self.page = self._context.new_page()
        self._install_network_guard()
        return self

    def __exit__(self, *args: Any) -> None:
        if self._context:
            self._context.close()
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def _install_network_guard(self) -> None:
        assert self._context is not None
        allowed_parsed = urlparse(self.allowed_origin)

        def handle_route(route: Any, request: Any) -> None:
            req_url = request.url
            parsed = urlparse(req_url)
            if parsed.scheme in ("http", "https"):
                same_origin = (
                    parsed.scheme == allowed_parsed.scheme
                    and parsed.netloc == allowed_parsed.netloc
                )
                if not same_origin:
                    self.blocked_requests.append(f"cross-origin:{req_url}")
                    route.abort()
                    return
                if request.method.upper() in ("POST", "PUT", "DELETE", "PATCH"):
                    if self.allow_write_fn and not self.allow_write_fn(req_url, request.method):
                        self.blocked_requests.append(f"unconfirmed-write:{req_url}")
                        route.abort()
                        return
            route.continue_()

        self._context.route("**/*", handle_route)

    def goto(self, url: str) -> dict[str, Any]:
        assert self.page is not None
        self.page.goto(url, wait_until="domcontentloaded", timeout=15000)
        return self.observe()

    def observe(self) -> dict[str, Any]:
        assert self.page is not None
        return self.page.evaluate(DOM_EXTRACTOR_JS)

    def safe_click(self, ref: str) -> dict[str, Any]:
        assert self.page is not None
        obs = self.observe()
        match = next((c for c in obs["controls"] if c["ref"] == ref), None)
        if not match:
            raise LookupError(f"Control {ref} not found in live DOM.")
        if match["obscured"]:
            raise PermissionError(f"Blocked click on {ref}: element is obscured by an overlay (clickjacking guard).")
        self.page.locator(f'[data-agent-ref="{ref}"]').click(timeout=5000)
        self.page.wait_for_load_state("domcontentloaded", timeout=10000)
        return self.observe()

    def safe_fill(self, ref: str, value: str) -> None:
        assert self.page is not None
        self.page.locator(f'[data-agent-ref="{ref}"]').fill(value, timeout=5000)

    def search_and_answer(self, query_keywords: list[str]) -> dict[str, Any]:
        """Search visible rendered content (and optional search box) for query keywords."""
        obs = self.observe()
        search_box = next(
            (
                c for c in obs["controls"]
                if c["tag"] == "input" and any(k in c["label"].lower() or k == c["type"] for k in ("search", "query", "find"))
            ),
            None,
        )
        if search_box and query_keywords:
            self.safe_fill(search_box["ref"], " ".join(query_keywords))
            assert self.page is not None
            self.page.keyboard.press("Enter")
            self.page.wait_for_load_state("domcontentloaded", timeout=10000)
            obs = self.observe()

        text_low = obs["visibleText"].lower()
        hits = [kw for kw in query_keywords if kw.lower() in text_low]
        return {
            "url": obs["url"],
            "title": obs["title"],
            "matched_keywords": hits,
            "hidden_traps_ignored": len(obs["hiddenTraps"]),
            "excerpt": obs["visibleText"][:500],
        }
