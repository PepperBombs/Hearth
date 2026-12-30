"""What only a browser can show: cookies, storage, policies and other origins.

A real headless Chrome in front of the real gateway and core. The page is a minimal
one, not the front end. Without a Chrome this is skipped, which means unverified.
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests import web_contract as c
from tests.chrome import Chrome, Page, installed
from tests.harness import Site
from tests.web_harness import Entry

PROGRAM = installed()
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="UNVERIFIED: no headless Chrome found")

# As the contract asks of the front end: the token lives in sessionStorage only.
CLIENT = """
window.api = async (method, path, body) => {
  const headers = {"X-Hearth-CSRF": sessionStorage.getItem("token") || ""};
  const init = {method, headers};
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body || {});
  }
  const reply = await fetch("/api/v1" + path, init);
  const text = await reply.text();
  const data = text ? JSON.parse(text) : null;
  if (path === "/session" && data && data.csrf_token)
    sessionStorage.setItem("token", data.csrf_token);
  return {status: reply.status, data};
};
"""


class Eavesdropper(http.server.BaseHTTPRequestHandler):
    """Some other local service on another port of 127.0.0.1."""

    cookies: list[str] = []

    def do_GET(self) -> None:
        self.cookies.append(self.headers.get("Cookie") or "")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>other</title>")

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def chrome() -> Iterator[Chrome]:
    assert PROGRAM is not None
    made = Chrome(PROGRAM)
    yield made
    made.close()


@pytest.fixture
def entry(tmp_path: Path) -> Entry:
    entry = Entry(Site(tmp_path), tmp_path)
    (entry.web / "index.html").write_text(
        '<!doctype html><title>Hearth</title><script src="/client.js"></script><body>page</body>'
    )
    (entry.web / "client.js").write_text(CLIENT)
    entry.start()
    return entry


def api(page: Page, method: str, path: str, body: object = None) -> tuple[int, object]:
    found = page.run(f"api({json.dumps(method)}, {json.dumps(path)}, {json.dumps(body)})")
    return found["status"], found["data"]


def signed_in(chrome: Chrome, entry: Entry) -> Page:
    page = chrome.page(f"http://127.0.0.1:{entry.port}/")
    assert api(page, "GET", "/memories")[0] == 401
    assert api(page, "POST", "/session", {"code": entry.code()})[0] == 200
    assert api(page, "GET", "/memories")[0] == 200
    return page


def test_a_tab_keeps_its_session_and_another_needs_a_code(chrome: Chrome, entry: Entry) -> None:
    page = signed_in(chrome, entry)
    assert page.run("document.cookie") == ""  # out of reach of scripts
    assert page.run("location.href + JSON.stringify(history.state)") == (
        f"http://127.0.0.1:{entry.port}/null"
    )
    page.call("Page.reload")
    page.until("document.readyState === 'complete' && window.api !== undefined")
    assert api(page, "GET", "/memories")[0] == 200

    other = chrome.page(f"http://127.0.0.1:{entry.port}/")
    assert api(other, "GET", "/memories")[0] == 401  # it has the cookie, and no token
    assert api(other, "POST", "/session", {"code": entry.code()})[0] == 200
    assert api(other, "GET", "/memories")[0] == api(page, "GET", "/memories")[0] == 200
    assert api(page, "DELETE", "/session")[0] == 204
    assert api(other, "GET", "/memories")[0] == 401


def test_another_port_gets_the_cookie_and_nothing_for_it(chrome: Chrome, entry: Entry) -> None:
    page = signed_in(chrome, entry)
    Eavesdropper.cookies.clear()
    server = http.server.HTTPServer(("127.0.0.1", 0), Eavesdropper)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        other = chrome.page(f"http://127.0.0.1:{server.server_port}/")
        cookie = next(item for item in Eavesdropper.cookies if item)
        assert cookie.startswith("hearth_session=")  # the reason for the second secret
        thief = c.Browser(entry.port)
        thief.cookie = cookie
        assert thief.refused("GET", "/memories") == "unauthenticated"
        assert thief.get("/session", c.SESSION)["csrf_token"] is None
        assert other.run("sessionStorage.getItem('token')") is None
        for mode in ("cors", "no-cors"):
            got = other.run(
                f"fetch('http://127.0.0.1:{entry.port}/api/v1/memories', {{mode: '{mode}',"
                " credentials: 'include'}).then(r => r.text(), () => 'refused')"
            )
            assert got in ("refused", "")
        # Nor can it show the pages in a frame of its own.
        framed = other.run(
            "new Promise(done => { const f = document.createElement('iframe');"
            f" f.src = 'http://127.0.0.1:{entry.port}/'; f.onload = () => {{"
            " let seen; try { seen = String(f.contentWindow.location.href) }"
            " catch { seen = 'closed' } done(seen) }; document.body.append(f) })"
        )
        assert framed in ("closed", "chrome-error://chromewebdata/")
        assert "frame-ancestors" in str(other.complaints())
    finally:
        server.shutdown()
        server.server_close()
    assert api(page, "GET", "/memories")[0] == 200


def test_the_policy_stops_injected_script_and_foreign_loads(chrome: Chrome, entry: Entry) -> None:
    page = signed_in(chrome, entry)
    assert page.complaints() == [
        item for item in page.complaints() if "401" in item or "favicon" in item
    ]
    page.run(
        "(() => { const s = document.createElement('script');"
        " s.append('window.injected = 1'); document.body.append(s) })()"
    )
    assert page.run("window.injected") is None
    assert page.run(
        "(() => { try { document.body.innerHTML = '<img src=x>'; return 'set' }"
        " catch (e) { return e.name } })()"
    ) == "TypeError"  # fmt: skip
    assert page.run("fetch('http://127.0.0.1:9/').then(() => 'sent', () => 'refused')") == "refused"
    assert "connect-src" in str(page.complaints())
