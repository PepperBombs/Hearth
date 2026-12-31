"""Earlier messages in the real page in Chrome, through the real gateway, Ember and core.

The model is the tests' STUB. The order in which late answers arrive is tested in
``frontend/older.test.mjs``.
"""

from __future__ import annotations

from tests.chrome import Chrome
from tests.ember_site import ANSWER, SECRET, search
from tests.hung_site import SOON, Stack
from tests.test_core_hang_page import TITLE, Owner, chrome, pytestmark, stack

__all__ = ["chrome", "pytestmark", "stack"]
TURNS = 21  # with the first one, more than a page of messages
# As an owner does it: a click while the chat is read again may have to be repeated.
CLICK_UNTIL = """
(() => {
  [...document.querySelectorAll('#log button')]
    .find(e => e.innerText.trim() === 'Show earlier messages' && !e.disabled)?.click();
  return document.querySelector('#log')?.innerText.includes('第 1 问。');
})()
"""


def test_earlier_messages_after_a_reload_a_silent_core_and_a_revocation(
    stack: Stack, chrome: Chrome
) -> None:
    path = stack.conversation()
    stack.say(path, lambda _: [search("代号")], ANSWER)
    for n in range(1, TURNS + 1):
        stack.site.model.script = ["好。"]
        stack.ask("POST", f"{path}/messages", {"text": f"第 {n} 问。"})
    owner = Owner(stack, chrome)
    page = owner.page
    owner.visit(f"#/chat/{path.rsplit('/', 1)[1]}")

    def log() -> str:
        return page.run("document.querySelector('#log').innerText")

    def earlier() -> str:
        page.until(f"document.querySelector('#log')?.innerText.includes('第 {TURNS} 问。')")
        assert SECRET not in log() and "第 1 问。" not in log()
        page.until(CLICK_UNTIL)
        page.until("!document.querySelector('#log').innerText.includes('Loading…')")
        text = log()
        places = [text.index(f"第 {n} 问。") for n in range(1, TURNS + 1)]
        assert places == sorted(places)
        assert all(text.count(f"第 {n} 问。") == 1 for n in range(1, TURNS + 1))
        return text[: places[0]]

    assert SECRET in earlier()
    page.call("Page.reload")  # the first status arrives while the chat is being read
    page.until("document.querySelector('#log')?.innerText.includes('第 1 问。') === false")
    assert SECRET in earlier()

    with stack.frozen():
        page.until(f"!document.querySelector('#log').innerText.includes('{SECRET}')", 2 * SOON)
        page.shows("data service isn’t responding", SOON)
    page.until("!document.body.innerText.includes('data service isn’t responding')", 20)
    assert SECRET in earlier()

    stack.site.revoke(stack.grants)
    page.call("Page.reload")
    page.until("document.querySelector('#log')?.innerText.includes('第 1 问。') === false")
    assert "This answer was withdrawn" in earlier()
    assert SECRET not in page.text() and TITLE not in page.text()
    assert page.run("document.querySelectorAll('#log .ref').length") == 0
