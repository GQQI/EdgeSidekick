"""Chromium error pages and host tabs must never poison browser sessions."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

from metateam.browser.actions.helpers import BrowserActionHelpersMixin
from metateam.browser.nav import navigate as nav_mod
from metateam.browser.nav.navigate import BrowserNavigateMixin
from metateam.services.browser_sandbox import is_browser_error_url


class _Params:
    def __init__(self, *args, **kwargs) -> None:
        del args, kwargs


def test_is_browser_error_url() -> None:
    assert is_browser_error_url("chrome-error://chromewebdata/")
    assert is_browser_error_url(" CHROME-ERROR://chromewebdata/ ")
    assert not is_browser_error_url("http://127.0.0.1:5173/login")
    assert not is_browser_error_url("")


def test_live_url_keeps_last_real_page() -> None:
    helper = BrowserActionHelpersMixin()
    failed = SimpleNamespace(url="chrome-error://chromewebdata/")
    assert (
        helper._live_url(failed, {"url": "http://127.0.0.1:5173/login"})
        == "http://127.0.0.1:5173/login"
    )
    good = SimpleNamespace(url="http://127.0.0.1:5173/home")
    assert helper._live_url(good, {"url": "http://127.0.0.1:5173/login"}) == good.url


class _TabsHost(BrowserNavigateMixin):
    def _page_alive(self, page) -> bool:
        return True


def test_cdp_tabs_hide_the_workbench_renderer() -> None:
    guest = SimpleNamespace(url="http://127.0.0.1:5173/login")
    shell = SimpleNamespace(url="http://127.0.0.1:8787/")
    other = SimpleNamespace(url="http://127.0.0.1:8080/report")
    ctx = SimpleNamespace(pages=[shell, guest, other])
    for page in (guest, shell, other):
        page.context = ctx

    host = _TabsHost()
    assert host._context_pages({"page": guest, "cdp": True}) == [guest, other]
    assert host._context_pages({"page": guest, "cdp": False}) == [shell, guest, other]


class _FakePage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.gotos: list[str] = []

    async def go_back(self, timeout: int = 0, wait_until: str = "") -> None:
        del timeout, wait_until
        self.url = "chrome-error://chromewebdata/"
        raise RuntimeError(
            'Page.goto: net::ERR_ABORTED at chrome-error://chromewebdata/'
        )

    async def goto(self, url: str, **kwargs) -> None:
        del kwargs
        self.gotos.append(url)
        self.url = url

    async def wait_for_load_state(self, *args, **kwargs) -> None:
        del args, kwargs


class _Sandbox(BrowserNavigateMixin, BrowserActionHelpersMixin):
    def __init__(self, page: _FakePage, sess: dict) -> None:
        self._lock = threading.RLock()
        self._sessions = {"u": sess}
        self.page = page

    def _lane_uid(self, user_id=None, lane=None) -> str:
        del user_id, lane
        return "u"

    def _alive_page(self, uid: str):
        del uid

        async def _get():
            return self.page

        return _get()

    async def _goto_page(self, page: _FakePage, url: str) -> None:
        await page.goto(url)


def _run_go_back(monkeypatch, page: _FakePage, sess: dict) -> dict:
    monkeypatch.setattr(nav_mod._WORKER, "call", lambda fn, timeout=None: asyncio.run(fn()))
    return _Sandbox(page, sess).go_back()


def test_go_back_skips_error_entries_and_restores_the_page(monkeypatch) -> None:
    home = "http://127.0.0.1:5173/login"
    cart = "http://127.0.0.1:5173/cart"
    page = _FakePage(cart)
    sess = {
        "page": page,
        "url": cart,
        "history": ["chrome-error://chromewebdata/", home],
    }
    out = _run_go_back(monkeypatch, page, sess)
    assert out["ok"] is True
    assert out["url"] == home
    assert page.url == home
    assert sess["url"] == home
    assert "chrome-error" not in page.gotos


def test_go_back_cleans_the_error_when_no_entry_works(monkeypatch) -> None:
    cart = "http://127.0.0.1:5173/cart"
    page = _FakePage(cart)
    sess = {
        "page": page,
        "url": cart,
        "history": ["chrome-error://chromewebdata/"],
    }
    out = _run_go_back(monkeypatch, page, sess)
    assert out["ok"] is False
    assert "Page.goto" not in out["error"]
    assert "browser_navigate" in out["hint"]
    # The live panel is put back on the real page, not left on chrome-error://.
    assert page.url == cart
    assert sess["url"] == cart
