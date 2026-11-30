"""Power-cycle one server and record its iLO console from the AI chat: the user confirms on a local page.

``ilo_power_cycle_record_start`` opens a page that shows the server and exactly what will happen (force power off, power on, watch
the boot, save an mp4). The user clicks the red button; the AI never confirms: nothing is powered off unless the user clicked it.
The page then shows live progress. The run is a background task of this proliant-mcp process (a Gen13 boot takes about five
minutes), followed with ``ilo_power_cycle_record_status``; its progress is also saved to
``~/.config/proliant-mcp/power-cycle-recording.json`` so another proliant-mcp process (a sub-agent's) can report it.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import os
import time
from datetime import datetime
from typing import Any

import httpx
from fastmcp.exceptions import ToolError

from proliant_mcp import console_record as rec
from proliant_mcp import ilo
from proliant_mcp.chat import FlowError, FlowPage, Relay, _page
from proliant_mcp.config import Server, _home_config
from proliant_mcp.redfish import RedfishClient, RedfishError

STATUS_TOOL = "ilo_power_cycle_record_status"
TITLE = "Power cycle a server and record its console"
_TIMEOUT = 900.0  # for the user to confirm on the page
_WAIT = 40.0
_START_WAIT = 40.0
_HEARTBEAT = 15.0
_STALE = 90.0
_POLL = (f"Then call {STATUS_TOOL} right away: it waits up to 40 seconds and returns as soon as something changes. "
         "Do not ask the user to confirm in the chat.")

_STYLE = ("<style>main{width:min(46rem,94vw);margin-top:5vh}table{width:100%;border-collapse:collapse;margin:.6rem 0}"
          "td,th{padding:.4rem;text-align:left;vertical-align:top;border-bottom:1px solid #e3e5e8}"
          ".muted{color:#6b7785}.warn{color:#c8102e}.ok{color:#01a982}button+button{margin-left:.6rem}"
          ".sec{background:#fff;color:#425563;border:1px solid #ccd}.danger{background:#c8102e}"
          "ul.log{font-size:.85rem;color:#425563}</style>")

# Tests swap these to avoid a real browser.
make_recorder = rec.BrowserRecorder


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _progress_path():
    return _home_config("proliant-mcp", "power-cycle-recording.json")


class Run:
    """One confirm-record session."""

    def __init__(self) -> None:
        self.relay = Relay("Power-cycle recording failed: ", "Call ilo_power_cycle_record_start to try again.")
        self.page: FlowPage | None = None
        self.progress: rec.Progress | None = None
        self.started_at: str | None = None
        self.finished = False
        self.version = 0
        self.seen = 0
        self.changed = asyncio.Event()

    @property
    def recording(self) -> bool:
        return self.progress is not None and not self.finished

    def touch(self) -> None:
        self.version += 1
        self.changed.set()
        if self.page is not None and self.progress is not None:
            self.page.show(_progress_html(self), refresh=not self.finished)
        self.save()

    def snapshot(self) -> dict[str, Any]:
        p = self.progress
        assert p is not None
        out: dict[str, Any] = {**p.public(), "started_at": self.started_at}
        out["status"] = {"running": "recording", "done": "done", "failed": "failed"}[p.status]
        if self.page is not None:
            out["url"] = self.page.url
        return out

    def save(self) -> None:
        if self.progress is None:
            return
        data = {**self.snapshot(), "pid": os.getpid(), "saved": time.time()}
        path = _progress_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(path)
        except OSError:
            pass

    async def wait_for_news(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while self.version == self.seen and not self.finished:
            self.changed.clear()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                await asyncio.wait_for(self.changed.wait(), remaining)
            except TimeoutError:
                return


_run: Run | None = None


# ── Pages ────────────────────────────────────────────────────────────────────

def _confirm_page(server: Server, info: dict[str, Any]):
    def render(nonce: str) -> str:
        os_state = (info.get("os") or {}).get("state") or "unknown"
        steps = (
            f"<li>A browser on this computer signs in to the iLO web UI at {_e(server.host)} as {_e(server.username)} and opens its "
            "remote console. That is what gets recorded.</li>"
            "<li><b>Forces the server off</b> (like pulling the power: the OS gets no shutdown) unless it is already off.</li>"
            f"<li>Leaves it off for {rec.OFF_HOLD:.0f} seconds, then powers it on.</li>"
            f"<li>Watches POST and boot until the state stays settled for {rec.SETTLE_SECONDS:.0f} seconds "
            f"(gives up after {rec.BOOT_TIMEOUT / 60:.0f} minutes). A server with a lot of memory takes about 5 to 10 minutes.</li>"
            f"<li>Saves an mp4 of the whole console under {_e(rec.recordings_dir())}.</li>")
        body = (
            _STYLE
            + f"<p><b>Power cycle {_e(server.name)} and record its console?</b></p>"
            f"<table><tr><td>Model</td><td>{_e(info.get('model') or '')}</td></tr>"
            f"<tr><td>Serial</td><td>{_e(info.get('serial_number') or '')}</td></tr>"
            f"<tr><td>Now</td><td>power {_e(info.get('power_state'))}, POST {_e(info.get('post_state'))}, OS: {_e(os_state)}</td></tr></table>"
            f"<ol>{steps}</ol>"
            "<p class='warn'><b>Everything running on the server stops without a shutdown, and anyone using it loses their session. "
            "Unsaved BIOS changes are lost.</b> The video shows whatever appears on the console screen.</p>"
            "<p><button type='submit' name='action' value='start' class='danger'>Power cycle and record</button>"
            "<button type='submit' name='action' value='cancel' class='sec'>Cancel</button></p>"
        )
        return _page(TITLE, f"<form method='post'><input type='hidden' name='step' value='confirm'>{body}</form>")
    return render


def _progress_html(run: Run) -> str:
    snap = run.snapshot()
    p = run.progress
    assert p is not None
    log = "".join(f"<li>{_e(line)}</li>" for line in p.log[-8:])
    if run.finished:
        what = (f"<p class='ok'><b>Done.</b> Video: {_e(p.video)}</p>" if p.status == "done"
                else f"<p class='warn'><b>Failed:</b> {_e(p.error)}</p>")
        what += "<p>Go back to your AI chat.</p>"
    else:
        what = (f"<p><b>{_e(p.phase)}</b>: {_e(rec.PHASE_TEXT.get(p.phase, ''))}. Server now: {_e(p.state)}. "
                f"{snap['elapsed_seconds']} s so far. You can close this page; the recording continues and your AI chat reports progress.</p>")
    return _STYLE + what + f"<ul class='log'>{log}</ul>"


# ── Flow ─────────────────────────────────────────────────────────────────────

async def _answer(page: FlowPage, step: str, render: Any, fields: tuple[str, ...]) -> dict[str, str]:
    try:
        return await asyncio.wait_for(page.expect(step, render, fields), _TIMEOUT)
    except TimeoutError as exc:
        raise FlowError("Timed out waiting for the user on the page; nothing was changed") from exc


async def _flow(run: Run, server: Server, transport: httpx.AsyncBaseTransport | None) -> dict[str, Any]:
    page = FlowPage(TITLE, max_body_bytes=4096)
    run.page = page
    try:
        run.relay.publish("checking", f"{page.link()}Reading the server. {_POLL}", url=page.url)
        page.show("<p>Reading the server...</p>")
        try:
            async with RedfishClient(server, transport=transport) as client:
                info = await ilo.server_summary(client)
        except RedfishError as exc:
            raise FlowError(str(exc)) from exc
        run.relay.publish(
            "confirm_power_cycle",
            f"{page.link()}The user is looking at this page ({server.name}: power {info.get('power_state')}, POST {info.get('post_state')}) "
            "and must click the red button to power the server off and on while the iLO console is recorded to an mp4. "
            f"Do not choose for them. Tell them what will happen: forced power off, {rec.OFF_HOLD:.0f} s, power on, about 5 to 10 "
            f"minutes until boot settles. {_POLL}",
            url=page.url, server=server.name, power_state=info.get("power_state"), post_state=info.get("post_state"),
        )
        values = await _answer(page, "confirm", _confirm_page(server, info), ("action",))
        if values["action"] != "start":
            page.finish("<p>Nothing was changed. Go back to your AI chat.</p>")
            return {"status": "cancelled", "next_step": "The user chose not to power cycle. Nothing was changed."}

        stem = f"{server.name}-power-cycle-{datetime.now():%Y%m%d-%H%M%S}"
        run.progress = rec.Progress(server.name)
        run.started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        run.relay.publish("recording", "The power cycle started.", url=page.url)
        run.touch()
        beat = asyncio.create_task(_heartbeat(run))
        try:
            await rec.record_power_cycle(server, make_recorder(rec.recordings_dir(), stem), run.progress, run.touch, transport)
        finally:
            beat.cancel()
            run.finished = True
            run.touch()
        page.finish(_progress_html(run), close_after=600)
        result = run.snapshot()
        result["next_step"] = ("Tell the user the result: the video file path, how long the boot took and the state it ended in "
                               f"({result.get('state')}). Uploading the video elsewhere (for example SharePoint) is not done by this tool.")
        return result
    except BaseException as exc:
        if run.progress is None:
            reason = "Cancelled." if isinstance(exc, asyncio.CancelledError) else str(exc)
            page.finish(f"<p class='warn'>{_e(reason)}</p><p>Nothing was changed. Return to your chat.</p>")
        raise


async def _heartbeat(run: Run) -> None:
    while True:
        await asyncio.sleep(_HEARTBEAT)
        run.save()


def _started_step(run: Run) -> dict[str, Any]:
    snap = run.snapshot()
    snap["next_step"] = (
        "The user confirmed on the page and the server is being power cycled and recorded inside proliant-mcp; it continues without "
        "this chat (about 5 to 10 minutes). Tell the user what is happening. If you can start a background sub-agent, give it this "
        f"job: 'call {STATUS_TOOL} repeatedly until status is done or failed; after each call report the phase and the server state; "
        f"at the end report the video path'. Otherwise call {STATUS_TOOL} yourself; each call returns when something changes or after "
        "40 s. Do not start another power action on this server meanwhile."
    )
    return snap


async def start(server: Server, transport: httpx.AsyncBaseTransport | None) -> dict[str, Any]:
    global _run
    if _run is not None and _run.recording:
        snap = _run.snapshot()
        snap["next_step"] = f"A recording is already running; nothing new was started. Follow it with {STATUS_TOOL}."
        return snap
    if make_recorder is rec.BrowserRecorder and (why := rec.missing()):
        raise ToolError(why)
    if _run is not None and _run.relay.task is not None and not _run.relay.task.done():
        _run.relay.task.cancel()
    run = Run()
    run.relay.task = asyncio.create_task(_flow(run, server, transport))
    _run = run
    await run.relay.wait_for_news(_START_WAIT)
    return _started_step(run) if run.recording else run.relay.current()


def _from_file() -> dict[str, Any]:
    try:
        data = json.loads(_progress_path().read_text())
    except (OSError, ValueError) as exc:
        raise ToolError("No power-cycle recording in progress. Call ilo_power_cycle_record_start first.") from exc
    age = time.time() - float(data.pop("saved", 0) or 0)
    data.pop("pid", None)
    data["from_file"] = True
    if data.get("status") == "recording" and age > _STALE:
        data["status"] = "unknown"
        data["next_step"] = (f"The proliant-mcp process that ran this stopped reporting {age / 60:.0f} min ago (it may have been closed). "
                             "Check the server with get_server_summary; a server that was powered off may still be off.")
    elif data.get("status") == "recording":
        data["next_step"] = f"This recording runs in another proliant-mcp process; this is its latest saved progress. Call {STATUS_TOOL} again."
    return data


async def status() -> dict[str, Any]:
    run = _run
    if run is None or run.relay.task is None:
        return _from_file()
    if run.progress is None:
        result = await run.relay.status(_WAIT, f"Call {STATUS_TOOL} again.")
        if run.progress is None:
            return result
    if not run.finished:
        await run.wait_for_news(_WAIT)
        run.seen = run.version
    if run.finished:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(run.relay.task), 10)
        return run.relay.current() if run.relay.task.done() else run.snapshot()
    return _started_step(run)
