# Tools

**Start here:** `list_servers` returns every configured iLO, OneView appliance and COM account.
With `generation` (for example `13` or `Gen13`) or `model` (for example `DL380`) it counts and lists the
matching servers across the iLO inventory, every COM account and every OneView appliance instead, in one
call. Servers are merged by serial number, so one that is in the iLO inventory and in COM is counted once
and shows both sources (`ilo+com`); `counts.by_source` counts each source on its own. It reads each iLO's
identity (two requests), COM's server list and OneView's server hardware, about 1 to 3 s. Up to 15
matches it is a short table; above that each model shows 3 names and the rest come back in `remaining`
for a follow-up. A filter that matches nothing returns `available`: the generations and models that do
exist (and `unknown_generation`: servers with no model or generation in any source). A source that fails
is named in `source_errors`, not silently counted as empty. `com_list_servers_table` also returns
`available` when its filters match nothing.

**Local cache.** Almost every read tool answers from a local SQLite cache in milliseconds: inventory
(hardware, firmware, catalogs) and state (health, power, alerts, logs, links), cache first: it is served at
any age (kept up to 7 days) and the assistant ends the reply with one line, `Note: data collected 46 min ago, say
'refresh' for the latest.` Each
answer has `data_age` (source, `as_of`, `minutes_old`); `refresh=true` reads live. Tools that change a
server or sign in, and the raw `*_get` tools, are always live. Tools that returned a list now return
`{"result": [...], "data_age": {...}}`. The server refreshes the cache about every hour on its own (`set_inventory_cache` `poll_minutes`); `proliant-mcp poll` does it from cron.
See [configuration](configuration.md#local-cache).
`find_server` tells you which server a name, iLO IP or hostname, serial or OS hostname belongs to,
searching the iLO inventory, every COM account and every OneView appliance at once; for an address
none of them knows, it reads that iLO's login-free identity pages (iLO model, server model, serial).

## iLO (one server)

| Tool | What it returns |
|---|---|
| `get_server_summary` | Model, product ID, serial, power and POST state, health, UID, BIOS and iLO version, CPU/memory totals, and the OS: whether one is running and which (from the HPE agent), boot progress (stuck in POST or BIOS setup), OS loader entries (`Ubuntu`, `VMware ESXi`) and `boot_order`, the UEFI boot options in the order the firmware tries them (USB, network, OS loaders, drives); this is not the boot device, which is in `get_storage` |
| `get_fleet_summary` | `get_server_summary` (with OS and boot state) for all configured iLOs in parallel; failures are per server |
| `get_ilo_info` | iLO model and firmware version/date, license, COM connection status, iLO IP/MAC/DHCP/DNS |
| `get_health` | Overall and per-subsystem health, fan and power-supply redundancy |
| `get_firmware_inventory` | Every firmware component and version |
| `get_processors` | CPUs and GPUs |
| `get_memory` | Total, populated/empty slots, each DIMM |
| `get_inventory_snapshot` | Processors, memory and firmware for one or more iLOs, served from the local cache (on by default); each category says `cache` or `live` and when it was collected; `refresh=true` forces a live read. Not for health or power |
| `get_storage` | Controllers, drives, RAID volumes; an HPE NS204 (two M.2 NVMe drives in RAID 1, HPE's "boot device") is marked `boot_device` |
| `get_network_adapters` | NICs, ports, MACs, link, LLDP neighbor (switch and port) |
| `get_event_log` | Newest IML (hardware), IEL (iLO) or Security Log entries, filter by severity (exact or `min_severity`), time window (`since`/`until`: `7d`, `24h`, a date) and message text; entries with a wrong iLO clock are flagged and listed last; `summary` groups identical messages with counts and first/last time |
| `get_fleet_event_summary` | Significant events for many iLOs in one call: per server, Warning and Critical (by default) IML, IEL or Security Log entries grouped by message, most severe first |
| `get_ilo_logins` | Who logged in to the iLOs, for many servers in one call: logins per day, by type, user and source IP/host, failed logins and lockout alerts; says when a log wrapped before the window start; proliant-mcp's own sessions are counted separately (`include_this_computer` to count them) |
| `redfish_get` | Raw read-only GET of any `/redfish/v1/...` resource |
| `get_usage_stats`, `set_usage_stats` | Local counters of which tools are called (on by default, can be turned off): calls, errors and time per tool and client, calls per day and the longest bursts of calls. Only names and timings, on this computer (see [Configuration](configuration.md)) |
| `get_inventory_cache_status`, `set_inventory_cache`, `clear_inventory_cache` | Check, turn off or change the lifetime of, or clear the local snapshot cache (see [Configuration](configuration.md)); the last two only change files on this computer |

## iLO firmware update

The only tools that change a server (with the power cycle below). Nothing is flashed unless the user picks and confirms it on a local page.

| Tool | What it does |
|---|---|
| `ilo_firmware_list_updates` | Read-only. Installed iLO firmware and the newer versions in HPE's firmware repository (downloads.linux.hpe.com/SDR, the newest firmware packs for the server's generation), with release dates, the steps each version needs (a package's `MinimumActiveVersion` can force an older one first, e.g. iLO 7 1.21.00 -> 1.24.00 -> 1.25.02) and about how many minutes |
| `ilo_firmware_update_start` | Opens a local page listing every configured iLO with the versions it can take. The user ticks servers, picks a version for each, chooses **sequential** (one at a time, stops after a failure) or **parallel** (all at once), reviews the plan with time estimates and clicks Start. The same page then shows live progress. `servers`, `version` and `mode` only pre-fill the page |
| `ilo_firmware_update_status` | Progress: the page step the user is on, then per server the step (`1/2`), phase, flash percent, elapsed and minutes left; at the end `done`, `partly_done` or `failed` per server. Waits up to 40 s for a change |

Each step takes about 10 minutes:

| Phase | About | What happens |
|---|---|---|
| downloading | 1 min | the iLO downloads and checks the package from HPE (it needs internet access, or a proxy set on the iLO) |
| flashing | 5-6 min | the iLO writes the new firmware; `flash_percent` shows progress |
| activating | 1-2 min | flash finished; the iLO prepares to restart |
| resetting | 2-3 min | the iLO restarts: web UI, Redfish and remote console are unreachable. The host OS keeps running |
| verifying | seconds | the iLO is back on the new version |

The times start from measurements on iLO 7; after each real update proliant-mcp saves the measured phase times (`~/.config/proliant-mcp/firmware-history.json`) and later estimates use their median. The update runs inside the proliant-mcp process and continues without the chat, so an assistant can hand the polling to a background sub-agent. Progress is also saved to `~/.config/proliant-mcp/firmware-update.json`, which another proliant-mcp process reads when it has no update of its own. If the proliant-mcp process stops, a flash that already started still finishes on the iLO; check with `get_ilo_info`.

## Power cycle with a console recording

Also opt-in: nothing is powered off unless the user confirms it on a local page. Needs the `console` extra (see below).

| Tool | What it does |
|---|---|
| `ilo_power_cycle_record_start` | For one server (`server`). Opens a local page that shows the server (model, serial, power and POST state) and exactly what will happen; the user clicks the red button to confirm. Then it signs in to the iLO web UI in a headless browser on this computer, opens the iLO HTML5 remote console and records it while it forces the server off (Redfish `ForceOff`), waits 10 s and powers it on. It watches POST until it stays finished for 60 s (gives up after 25 minutes) and saves an **mp4** of the whole boot: no signal, BIOS POST, the HPE splash and whatever the server ends in (an OS, the boot menu, "no bootable devices"), plus a screenshot of the last frame. Works on iLO 5, 6, 7 and 8 |
| `ilo_power_cycle_record_status` | Progress: phase (`opening console`, `powering off`, `off`, `powering on`, `booting`, `encoding`, `done`), the server's power and POST state, elapsed time and, at the end, the mp4 path and the seconds spent in each phase. Waits up to 40 s for a change |

A Gen13 server with 64 GB took about 6 minutes from power-on to a settled POST. The run is a background task of the proliant-mcp process and continues without the chat; progress is also saved to `~/.config/proliant-mcp/power-cycle-recording.json`, which another proliant-mcp process reads, so an assistant can hand the polling to a sub-agent. Videos go to `~/.config/proliant-mcp/recordings/`. If the recording fails after the server was forced off, the tool powers it back on. The tool does not upload the video anywhere.

The browser part is optional, so the default install stays small. Run the server with the extra, for example `uvx --python 3.13 "proliant-mcp[console]@latest"` (or `pip install "proliant-mcp[console]"`). The first recording downloads Playwright's ffmpeg (about 10 MB) and uses Microsoft Edge or Google Chrome if the computer has one, otherwise a Chromium download. Without the extra the start tool says how to install it and changes nothing. The browser signs in to the iLO web UI with the stored iLO login and records its console; the password is not shown to the model or written anywhere.

## HPE Compute Ops Management (fleet)

| Tool | What it returns |
|---|---|
| `com_get_overview` | Fleet report: counts by health, power, connection, generation, model; servers needing attention; disconnected servers; soonest subscription expirations; active alerts by severity |
| `com_list_servers` | Every COM server (filter by health, connected, name): serial, model, health, power, iLO, OS, subscription, firmware bundle. `include_hardware` adds CPU, GPU and storage controller / drive columns Hidden by default: `com_list_servers_table` does the same (set `PROLIANT_MCP_COM_LIST=several` to show it) |
| `com_list_servers_table` | The COM servers ready to show, plus exact counts, for when you want to see the list. With no `columns`, a fleet of more than 15 servers comes back as a compact list (health summary, a table of the servers that are not OK, the OK ones grouped by model), which a model writes out in a few seconds instead of re-typing 49 table rows. With `columns` you get a real table of exactly the columns you ask for: name, model, health, power, connected, iLO IP, iLO firmware, firmware bundle, OS, serial, or GPUs, storage drives, storage controllers (model and firmware), NICs, NIC firmware (model and firmware) and CPU model (these read COM's cached inventory per server, about 2 s for 49 servers, and say `unknown` where COM has none). `generation` (for example `Gen11`) keeps one server generation; `storage_controller` (for example `NS204` or `MR416`, any case, dashes and spaces ignored) keeps the servers that have such a controller, shows their controllers by default and counts servers without it and servers COM has no storage inventory for (unknown, not absent); `com_list_servers`, `com_list_nics` and `com_hardware_report` take it too. Hardware filters answer most fleet questions in one call and combine: `gpu_model` (for example `H100`), `cpu_contains` (`AMD`, `EPYC`, `Xeon`), `nic_ports` (exactly N ports), `dimm_maker` (`Hynix` and `SK Hynix` are one maker), `direct_attached` (true or false) and `storage_over_tb`; `nic_mode` (`InfiniBand`, `FibreChannel`, `Ethernet`) with `linked_only` (a link up); each adds its own column by default (`memory` is a column too) and counts servers without inventory as unknown. `group_by` (`nic`, `gpu`, `memory`, `cpu`, `storage_controller`, `ilo_version`, `subscription`, `model`) returns one row per adapter, GPU, DIMM kind, CPU, controller, iLO version or model with the server count and names, plus exact fleet totals (GPUs, linked ports per mode) in `counts`. A single `nic_ports`, `nic_mode`, `gpu_model` or `cpu_contains` filter with no `columns` (or only name, model, health and its own column) groups by default, so every route to the same question shows the same table. The counts match the columns shown and are computed by the server, not guessed |
| `greenlake_list_services` | Every HPE GreenLake service and where each is provisioned in your workspace (Compute Ops Management, Data Services, Aruba Central, ...) |
| `com_hardware_report` | Whole-fleet hardware table, compact: servers with identical hardware grouped, with model, CPU, storage controllers and drives, direct-attached drives, GPUs and NICs (with mode), plus NIC mode totals and `no_inventory` (servers COM has no hardware data for at all); `storage_controller` keeps only servers with that controller (for example `NS204`) Hidden by default: `com_list_servers_table` does the same (set `PROLIANT_MCP_COM_LIST=several` to show it) |
| `com_list_nics` | NIC / HBA report for the whole fleet in one call: per server each adapter's mode (Ethernet, InfiniBand, FibreChannel), ports up and link speeds; totals by mode (and the most used), by adapter model (cards, ports, ports up, speeds) and link speed. `ports` (for example `4` for "servers with 4-port NICs") keeps adapters with exactly that many ports and answers with a short list instead: exact counts and the servers grouped by adapter model, each with ports up out of ports. Up to 15 matching adapters every server is named; above that each model shows 3 names and the rest come back in `remaining`, so the assistant can show the full list on request without another call. `detail` returns the full per-server report for those adapters; `linked_only` also requires a port up. Servers COM has no network data for are counted as unknown, not absent. A model writes the answer at roughly 200 tokens a second, so a grouped list of 14 servers takes about 2.5 s to write instead of about 7 s for the full report Hidden by default: `com_list_servers_table` does the same (set `PROLIANT_MCP_COM_LIST=several` to show it) |
| `com_list_memory` | DIMMs across the COM fleet from COM's cached inventory: the DIMM makers with exact server and DIMM counts (Hynix and SK Hynix are one maker), or with `manufacturer` (for example `Hynix`) a table of the servers that have them with DIMM count, size, type, speed and part number. Servers COM has no memory data for are listed as unknown Hidden by default: `com_list_servers_table` does the same (set `PROLIANT_MCP_COM_LIST=several` to show it) |
| `com_list_gpus` | GPU report for the whole fleet in one call (`gpu_model`, e.g. `H100`, lists only servers with that GPU): per server model, iLO firmware, CPU and GPUs, totals by GPU model, servers with no cached inventory Hidden by default: `com_list_servers_table` does the same (set `PROLIANT_MCP_COM_LIST=several` to show it) |
| `get_com_inventory_snapshot` | COM hardware inventory for the fleet (optionally filtered by name), served from the local cache when fresh; each server says `cache` or `live` and when it was collected |
| `com_get_server` | One server by name, serial, iLO IP or id: per-subsystem health, firmware inventory, CPU and GPUs (with serial numbers), NIC ports (mode, link, speed, MAC), last firmware update, active alerts |
| `com_list_alerts` | Newest alerts, uncleared by default; filter by server and severity |
| `com_server_usage` | Busiest servers over the last N days (default 30; COM keeps 180 days of utilization and energy data, so a longer period, such as this year, covers the last 180 days and says so. With `server` (a name, serial or iLO IP) it returns that one server's real CPU utilization per day instead, for a trend or line chart): average and peak CPU utilization and energy (kWh, share of the fleet, cost) per server, ranked by CPU or energy, with the fleet's kWh, cost and CO2e. Read from COM's utilization and energy data (`utilization-by-entity`, `energy-by-entity`); servers COM has no data for are counted, not ranked |
| `com_list_activities` | COM's event log, about three months kept: connected or disconnected, power off, health changes, firmware updates and settings changes per server (`server`, `key`, `days`). A few events name the user who acted, with part of the address hidden by COM (`with_user`). Counts by event and user, and the log's oldest and newest event, so you can tell when an older event is simply gone |
| `greenlake_audit_log` | The HPE GreenLake audit log of the workspace: who did what from which IP (sign-ins, API clients created or deleted, console launches), filtered by `user`, `category`, `ip` and `days`, with counts by user, category and IP. Account level, not per server, and GreenLake keeps only a short window (11 days on the lab account) |
| `greenlake_list_devices` | The GreenLake device inventory of the workspace (servers, switches, storage): when each device entered it, which service it is assigned to and its subscription tier and end (`search`, `assigned`, `device_type`). No record says who added a device. Blades that join COM through OneView have no device record |
| `com_list_jobs` | Newest jobs (firmware updates, inventory, OneView sync) with state and result |
| `com_list_groups` | Server groups, members and firmware / iLO-settings compliance |
| `com_list_firmware_bundles` | SPPs and patch bundles available in COM |
| `com_api_get` | Raw read-only GET of any `/compute-ops-mgmt/...` resource (secrets redacted) |

## HPE OneView / Synergy

| Tool | What it returns |
|---|---|
| `oneview_get_appliance` | Appliance model and version, appliance resource health, resource counts, server status, active alerts by severity |
| `oneview_list_server_hardware` | Servers: status, power, profile, enclosure/bay, CPU, memory, ROM, OS, iLO |
| `oneview_get_server_hardware` | One server by name, OS hostname, serial or iLO IP: firmware components and active alerts |
| `oneview_list_server_profiles` | Profiles: assigned hardware, template and compliance, firmware baseline |
| `oneview_list_alerts` | Newest alerts (active by default) with corrective action |
| `oneview_list_enclosures` | Synergy frames: status, bays, Composers, power, PSUs, failed fans |
| `oneview_list_interconnects` | Virtual Connect / switch modules: model, firmware, status, IP |
| `oneview_list_uplink_sets` | Synergy uplink status in one call: each uplink set's status, networks (with VLAN) and ports (module, port, linked, Active / StandBy role, speed, LLDP neighbor switch and port), with issues (no networks, unlinked ports, no module redundancy) and related alerts |
| `oneview_list_firmware_baselines` | SPP / Synergy Service Packs uploaded to OneView |
| `oneview_rest_get` | Raw read-only GET of any `/rest/...` resource (sessions and users blocked, secrets redacted) |

## Setup (pop-ups in the chat)

| Tool | What it does |
|---|---|
| `add_server` | Add one iLO or OneView: pop-up for type, address, name and user name, then a secure page for the password; the login is checked before saving |
| `import_inventory` | Import many from an `.ini` or `.csv` file whose path you type in a pop-up; optional shared password and login checks |
| `com_login` | Sign in to HPE GreenLake with pop-ups (email, then Okta Verify number or a secure password page); creates a GreenLake API client for you (see [Configuration](configuration.md)) |
| `com_login_start`, `com_login_status` | The same sign-in for clients that show no pop-ups: the assistant asks for your email and tells you the Okta Verify number (or gives you the password page link) in the chat |
| `add_server_start`, `add_server_status` | `add_server` for clients that show no pop-ups: the assistant asks for the address in the chat and gives you the secure password page link |
| `add_servers_start`, `add_servers_status` | Add many iLOs from an IPv4 range, a list, or a CSV, INI, text or Excel file on a local page: preview, one shared login, check each iLO, choose what to save |
| `edit_inventory_start`, `edit_inventory_status` | Edit your inventory: by default a local page with a table of name, address and model (read from each iLO) where you rename servers; `mode: editor` opens the inventory file in your default text editor instead. Only the `[name]` lines change; passwords are never shown |
| `greenlake_list_api_clients_start`, `greenlake_api_clients_status` | List your own personal GreenLake API clients (name, client ID, created, and whether this computer's saved login uses it). Signs you in like `com_login_start`; changes nothing, shows no secrets. Useful when you hit GreenLake's limit on API clients |
| `greenlake_delete_api_clients_start` (then `greenlake_api_clients_status`) | Delete personal GreenLake API clients **you choose**: after sign-in, a page on your own computer lists them with check boxes; you tick, review and confirm there. The AI cannot pick or confirm for you. Marked destructive; anything using a deleted client stops working |

Every other tool is annotated `readOnlyHint`. The setup tools change no server: `add_server`,
`add_server_start`, `edit_inventory_start` and `import_inventory` only edit the inventory file on this computer, `com_login` also creates a
GreenLake API client, and `greenlake_delete_api_clients_start` deletes the API clients you tick and confirm on its page. None of them takes a password (or, for `import_inventory`, a file path) as an
argument, so the AI cannot see a password or choose which file is read.

The server also publishes one MCP resource, `proliant://guide`: a short text saying which tool answers which kind of question. Assistants that list resources (for example OpenCode's `list_mcp_resources`) find the server and its tools that way.

The GreenLake and Compute Ops Management API endpoints behind these tools, with what each returns and its limits, are listed in [greenlake-api.md](greenlake-api.md).
