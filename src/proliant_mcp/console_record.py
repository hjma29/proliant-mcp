"""Power-cycle a server and record its iLO remote console (the HTML5 console in the iLO web UI) to an mp4.

The recording starts before the power-off and runs until POST has finished and stayed settled, so the video shows the whole
boot: no signal, BIOS POST, the HPE splash, and whatever the server ends in (an OS, the boot menu, "no bootable devices").
The power actions are plain Redfish ``ComputerSystem.Reset`` calls (ForceOff, then On); the video comes from a browser that
signs in to the iLO web UI and opens its remote console. The browser part is optional (``pip install proliant-mcp[console]``)
and sits behind ``Recorder`` so the rest is testable without a browser.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from proliant_mcp.config import Server, _home_config
from proliant_mcp.redfish import RedfishClient, RedfishError

POLL_SECONDS = 3.0
OFF_TIMEOUT = 120.0  # ForceOff to power Off
OFF_HOLD = 10.0  # seconds left off, so the power really cycles
BOOT_TIMEOUT = 25 * 60.0  # power On to a settled POST; a Gen13 with 64 GB took about 5 minutes
SETTLE_SECONDS = 60.0  # POST must stay finished this long before the recording stops
SETTLED_POST = ("FinishedPost", "InPostDiscoveryComplete")
MAX_POLL_ERRORS = 10
VIEWPORT = {"width": 1280, "height": 900}
DEFAULT_RESET = "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset"

INSTALL_HINT = (
    "Recording the iLO console needs the optional console extra (a browser driver and ffmpeg). Install it by running the MCP server "
    'as `uvx --python 3.13 "proliant-mcp[console]@latest"` (or `pip install "proliant-mcp[console]"`), restart the client, '
    "and call this tool again. The first recording also downloads Playwright's ffmpeg (about 10 MB) and, if this computer has "
    "neither Microsoft Edge nor Google Chrome, a Chromium browser."
)

PHASES = ("preparing", "opening console", "powering off", "off", "powering on", "booting", "encoding", "done")
PHASE_TEXT = {
    "preparing": "reading the server",
    "opening console": "starting a browser, signing in to the iLO web UI and opening its remote console",
    "powering off": "ForceOff sent, waiting for the server to power off",
    "off": "server is off for a few seconds",
    "powering on": "power-on sent",
    "booting": "POST and boot, until the state stays settled",
    "encoding": "saving the video as mp4",
    "done": "finished",
}


def recordings_dir() -> Path:
    return _home_config("proliant-mcp", "recordings")


def missing() -> str | None:
    """Why recording cannot run here, or None."""
    return None if importlib.util.find_spec("playwright") else INSTALL_HINT


@dataclass
class Recording:
    video: Path | None = None
    screenshot: Path | None = None
    note: str | None = None


class Recorder(Protocol):
    async def start(self, server: Server) -> None: ...
    async def stop(self) -> Recording: ...
    async def abort(self) -> None: ...


@dataclass
class Progress:
    server: str
    phase: str = "preparing"
    status: str = "running"  # running | done | failed
    error: str | None = None
    state: dict[str, Any] = field(default_factory=dict)
    start_state: dict[str, Any] = field(default_factory=dict)
    settled: bool | None = None
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    phase_started: float = field(default_factory=time.monotonic)
    phase_times: dict[str, float] = field(default_factory=dict)
    video: str | None = None
    screenshot: str | None = None
    note: str | None = None
    log: list[str] = field(default_factory=list)

    def enter(self, phase: str, detail: str = "") -> None:
        now = time.monotonic()
        self.phase_times[self.phase] = round(self.phase_times.get(self.phase, 0.0) + now - self.phase_started, 1)
        self.phase, self.phase_started = phase, now
        self.say(f"{phase}{': ' + detail if detail else ''}")

    def say(self, line: str) -> None:
        self.log.append(f"{(time.monotonic() - self.started):5.0f}s  {line}")
        del self.log[:-40]

    def public(self) -> dict[str, Any]:
        end = self.finished or time.monotonic()
        out: dict[str, Any] = {
            "server": self.server, "status": self.status, "phase": self.phase, "doing": PHASE_TEXT.get(self.phase, ""),
            "elapsed_seconds": round(end - self.started), "state": self.state, "recent": self.log[-6:],
        }
        if self.settled is not None:
            out["boot_settled"] = self.settled
        for key in ("video", "screenshot", "note", "error"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        if self.status != "running":
            out["phase_seconds"] = self.phase_times
        return out


def read_state(system: dict[str, Any]) -> dict[str, Any]:
    hpe = (system.get("Oem") or {}).get("Hpe") or (system.get("Oem") or {}).get("Hp") or {}
    return {"power": system.get("PowerState"), "post": hpe.get("PostState"),
            "boot_progress": (system.get("BootProgress") or {}).get("LastState")}


def _reset_target(system: dict[str, Any]) -> str:
    actions = system.get("Actions") or {}
    return (actions.get("#ComputerSystem.Reset") or {}).get("target") or DEFAULT_RESET


async def record_power_cycle(server: Server, recorder: Recorder, progress: Progress, on_change: Callable[[], None],
                             transport: httpx.AsyncBaseTransport | None = None, cycle: bool = True) -> None:
    """Record the console while the server is power-cycled (``cycle=False`` records the current state for a settle period)."""
    recorded = False
    try:
        progress.enter("opening console")
        on_change()
        await recorder.start(server)
        async with RedfishClient(server, transport=transport) as c:
            off_sent = on_sent = False
            target = DEFAULT_RESET
            try:
                async def poll() -> dict[str, Any]:
                    errors = 0
                    while True:
                        try:
                            system = await c.system()
                            return system | {"_state": read_state(system)}
                        except RedfishError:
                            errors += 1
                            if errors >= MAX_POLL_ERRORS:
                                raise
                            await asyncio.sleep(POLL_SECONDS)

                system = await poll()
                progress.state = progress.start_state = system["_state"]
                progress.say(f"start state {progress.state}")
                on_change()
                target = _reset_target(system)
                if cycle:
                    if progress.state["power"] != "Off":
                        progress.enter("powering off")
                        await c.post(target, {"ResetType": "ForceOff"})
                        off_sent = True
                        on_change()
                        deadline = time.monotonic() + OFF_TIMEOUT
                        while True:
                            progress.state = (await poll())["_state"]
                            if progress.state["power"] == "Off":
                                break
                            if time.monotonic() > deadline:
                                raise RedfishError(f"{server.name}: did not power off within {OFF_TIMEOUT:.0f} s")
                            await asyncio.sleep(POLL_SECONDS)
                    progress.enter("off")
                    on_change()
                    await asyncio.sleep(OFF_HOLD)
                    progress.enter("powering on")
                    await c.post(target, {"ResetType": "On"})
                    on_sent = True
                    on_change()
                progress.enter("booting")
                on_change()
                last = ""
                settled_since: float | None = None
                deadline = time.monotonic() + BOOT_TIMEOUT
                progress.settled = False
                while time.monotonic() < deadline:
                    state = (await poll())["_state"]
                    progress.state = state
                    key = f"{state['power']}/{state['post']}/{state['boot_progress']}"
                    if key != last:
                        progress.say(f"state {key}")
                        last, settled_since = key, None
                        on_change()
                    if state["power"] == "On" and state["post"] in SETTLED_POST:
                        settled_since = settled_since or time.monotonic()
                        if time.monotonic() - settled_since >= SETTLE_SECONDS:
                            progress.settled = True
                            break
                    else:
                        settled_since = None
                    await asyncio.sleep(POLL_SECONDS)
                if not progress.settled:
                    progress.note = f"POST did not settle within {BOOT_TIMEOUT / 60:.0f} minutes; the recording was stopped there."
            finally:
                if off_sent and not on_sent:  # never leave a server off because the recording failed
                    with contextlib.suppress(Exception):
                        await c.post(target, {"ResetType": "On"})
                        progress.say("powered the server back on after a failure")
        progress.enter("encoding")
        on_change()
        result = await recorder.stop()
        recorded = True
        progress.video = str(result.video) if result.video else None
        progress.screenshot = str(result.screenshot) if result.screenshot else None
        progress.note = " ".join(x for x in (progress.note, result.note) if x) or None
        progress.enter("done")
        progress.status = "done"
    except Exception as exc:  # noqa: BLE001 - reported to the user
        progress.status, progress.error = "failed", str(exc) or exc.__class__.__name__
        raise
    finally:
        progress.finished = time.monotonic()
        if not recorded:
            with contextlib.suppress(Exception):
                await recorder.abort()
        on_change()


# ── Browser recorder (Playwright) ────────────────────────────────────────────

_ffmpeg_ready = False
_USER_FIELDS = "#user-sign-in, #username, input[name=username], input[name=localUser]"
_PASSWORD_FIELDS = "#password-sign-in, #password, input[name=password]"


async def _visible_field(page: Any, selector: str) -> Any:
    """The frame of *page* (the page itself or an iframe) with a visible element matching *selector*."""
    for frame in page.frames:
        with contextlib.suppress(Exception):
            element = await frame.query_selector(selector)
            if element and await element.is_visible():
                return frame
    return None


async def _playwright_install(*what: str) -> None:
    proc = await asyncio.to_thread(subprocess.run, [sys.executable, "-m", "playwright", "install", *what],
                                   capture_output=True, text=True, timeout=600, check=False)
    if proc.returncode:
        raise RuntimeError(f"playwright install {' '.join(what)} failed: {(proc.stderr or proc.stdout).strip()[-300:]}")


async def _launch(pw: Any) -> Any:
    for channel in ("msedge", "chrome"):  # a browser the computer already has
        with contextlib.suppress(Exception):
            return await pw.chromium.launch(channel=channel)
    try:
        return await pw.chromium.launch()
    except Exception:  # noqa: BLE001 - Playwright's own Chromium is not installed yet
        await _playwright_install("chromium")
        return await pw.chromium.launch()


def _ffmpeg_exe() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


async def _to_mp4(webm: Path, mp4: Path) -> bool:
    exe = _ffmpeg_exe()
    if not exe:
        return False
    proc = await asyncio.create_subprocess_exec(
        exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(webm), "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-preset", "fast", "-crf", "28", "-movflags", "+faststart", str(mp4),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    return await proc.wait() == 0 and mp4.is_file()


class BrowserRecorder:
    """Signs in to the iLO web UI in a headless browser, opens the HTML5 remote console and records that page."""

    def __init__(self, directory: Path | None = None, stem: str | None = None) -> None:
        self.directory = directory or recordings_dir()
        self.stem = stem or f"console-{datetime.now():%Y%m%d-%H%M%S}"
        self._tmp: Path | None = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    async def start(self, server: Server) -> None:
        global _ffmpeg_ready
        from playwright.async_api import async_playwright

        if not _ffmpeg_ready:
            await _playwright_install("ffmpeg")
            _ffmpeg_ready = True
        self.directory.mkdir(parents=True, exist_ok=True)
        self._tmp = Path(tempfile.mkdtemp(prefix="proliant-console-"))
        self._pw = await async_playwright().start()
        self._browser = await _launch(self._pw)
        self._context = await self._browser.new_context(
            ignore_https_errors=True, viewport=VIEWPORT, record_video_dir=str(self._tmp), record_video_size=VIEWPORT)
        login = await self._context.new_page()
        await login.goto(server.base_url + "/", wait_until="domcontentloaded", timeout=60000)
        frame = None
        for _ in range(60):  # iLO 5 and 6 show the form in an iframe, iLO 7 and 8 in the page
            frame = await _visible_field(login, _USER_FIELDS)
            if frame:
                break
            await asyncio.sleep(0.5)
        if frame is None:
            raise RuntimeError("the iLO sign-in form did not appear (is the iLO web UI reachable?)")
        await frame.fill(_USER_FIELDS, server.username)
        await frame.fill(_PASSWORD_FIELDS, server.password)
        await frame.press(_PASSWORD_FIELDS, "Enter")
        gone = 0
        for _ in range(120):
            gone = gone + 1 if await _visible_field(login, _PASSWORD_FIELDS) is None else 0
            if gone >= 3:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("the iLO web UI did not accept the sign-in (check the user name and password)")
        self._page = await self._context.new_page()  # this page is the recording
        await self._page.goto(server.base_url + "/irc.html", wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(8)

    async def stop(self) -> Recording:
        shot = self.directory / f"{self.stem}.png"
        with contextlib.suppress(Exception):
            await self._page.screenshot(path=str(shot))
        video = self._page.video
        await self._context.close()
        webm = Path(await video.path())
        await self._close()
        mp4 = self.directory / f"{self.stem}.mp4"
        if await _to_mp4(webm, mp4):
            result = Recording(mp4, shot if shot.is_file() else None)
        else:
            kept = self.directory / f"{self.stem}.webm"
            shutil.move(str(webm), kept)
            result = Recording(kept, shot if shot.is_file() else None,
                               "ffmpeg was not found, so the video stayed WebM (install the console extra or ffmpeg for mp4).")
        self._cleanup()
        return result

    async def abort(self) -> None:
        await self._close()
        self._cleanup()

    async def _close(self) -> None:
        for closer in (lambda: self._context.close(), lambda: self._browser.close(), lambda: self._pw.stop()):
            with contextlib.suppress(Exception):
                await closer()
        self._context = self._browser = self._pw = None

    def _cleanup(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None
