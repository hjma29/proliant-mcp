"""``edit_inventory_start``: open the inventory to edit it, on a local page or in a text editor.

The page lists every iLO and OneView with its address and model (read live from the iLO, as
``list_servers`` does) and lets the user rename them. Only the ``[name]`` lines of the file change.
Passwords are neither shown on the page nor returned to the AI.
"""

from __future__ import annotations

import asyncio
import html
from typing import Any

from fastmcp.exceptions import ToolError

from proliant_mcp import ilo, inventory, store
from proliant_mcp.chat import FlowError, FlowPage, Relay, _page, open_in_editor, page_is_remote
from proliant_mcp.config import Server, load_servers
from proliant_mcp.inventory import InventoryError, Row
from proliant_mcp.redfish import RedfishClient

_session: Relay | None = None
_TIMEOUT = 900.0
_WAIT = 45.0
_MODEL_WAIT = 20.0

_SEEN = "Show the user a table of the servers (name, address, model) in your reply so they can see it while editing. "
_KEEP_POLLING = "Then call edit_inventory_status right away; do not ask the user to confirm in the chat."


def _escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def _transport() -> Any:
    from proliant_mcp import server  # tests swap server._transport to a fake iLO

    return server._transport


async def _models(rows: list[Row]) -> dict[str, str]:
    """Model per iLO name, from the cache or a live read; an iLO that does not answer in time is left out."""
    servers: dict[str, Server] = load_servers(inventory.source_file())

    async def one(server: Server) -> tuple[str, str]:
        async def fetch() -> dict[str, Any]:
            async with RedfishClient(server, transport=_transport()) as client:
                return await ilo.identity(client)

        try:
            identity = await store.fetch_one("ilo_identity", (server.name, server.host, server.username), fetch)
        except Exception:
            return server.name, ""
        return server.name, identity.get("model") or ""

    tasks = [asyncio.ensure_future(one(servers[r.name])) for r in rows if r.kind == "ilo" and r.name in servers]
    done, pending = await asyncio.wait(tasks, timeout=_MODEL_WAIT) if tasks else (set(), set())
    for task in pending:
        task.cancel()
    return dict(task.result() for task in done)


def _table(rows: list[Row], models: dict[str, str]) -> list[dict[str, str]]:
    return [{"name": r.name, "address": r.host, "type": r.kind,
             "model": "HPE OneView" if r.kind == "oneview" else models.get(r.name) or "not reachable"} for r in rows]


def _form(rows: list[Row], models: dict[str, str], error: str = ""):
    def render(nonce: str) -> str:
        body = []
        for i, (row, shown) in enumerate(zip(rows, _table(rows, models), strict=True)):
            name = (f"<input name='name_{i}' value='{_escape(row.name)}' maxlength='64' aria-label='Name for row {i + 1}'>"
                    if row.renamable else f"{_escape(row.name)} <small>(its type comes from this name)</small>")
            body.append(f"<tr><td>{name}</td><td>{_escape(row.host)}</td><td>{_escape(shown['model'])}</td></tr>")
        content = (
            "<style>main{width:min(60rem,90vw);margin-top:3vh}table{width:100%}td{padding:.2rem .4rem;vertical-align:middle}"
            "td input{margin:.2rem 0}</style>"
            + (f"<p class='err'>{_escape(error)}</p>" if error else "")
            + "<p>Change the names, then save. Only the names in your inventory file change; addresses and logins stay as they are.</p>"
            "<form method='post'><input type='hidden' name='step' value='names'>"
            "<table><thead><tr><th>Name</th><th>Address</th><th>Model</th></tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table>"
            "<p><button type='submit' name='action' value='save'>Save names</button> "
            "<button type='submit' name='action' value='cancel'>Close without saving</button></p></form>"
        )
        return _page("Edit inventory", content)
    return render


def _final_names(rows: list[Row], values: dict[str, str]) -> dict[str, str]:
    """Old name -> new name for the rows that changed; raises InventoryError for a bad or repeated name."""
    names = []
    for i, row in enumerate(rows):
        new = values.get(f"name_{i}", row.name).strip() if row.renamable else row.name
        if not new:
            raise InventoryError(f"Row {i + 1} has no name")
        names.append(inventory.valid_name(new))
    if len({n.lower() for n in names}) != len(names):
        raise InventoryError("Each server needs its own name")
    return {row.name: new for row, new in zip(rows, names, strict=True) if new != row.name}


async def _run(session: Relay, rows: list[Row]) -> dict[str, Any]:
    page = FlowPage("Edit inventory")
    session.publish("edit_inventory", page.link() + "The user edits the names on that page. " + _SEEN + _KEEP_POLLING, url=page.url)
    try:
        page.show("<p>Reading the server models...</p>")
        models = await _models(rows)
        error = ""
        while True:
            fields = ("action",) + tuple(f"name_{i}" for i in range(len(rows)))
            try:
                values = await asyncio.wait_for(page.expect("names", _form(rows, models, error), fields), _TIMEOUT)
            except TimeoutError as exc:
                raise FlowError("Timed out waiting for the browser page") from exc
            if values["action"] == "cancel":
                page.finish("<p>Nothing was changed. You can return to your chat.</p>")
                return {"status": "cancelled", "next_step": "The user closed the page without saving; nothing changed."}
            if values["action"] != "save":
                error = "Choose Save names or Close without saving"
                continue
            try:
                renames = _final_names(rows, values)
                if not renames:
                    page.finish("<p>No names were changed. You can return to your chat.</p>")
                    return {"status": "no_changes", "next_step": "The user saved without changing any name."}
                saved = inventory.rename_entries(renames)
            except InventoryError as exc:
                error = str(exc)
                continue
            listing = "".join(f"<li>{_escape(old)} &rarr; {_escape(new)}</li>" for old, new in renames.items())
            page.finish(f"<p>Saved:</p><ul>{listing}</ul><p>You can return to your chat.</p>")
            return {
                "status": "saved",
                "renamed": [{"from": old, "to": new} for old, new in renames.items()],
                "servers": _table([Row(renames.get(r.name, r.name), r.kind, r.host) for r in rows],
                                  {renames.get(n, n): m for n, m in models.items()}),
                "saved_to": str(saved.path),
                "next_step": "Use the new names from now on; the old ones no longer work. Tell the user what was renamed.",
            }
    except BaseException as exc:
        reason = "Cancelled." if isinstance(exc, asyncio.CancelledError) else str(exc)
        page.finish(f"<p class='err'>{_escape(reason)}</p><p>Nothing was saved. Return to your chat.</p>")
        raise


async def _in_editor(rows: list[Row]) -> dict[str, Any]:
    source = inventory.source_file()
    assert source is not None
    models = await _models(rows)
    servers = _table(rows, models)
    if page_is_remote() or not open_in_editor(str(source)):
        return {
            "status": "not_opened", "path": str(source), "servers": servers,
            "next_step": f"Could not open an editor on the user's screen (this server may run on another computer). Tell them the "
            f"file is {source} and to open it themselves, or offer the page (mode web). " + _SEEN,
        }
    return {
        "status": "opened", "path": str(source), "servers": servers,
        "next_step": "The inventory file was opened in the user's default text editor; it holds passwords, so do not read it out. "
        "Names are the [section] headers. " + _SEEN + "Changes apply when the user saves the file.",
    }


async def start(mode: str) -> dict[str, Any]:
    global _session
    try:
        rows = inventory.list_rows()
    except InventoryError as exc:
        raise ToolError(str(exc)) from exc
    if not rows:
        raise ToolError("The inventory has no iLO or OneView entries yet. Add servers first with add_server or add_servers_start.")
    if mode == "editor":
        return await _in_editor(rows)
    if _session is not None and _session.task is not None and not _session.task.done():
        _session.task.cancel()
    session = Relay("Edit inventory failed: ", "Call edit_inventory_start to try again.")
    session.task = asyncio.create_task(_run(session, rows))
    _session = session
    await session.wait_for_news(5.0)
    return session.current()


async def status() -> dict[str, Any]:
    if _session is None or _session.task is None:
        raise ToolError("The inventory page is not open. Call edit_inventory_start first.")
    return await _session.status(_WAIT, "Call edit_inventory_status again.")
