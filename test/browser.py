"""A real browser for tests of the web page: headless Chromium (or Chrome) driven over its DevTools protocol.

No extra package: the protocol goes through two pipes (``--remote-debugging-pipe``: the browser reads commands on its file 3 and
answers on its file 4, each message ended by a zero byte). The page is served by the real app on a free local port.

A test that uses it is skipped where there is no Chromium or Chrome (and on Windows).
"""

import json
import os
import select
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest

NAMES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")

# Now and then, mostly on a CI runner, Chromium starts and never answers. Waiting longer does not help: it is stopped and started again.
STARTS = 3
START_SECONDS = 20

# A shared CI runner is several times slower than a desk, unevenly. A wait ends as soon as what it waits for is there, so more patience costs a passing test nothing.
PATIENCE = 3 if os.environ.get("CI") else 1

# (the pipes must be the browser's files 3 and 4: a small launcher puts them there, since `subprocess` can not)
LAUNCH = ("import fcntl, os, sys\n"
          "read, write = (fcntl.fcntl(int(n), fcntl.F_DUPFD, 10) for n in sys.argv[1:3])\n"
          "os.dup2(read, 3)\n"
          "os.dup2(write, 4)\n"
          "os.execv(sys.argv[3], sys.argv[3:])\n")


def find_browser():
    if os.name != "posix":
        return None
    return next((found for found in map(shutil.which, NAMES) if found), None)


class Server:
    """The app on a local port, in a thread."""

    def __init__(self, app):
        import uvicorn

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self._server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self):
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            assert self._thread.is_alive() and time.monotonic() < deadline, "the server did not start"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc):
        self._server.should_exit = True
        self._thread.join(timeout=10)


class Page:
    """One tab. ``run`` evaluates JavaScript in it, ``click`` presses the real mouse button, with keys held down."""

    CTRL, SHIFT = 2, 8

    def __init__(self, browser: str, profile: str, width: int = 1300, height: int = 900):
        for attempt in range(1, STARTS + 1):
            try:
                self._start(browser, profile if attempt == 1 else f"{profile}-again{attempt}", width, height)
                return
            except AssertionError:
                self.close()
                if attempt == STARTS:
                    raise

    def _start(self, browser: str, profile: str, width: int, height: int) -> None:
        to_browser, self._write = os.pipe()
        self._read, from_browser = os.pipe()
        self._process = subprocess.Popen(
            [sys.executable, "-c", LAUNCH, str(to_browser), str(from_browser), browser, "--headless=new", "--no-sandbox", "--disable-gpu",
             "--remote-debugging-pipe",
             # a headless browser says it has no mouse, which would give every test the touch screen's layout: a mouse that can hover
             "--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4", "--no-first-run", "--no-default-browser-check", "--disable-dev-shm-usage",
             f"--user-data-dir={profile}", "about:blank"],
            pass_fds=(to_browser, from_browser), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_browser)
        os.close(from_browser)
        self._buffer, self._id, self._session = b"", 0, None
        self.errors: list[str] = []  # what the page's own scripts threw
        target = self._send("Target.createTarget", seconds=START_SECONDS, url="about:blank")["targetId"]
        self._session = self._send("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self._send("Runtime.enable")
        self._send("Page.enable")  # (the script below is only run for a tab whose Page domain is on)
        # the setup window of an empty library would cover the page: a test of it removes this key again
        self._send("Page.addScriptToEvaluateOnNewDocument", source="try { localStorage.setItem('bdnex.firstrun.skipped', '1') } catch (e) {}")
        self._send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

    def _message(self, deadline: float) -> dict:
        while b"\0" not in self._buffer:
            ready, _, _ = select.select([self._read], [], [], max(0.0, deadline - time.monotonic()))
            assert ready, "the browser did not answer"
            part = os.read(self._read, 65536)
            assert part, "the browser stopped"
            self._buffer += part
        raw, self._buffer = self._buffer.split(b"\0", 1)
        return json.loads(raw)

    def _send(self, method: str, seconds: float = 30, **params):
        self._id += 1
        message = {"id": self._id, "method": method, "params": params}
        if self._session:
            message["sessionId"] = self._session
        os.write(self._write, json.dumps(message).encode() + b"\0")
        deadline = time.monotonic() + seconds
        while True:
            answer = self._message(deadline)
            if answer.get("method") == "Runtime.exceptionThrown":
                details = answer["params"]["exceptionDetails"]
                self.errors.append(details.get("exception", {}).get("description") or details["text"])
            if answer.get("id") == self._id:
                assert "error" not in answer, answer["error"]
                return answer["result"]

    def open(self, url: str) -> None:
        self._send("Page.navigate", url=url)

    def reload(self, seconds: float = 10) -> None:
        """Loads the page again and waits for the new one. (``location.reload()`` in a script returns before the page goes: the next script then
        runs in the old page, or fails with "Inspected target navigated or closed" when the page goes under it.)"""
        self.run("window.beforeReload = true;")
        self._send("Page.reload")
        deadline = time.monotonic() + seconds * PATIENCE
        while True:
            try:
                if self.run("return !window.beforeReload && document.readyState === 'complete';"):
                    return
            except AssertionError as err:
                if "navigated" not in str(err) and "context" not in str(err):
                    raise
            assert time.monotonic() < deadline, "the page did not load again"
            time.sleep(0.05)

    def run(self, script: str):
        """``script`` is the body of an async function: what it returns."""
        got = self._send("Runtime.evaluate", expression=f"(async () => {{ {script} }})()", awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in got, got["exceptionDetails"].get("exception", {}).get("description")
        return got["result"].get("value")

    def wait(self, expression: str, seconds: float = 10):
        """Until the JavaScript ``expression`` is true-ish in the page; returns it."""
        deadline = time.monotonic() + seconds * PATIENCE
        while True:
            found = self.run(f"const v = {expression}; return v instanceof Node ? true : v;")  # (a node comes back as {{}}, which is false here)
            if found:
                return found
            assert time.monotonic() < deadline, f"never true: {expression}\n{self.errors}"
            time.sleep(0.05)

    def click(self, selector: str, index: int = 0, modifiers: int = 0) -> None:
        """A real click in the middle of the ``index``-th element matching ``selector``, once it has stopped moving (pictures that
        arrive push things down) and nothing covers it: where a person would click it."""
        x, y = self.run(f"""
            const deadline = performance.now() + 10000;
            let before = "";
            while (performance.now() < deadline) {{
                const e = document.querySelectorAll({json.dumps(selector)})[{index}];
                if (e) {{
                    e.scrollIntoView({{block: "center"}});
                    const r = e.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
                    const now = x + "," + y;
                    if (now === before && e.contains(document.elementFromPoint(x, y))) return [x, y];  // (itself or something drawn inside it)
                    before = now;
                }}
                await new Promise(done => setTimeout(done, 100));
            }}
            const e = document.querySelectorAll({json.dumps(selector)})[{index}], r = e && e.getBoundingClientRect();
            const top = r && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            throw new Error("nothing still and in sight to click: " + {json.dumps(selector)} +
                (e ? ` at ${{before}}, under ${{top && top.outerHTML.slice(0, 200)}}` : ": not on the page"));""")
        for kind in ("mousePressed", "mouseReleased"):
            self._send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1, modifiers=modifiers)

    def screenshot(self, path) -> None:
        """A picture of the window, to look at when a test fails (or to check a layout by eye)."""
        import base64

        with open(path, "wb") as out:
            out.write(base64.b64decode(self._send("Page.captureScreenshot")["data"]))

    def close(self) -> None:
        self._process.kill()
        self._process.wait(timeout=10)
        os.close(self._read)
        os.close(self._write)


@pytest.fixture
def browse(tmp_path):
    """``browse(app)`` serves the app and returns an open :class:`Page` with ``page.url``."""
    found = find_browser()
    if not found:
        pytest.skip("no Chromium or Chrome to look at the page with")
    pytest.importorskip("uvicorn")
    opened = []

    def start(app, **size):
        server = Server(app).__enter__()
        opened.append(server)
        page = Page(found, str(tmp_path / f"profile{len(opened)}"), **size)
        opened.append(page)
        page.url = server.url
        return page

    yield start
    for thing in reversed(opened):
        thing.close() if isinstance(thing, Page) else thing.__exit__(None, None, None)
