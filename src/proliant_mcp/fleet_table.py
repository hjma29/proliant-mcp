"""Ready-made Markdown table and exact counts for a list of COM servers.

A model that is asked for a table from the raw JSON has to write every row itself (slow) and
tends to miscount. Here the server builds the table and the counts, so the model only shows them.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from typing import Any

DEFAULT_COLUMNS = ["name", "model", "health"]


def _short_model(model: str | None) -> str | None:
    """'HPE ProLiant Compute DL380a Gen12' -> 'DL380a Gen12' (the prefix is the same on every row)."""
    return re.sub(r"^(HPE )?ProLiant (Compute )?", "", model) if model else model


def _health(s: dict[str, Any]) -> str:
    return s.get("health") or "UNKNOWN"


def _yes_no(value: Any) -> str:
    return "Yes" if value else "No" if value is not None else "-"


def _subscription(s: dict[str, Any]) -> str | None:
    sub = s.get("subscription") or {}
    return " ".join(x for x in (sub.get("state"), sub.get("tier")) if x) or None


def _hw(s: dict[str, Any]) -> dict[str, Any]:
    return s.get("hardware") or {}


def _cpu_model(s: dict[str, Any]) -> str | None:
    hw = _hw(s)
    if not hw.get("cpu_gpu_known"):
        return "unknown"
    return ", ".join(f"{c['count']} x {c['model']}" for c in hw.get("cpu") or []) or "none"


def _gpu(s: dict[str, Any]) -> str | None:
    hw = _hw(s)
    if not hw.get("cpu_gpu_known"):
        return "unknown"
    return ", ".join(f"{g['count']} x {g['name']}" for g in hw.get("gpus") or []) or "none"


def _storage(s: dict[str, Any]) -> str | None:
    storage = _hw(s).get("storage") or {}
    if not storage.get("known"):
        return "unknown"
    groups = [d for c in storage.get("controllers") or [] for d in c.get("drives") or []] + list(storage.get("direct_drives") or [])
    return f"{', '.join(groups)} ({storage.get('total_gb', 0) / 1000:g} TB)" if groups else "no drives"


def _with_counts(items: list[str]) -> str:
    return ", ".join(f"{n} x {item}" if n > 1 else item for item, n in Counter(items).items())


def _storage_controllers(s: dict[str, Any]) -> str | None:
    storage = _hw(s).get("storage") or {}
    if not storage.get("known"):
        return "unknown"
    found = [f"{c['model']} fw {c.get('firmware') or '?'}" for c in storage.get("controllers") or []]
    return _with_counts(found) if found else "none (direct-attached drives)" if storage.get("direct_drives") else "none"


def _nics(s: dict[str, Any]) -> str | None:
    network = (_hw(s).get("network") or {})
    if not network.get("known"):
        return "unknown"
    return ", ".join(f"{a['name']} {a['ports']}p {a['mode'] or ''}".strip() for a in network.get("adapters") or []) or "none"


def _nic_firmware(s: dict[str, Any]) -> str | None:
    network = (_hw(s).get("network") or {})
    if not network.get("known"):
        return "unknown"
    return _with_counts([f"{a['name']} fw {a.get('firmware') or '?'}" for a in network.get("adapters") or []]) or "none"


def _memory(s: dict[str, Any]) -> str | None:
    memory = _hw(s).get("memory") or {}
    if not memory.get("known"):
        return "unknown"
    return "; ".join(f"{m['count']} x {m['size_gib']}GB {m['manufacturer']} {m['type'] or ''}".strip() for m in memory.get("modules") or []) or "none"


# column key -> (heading, value)
COLUMNS: dict[str, tuple[str, Callable[[dict[str, Any]], Any]]] = {
    "name": ("Name", lambda s: s.get("name")),
    "model": ("Model", lambda s: _short_model(s.get("model"))),
    "health": ("Health", _health),
    "power": ("Power", lambda s: s.get("power_state")),
    "connected": ("Connected", lambda s: _yes_no(s.get("connected"))),
    "ilo_ip": ("iLO IP", lambda s: (s.get("ilo") or {}).get("ip")),
    "ilo_host": ("iLO host", lambda s: (s.get("ilo") or {}).get("hostname")),
    "os": ("OS", lambda s: s.get("os")),
    "serial": ("Serial", lambda s: s.get("serial_number")),
    "cpu": ("CPU", lambda s: s.get("processor")),
    "generation": ("Gen", lambda s: s.get("generation")),
    "subscription": ("Subscription", _subscription),
    "oneview": ("OneView", lambda s: s.get("oneview")),
    "ilo_version": ("iLO firmware", lambda s: (s.get("ilo") or {}).get("version")),
    "firmware_bundle": ("Firmware bundle", lambda s: s.get("firmware_bundle_id")),
    "cpu_model": ("CPU model", _cpu_model),
    "gpu": ("GPUs", _gpu),
    "storage": ("Storage", _storage),
    "storage_controllers": ("Storage controllers", _storage_controllers),
    "nics": ("NICs", _nics),
    "nic_firmware": ("NIC firmware", _nic_firmware),
    "memory": ("Memory", _memory),
}

# These read COM's cached hardware inventory, one request per server, so they are fetched only when asked for.
HARDWARE_COLUMNS = {"cpu_model", "gpu", "storage", "storage_controllers", "nics", "nic_firmware", "memory"}
NETWORK_COLUMNS = {"nics", "nic_firmware"}  # also need the network adapter inventory


def pick_columns(columns: list[str] | None) -> list[str]:
    return [c for c in (columns or DEFAULT_COLUMNS) if c in COLUMNS] or DEFAULT_COLUMNS


# Names an assistant guesses from other tools' output (serial_number, power_state...) or from the heading.
COLUMN_ALIASES = {
    "serial_number": "serial", "serialnumber": "serial", "sn": "serial",
    "power_state": "power", "ilo": "ilo_ip", "ip": "ilo_ip", "ilo_address": "ilo_ip", "ilo_ip_address": "ilo_ip",
    "hostname": "ilo_host", "ilo_hostname": "ilo_host", "ilo_firmware": "ilo_version", "ilo_firmware_version": "ilo_version",
    "gen": "generation", "gpus": "gpu", "nic": "nics", "dimms": "memory", "drives": "storage", "cpus": "cpu",
    "storage_controller": "storage_controllers", "firmware_bundle_id": "firmware_bundle", "health_state": "health",
}


def column_alias(value: Any) -> Any:
    """Map a guessed column name to the real one (case, spaces and hyphens ignored); anything else is left for validation."""
    if not isinstance(value, str):
        return value
    key = "_".join(value.strip().lower().replace("-", " ").split())
    return key if key in COLUMNS else COLUMN_ALIASES.get(key, value)


def _cell(value: Any) -> str:
    text = "-" if value is None or value == "" else str(value)
    return " ".join(text.replace("|", "\\|").split())


# Above this many servers and with no columns asked for, the default answer is the compact grouped list.
COMPACT_ABOVE = 15


def grouped_table(groups: list[tuple[str, list[str]]], per_group: int | None, label: str, names: str) -> tuple[str, dict[str, str], int]:
    """A Markdown table, one row per group: ``label | count | names``. With *per_group* each group shows that many names
    and the rest go to the returned ``remaining`` (label -> names) for a follow-up; the third value is how many names are
    held back."""
    rows, remaining, hidden_total = [f"| {label} | Count | {names} |", "|---|---|---|"], {}, 0
    for group, members in groups:
        hidden = len(members) - (per_group or len(members))
        shown = _cell(", ".join(members[:per_group])) + (f", +{hidden} more" if hidden > 0 else "")
        rows.append(f"| {_cell(group)} | {len(members)} | {shown} |")
        if hidden > 0:
            remaining[group] = ", ".join(members[per_group:])
            hidden_total += hidden
    return "\n".join(rows), remaining, hidden_total


def _table(rows: list[dict[str, Any]], keys: list[str]) -> str:
    head = "| " + " | ".join(COLUMNS[k][0] for k in keys) + " |\n|" + "---|" * len(keys)
    body = ["| " + " | ".join(_cell(COLUMNS[k][1](s)) for k in keys) + " |" for s in rows]
    return "\n".join([head, *body])


def _compact(rows: list[dict[str, Any]], by_health: dict[str, int]) -> str:
    """Health summary, a table of only the servers that are not OK, then the OK servers grouped by model.

    A model has to write what it shows, at roughly 100 tokens a second: one line per server in a table
    is about twice the text of this list, with every server still named once with its model and health.
    """
    lines = [f"{len(rows)} servers: " + ", ".join(f"{n} {h}" for h, n in by_health.items())]
    problems = [s for s in rows if _health(s) != "OK"]
    if problems:
        lines += [f"Needs attention ({len(problems)}):", _table(problems, ["name", "model", "health"])]
    healthy: dict[str, list[str]] = {}
    for s in rows:
        if _health(s) == "OK":
            healthy.setdefault(COLUMNS["model"][1](s) or "unknown model", []).append(s.get("name") or "?")
    if healthy:
        lines.append(f"OK ({sum(len(n) for n in healthy.values())}), by model:")
        lines += [f"{m} ({len(n)}): {', '.join(n)}" for m, n in sorted(healthy.items(), key=lambda kv: -len(kv[1]))]
    return "\n".join(lines)


def build(rows: list[dict[str, Any]], columns: list[str] | None = None, extra_counts: dict[str, Any] | None = None) -> dict[str, Any]:
    """Counts and a Markdown table (or compact list) for COM server rows (as returned by ``com.server_row``)."""
    keys = pick_columns(columns)
    by_health = dict(Counter(_health(s) for s in rows).most_common())
    compact = columns is None and len(rows) > COMPACT_ABOVE
    shown = "No servers match."
    if rows:
        shown = _compact(rows, by_health) if compact else _table(rows, keys)
    counts: dict[str, Any] = {"by_health": by_health}
    # Only the counts that match a shown column, so a short table comes with a short answer.
    if "power" in keys:
        counts["by_power"] = dict(Counter(s.get("power_state") or "UNKNOWN" for s in rows).most_common())
    if "connected" in keys:
        counts["connected_to_com"] = {"yes": sum(1 for s in rows if s.get("connected")), "no": sum(1 for s in rows if not s.get("connected"))}
    if "subscription" in keys:
        counts["by_subscription"] = dict(Counter(_subscription(s) or "no subscription" for s in rows).most_common())
    if "gpu" in keys:
        gpus: Counter[str] = Counter()
        for s in rows:
            for g in _hw(s).get("gpus") or []:
                gpus[g["name"]] += g["count"]
        counts["gpus_by_model"] = dict(gpus.most_common())
        counts["servers_with_unknown_gpus"] = sum(1 for s in rows if not _hw(s).get("cpu_gpu_known"))
    if "memory" in keys:
        dimms: Counter[str] = Counter()
        for s in rows:
            for m in (_hw(s).get("memory") or {}).get("modules") or []:
                dimms[m["manufacturer"]] += m["count"]
        counts["dimms_by_maker"] = dict(dimms.most_common())
        counts["servers_with_unknown_memory"] = sum(1 for s in rows if not (_hw(s).get("memory") or {}).get("known"))
    counts.update(extra_counts or {})
    return {
        "total": len(rows),
        "counts": counts,
        "columns": ["Name", "Model", "Health"] if compact else [COLUMNS[k][0] for k in keys],
        "layout": "compact" if compact else "table",
        "table": shown,
        "note": "Show `table` to the user exactly as written (a compact list when layout is compact; every server is in it once). "
        "The counts are exact (computed by the server): quote them, do not recount. 'unknown' means COM has no inventory "
        "for that server, not that it has none. For a real table or more detail pass `columns`.",
    }
