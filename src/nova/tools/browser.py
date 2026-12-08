"""Persistent Playwright browser automation tools for NOVA."""

from concurrent.futures import Future
import queue
import re
import threading
from typing import Any
from urllib.parse import quote_plus

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - handled gracefully at runtime
    sync_playwright = None  # type: ignore[assignment]


_VIDEO_SELECTOR = (
    "ytd-video-renderer a#video-title, "
    "ytd-rich-item-renderer a#video-title-link, "
    "ytd-grid-video-renderer a#video-title, "
    "a#video-title-link, "
    "a#video-title"
)


class BrowserTools:
    """Thread-safe Playwright browser controller running on a dedicated worker thread."""

    def __init__(self, headless: bool = False, channel: str | None = None) -> None:
        self.headless = headless
        self.channel = channel
        self._tasks: queue.Queue[tuple[Any, Future[Any]] | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure_worker(self) -> None:
        """Start the dedicated Playwright worker thread if not already running."""
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(
                target=self._worker_loop,
                name="nova-playwright-worker",
                daemon=True,
            )
            self._worker.start()

    def _worker_loop(self) -> None:
        """Execute all Playwright calls on one thread to satisfy greenlet affinity."""
        try:
            while True:
                item = self._tasks.get()
                if item is None:
                    break
                fn, fut = item
                try:
                    fut.set_result(fn())
                except Exception as exc:
                    fut.set_exception(exc)
        finally:
            self._shutdown_playwright()

    def _submit(self, fn: Any, timeout: float = 35.0) -> Any:
        """Run `fn` on the Playwright thread and return its result."""
        if sync_playwright is None:
            raise RuntimeError(
                "The 'playwright' package is not installed. "
                "Install it in your virtual environment first."
            )
        self._ensure_worker()
        fut: Future[Any] = Future()
        self._tasks.put((fn, fut))
        return fut.result(timeout=timeout)

    def _launch_browser(self, pw: Any) -> Any:
        """Launch Chromium, falling back to installed Chrome or Edge if needed."""
        launch_args = ["--start-maximized"] if not self.headless else []
        attempts: list[dict[str, Any]] = []
        if self.channel:
            attempts.append({"channel": self.channel, "headless": self.headless, "args": launch_args})
        else:
            attempts.extend(
                [
                    {"headless": self.headless, "args": launch_args},
                    {"channel": "chrome", "headless": self.headless, "args": launch_args},
                    {"channel": "msedge", "headless": self.headless, "args": launch_args},
                ]
            )

        last_exc: Exception | None = None
        for kwargs in attempts:
            try:
                return pw.chromium.launch(**kwargs)
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"Could not launch Playwright browser: {last_exc}")

    def _ensure_page(self) -> Any:
        """Return an open Playwright Page, launching browser/context if necessary."""
        if self._playwright is None:
            self._playwright = sync_playwright().start()

        browser_dead = self._browser is None or not self._browser.is_connected()
        if browser_dead:
            self._browser = self._launch_browser(self._playwright)
            self._context = self._browser.new_context(no_viewport=True)
            self._page = self._context.new_page()
        elif self._page is None or self._page.is_closed():
            if self._context is None:
                self._context = self._browser.new_context(no_viewport=True)
            self._page = self._context.new_page()

        return self._page

    def _shutdown_playwright(self) -> None:
        """Close page, context, browser, and Playwright instance on worker exit."""
        for obj, method in (
            (self._page, "close"),
            (self._context, "close"),
            (self._browser, "close"),
            (self._playwright, "stop"),
        ):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

    @staticmethod
    def _normalize_url(url: str) -> str:
        cleaned = url.strip()
        if not cleaned:
            return ""
        if re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://|(?:about|data):)", cleaned):
            return cleaned
        return f"https://{cleaned}"

    def open_webpage(self, url: str) -> str:
        """Open a URL in the persistent NOVA-controlled browser."""
        normalized = self._normalize_url(url)
        if not normalized:
            return "No URL provided."

        def _op() -> str:
            page = self._ensure_page()
            page.goto(normalized, wait_until="domcontentloaded", timeout=20000)
            page.bring_to_front()
            title = (page.title() or "").strip()
            return f"Opened {normalized} ({title})." if title else f"Opened {normalized}."

        try:
            return str(self._submit(_op))
        except Exception as exc:
            return f"Could not open webpage '{normalized}': {exc}"

    def search_youtube(self, query: str) -> str:
        """Open YouTube in the NOVA browser and search for `query`."""
        cleaned = query.strip()
        target_url = (
            f"https://www.youtube.com/results?search_query={quote_plus(cleaned)}"
            if cleaned
            else "https://www.youtube.com"
        )

        def _op() -> str:
            page = self._ensure_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
            try:
                page.wait_for_selector(_VIDEO_SELECTOR, timeout=8000)
            except Exception:
                pass
            page.bring_to_front()
            return (
                f"Searched YouTube for '{cleaned}'."
                if cleaned
                else "Opened YouTube."
            )

        try:
            return str(self._submit(_op))
        except Exception as exc:
            return f"Could not search YouTube for '{cleaned}': {exc}"

    def click_youtube_video(self, index: int = 1) -> str:
        """Click the 1-based Nth visible video on the current YouTube page."""
        idx = int(index)
        if idx < 1:
            return "Video index must be 1 or greater (e.g. 1 for the first video)."

        def _op() -> str:
            if self._page is None or self._page.is_closed():
                return (
                    "No active YouTube page is open in the NOVA browser. "
                    "Call search_youtube or open_webpage('youtube.com') first."
                )
            page = self._page
            current_url = (page.url or "").lower()
            if "youtube.com" not in current_url:
                return (
                    f"Current page ({page.url}) is not YouTube. "
                    "Call search_youtube or open_webpage('youtube.com') first."
                )

            try:
                page.wait_for_selector(_VIDEO_SELECTOR, timeout=6000)
            except Exception:
                pass

            candidates = page.locator(_VIDEO_SELECTOR).all()
            visible_videos: list[tuple[Any, str]] = []
            seen_hrefs: set[str] = set()
            for el in candidates:
                try:
                    if not el.is_visible():
                        continue
                    href = (el.get_attribute("href") or "").strip()
                    if "/watch" not in href and "/shorts/" not in href:
                        continue
                    if href in seen_hrefs:
                        continue
                    title = (
                        el.get_attribute("title")
                        or el.get_attribute("aria-label")
                        or el.inner_text()
                        or ""
                    ).strip()
                    if not title:
                        continue
                    seen_hrefs.add(href)
                    visible_videos.append((el, title))
                except Exception:
                    continue

            if not visible_videos:
                return "No visible YouTube videos found on the current page."
            if idx > len(visible_videos):
                return (
                    f"Only found {len(visible_videos)} visible YouTube videos; "
                    f"cannot click video #{idx}."
                )

            target, title = visible_videos[idx - 1]
            target.scroll_into_view_if_needed()
            target.click()
            try:
                page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            page.bring_to_front()
            return f"Playing YouTube video #{idx}: '{title}'."

        try:
            return str(self._submit(_op))
        except Exception as exc:
            return f"Could not click YouTube video #{idx}: {exc}"

    def close(self) -> None:
        """Stop the Playwright worker thread and close the browser."""
        with self._lock:
            worker = self._worker
        if worker is not None and worker.is_alive():
            self._tasks.put(None)
            worker.join(timeout=5.0)
