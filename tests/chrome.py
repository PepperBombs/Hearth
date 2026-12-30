"""Drives an installed headless Chrome through its debugging pipe. Standard library only.

It opens no debugging port, uses a throwaway profile and reaches nothing but loopback.
"""

from __future__ import annotations

import base64
import json
import os
import select
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

CACHE = Path.home() / ".cache" / "puppeteer" / "chrome-headless-shell"


def installed() -> Path | None:
    if named := os.environ.get("HEARTH_CHROME"):
        return Path(named)
    return next(iter(sorted(CACHE.glob("*/*/chrome-headless-shell"), reverse=True)), None)


class Chrome:
    def __init__(self, program: Path) -> None:
        self.profile = Path(tempfile.mkdtemp(prefix="hearth-chrome-"))
        to_read, self._to = os.pipe()
        self._from, to_write = os.pipe()

        # Chrome reads commands from descriptor 3 and answers on 4.
        shell = f"exec 3<&{to_read} 4>&{to_write}; exec \"$0\" \"$@\""
        self.process = subprocess.Popen(
            ["/bin/bash", "-c", shell, str(program), "--remote-debugging-pipe", "--no-first-run",
             f"--user-data-dir={self.profile}", "--disable-background-networking", "--disable-gpu",
             "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "about:blank"],
            pass_fds=(to_read, to_write), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        os.close(to_read)
        os.close(to_write)
        self._data = b""
        self._number = 0
        self.events: list[dict[str, Any]] = []

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        os.close(self._to)
        os.close(self._from)
        shutil.rmtree(self.profile, ignore_errors=True)

    def call(self, method: str, session: str | None = None, **params: Any) -> dict[str, Any]:
        self._number += 1
        message: dict[str, Any] = {"id": self._number, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        os.write(self._to, json.dumps(message).encode() + b"\0")
        while True:
            answer = self._receive(30)
            assert answer is not None, f"Chrome did not answer {method}"
            if answer.get("id") == self._number:
                assert "error" not in answer, answer
                result: dict[str, Any] = answer["result"]
                return result
            self.events.append(answer)

    def _receive(self, seconds: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + seconds
        while b"\0" not in self._data:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self._from], [], [], left)[0]:
                return None
            self._data += os.read(self._from, 1 << 20)
        line, self._data = self._data.split(b"\0", 1)
        message: dict[str, Any] = json.loads(line)
        return message

    def page(self, url: str) -> Page:
        return Page(self, url)


class Page:
    """One tab. All tabs share the cookies, as in a browser."""

    def __init__(self, chrome: Chrome, url: str) -> None:
        self.chrome = chrome
        self.target = chrome.call("Target.createTarget", url="about:blank")["targetId"]
        self.session = chrome.call(
            "Target.attachToTarget", targetId=self.target, flatten=True
        )["sessionId"]
        for domain in ("Page", "Runtime", "Log", "Network"):
            self.call(f"{domain}.enable")
        self.go(url)

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        return self.chrome.call(method, self.session, **params)

    def go(self, url: str) -> None:
        self.call("Page.navigate", url=url)
        self.until(f"document.readyState === 'complete' && {json.dumps(url)} === 'about:blank'"
                   " || document.readyState === 'complete' && location.href !== 'about:blank'")

    def run(self, script: str) -> Any:
        """The value of an expression; promises are awaited."""
        found = self.call(
            "Runtime.evaluate", expression=script, awaitPromise=True, returnByValue=True,
            userGesture=True,
        )  # fmt: skip
        assert "exceptionDetails" not in found, found["exceptionDetails"]
        return found["result"].get("value")

    def until(self, script: str, seconds: float = 15) -> Any:
        deadline = time.monotonic() + seconds
        while not (value := self.run(script)):
            assert time.monotonic() < deadline, f"never true: {script}\n{self.text()[:3000]}"
            time.sleep(0.1)
        return value

    def text(self) -> str:
        return str(self.run("document.body.innerText"))

    def shows(self, text: str, seconds: float = 15) -> None:
        self.until(f"document.body.innerText.includes({json.dumps(text)})", seconds)

    def click(self, text: str, within: str = "body") -> None:
        """The innermost visible control with this text."""
        script = f"""(() => {{
          const all = [...document.querySelectorAll({json.dumps(within)} + ' ' +
            ':is(button, a, summary, label, [role=button], [role=tab])')];
          const hit = all.filter(e => e.offsetParent !== null && !e.disabled &&
            (e.innerText.trim() === {json.dumps(text)} ||
             e.getAttribute('aria-label') === {json.dumps(text)}));
          if (hit.length) hit[hit.length - 1].click();
          return hit.length > 0;
        }})()"""
        self.until(script)

    def type(self, selector: str, text: str) -> None:
        self.until(f"document.querySelector({json.dumps(selector)}) !== null")
        # A dialog that is just closing may take the focus back, so look where it went.
        value = f"document.querySelector({json.dumps(selector)}).value"
        for _ in range(20):
            self.run(f"document.querySelector({json.dumps(selector)}).focus()")
            self.call("Input.insertText", text=text)
            if text in self.run(value):
                return
            time.sleep(0.2)
        raise AssertionError(f"{selector} does not take text")

    def screenshot(self, path: Path) -> None:
        path.write_bytes(base64.b64decode(self.call("Page.captureScreenshot")["data"]))

    def complaints(self) -> list[str]:
        """Script errors, policy violations and failed loads the browser reported."""
        self.run("1")
        found = []
        for event in self.chrome.events:
            if event.get("sessionId") != self.session:
                continue
            if event["method"] == "Runtime.exceptionThrown":
                found.append(str(event["params"]["exceptionDetails"])[:500])
            if event["method"] == "Log.entryAdded":
                entry = event["params"]["entry"]
                if entry["level"] == "error":
                    found.append(f"{entry['source']}: {entry['text']} {entry.get('url', '')}")
        return found
