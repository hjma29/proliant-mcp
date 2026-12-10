# proliant-mcp

**proliant-mcp** turns AI agents into your assistant for managing HPE compute: **HPE ProLiant** servers (iLO), **HPE Compute Ops Management** (GreenLake) and **HPE Synergy / OneView**, all from one conversation. It's an [MCP](https://modelcontextprotocol.io) server for Claude, GitHub Copilot, Codex and other AI assistants. Describe what you want in plain English instead of remembering which GUI screen or CLI command does it.

Ask things like *"which servers in Compute Ops Management are critical and why"*, *"show a table of each server's storage controller and GPU"* or *"any active OneView alerts on the Synergy frame"*.

Everything is read-only except two opt-in actions, each confirmed by you on a local page: *"update my iLO firmware"* (you pick the servers, the version and sequential or parallel, see how long each phase takes and watch the flash progress; see [Tools](https://github.com/hjma29/proliant-mcp/blob/main/docs/tools.md#ilo-firmware-update)), and *"power cycle this server and record its console"* (it forces the server off and on while recording the iLO remote console to an mp4 until the boot settles; needs the optional `console` extra, see [Tools](https://github.com/hjma29/proliant-mcp/blob/main/docs/tools.md#power-cycle-with-a-console-recording)).

## Install

Watch the 7-minute walkthrough: install from this README with VS Code and GitHub Copilot, check it is running, then add iLO, OneView and Compute Ops Management and ask a question about each.

[![Watch the proliant-mcp demo on YouTube: install, then add iLO, OneView and Compute Ops Management](https://raw.githubusercontent.com/hjma29/proliant-mcp/main/docs/images/demo-video.jpg)](https://youtu.be/pKp2j-1-p7g)

### Option 1: ask your AI agent

Paste this into your AI agent (Claude, GitHub Copilot, Codex, ...):

> Install the proliant-mcp MCP server for me. Follow the instructions at https://raw.githubusercontent.com/hjma29/proliant-mcp/main/AGENTS.md (install uv first if it is missing), then tell me when to restart you.

### Option 2: manual

**Step 1.** Install [uv](https://docs.astral.sh/uv/) (no admin rights, no git needed).

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Step 2.** Add proliant to your AI client, then restart it.

- **VS Code (GitHub Copilot):** open *View > Command Palette*, run **MCP: Open User Configuration**, pick **Copilot Global**, then paste this and save:

  ```json
  {"mcpServers": {"proliant": {"type": "stdio", "command": "uvx", "args": ["--python", "3.13", "proliant-mcp@latest"], "tools": ["*"]}}}
  ```

- **Claude Desktop:** *Settings > Developer > Edit Config*: `{"mcpServers": {"proliant": {"command": "uvx", "args": ["--python", "3.13", "proliant-mcp@latest"]}}}`
- **Claude Code:** `claude mcp add --scope user proliant -- uvx --python 3.13 proliant-mcp@latest`
- **Any client with an "Add MCP server" form** (name, transport, command, args, environment): fill it in like this, then restart the client.

  | Field | Value |
  |---|---|
  | Name | `proliant` (any name you like) |
  | Transport | `stdio` |
  | Command | `uvx` |
  | Args | `--python 3.13 proliant-mcp@latest` |
  | Environment | leave empty |

  Don't put passwords in the form. After it connects, ask your assistant to add your servers (see below); passwords are typed on a page on your own computer. Some forms want the args one per line instead of separated by spaces. If the client cannot find `uvx`, use its full path as the Command, as described below.

- **Codex, opencode and others:** see [AGENTS.md](https://github.com/hjma29/proliant-mcp/blob/main/AGENTS.md).

`--python 3.13` keeps uv off the newest Python (3.15), which some dependencies do not support yet. If the client cannot find `uvx`, put its full path in `command`: `C:\Users\<you>\.local\bin\uvx.exe` on Windows, `/Users/<you>/.local/bin/uvx` on macOS.

## Connect your servers

Just ask your assistant, and it guides you in the chat:

- *"Sign in to HPE GreenLake"* for Compute Ops Management. If your chat cannot show pop-ups, it gives you a link to a page on your own computer to type your email.
- *"Add my iLO"* or *"add my OneView"*, or *"import my servers from a file"* (`.ini` or `.csv`).

Passwords are typed on a page on your own computer, never in the chat.

## Update

`proliant-mcp@latest` picks up new releases whenever your AI app starts the server, so to update just quit and reopen the app (or use its MCP restart or reload, if it has one: VS Code **MCP: List Servers > proliant > Restart**, Copilot CLI `/mcp reload`). Nothing needs installing or editing, and an assistant that sees "update available" should only tell you that. To stay on one version, use `proliant-mcp@X.Y.Z`. To check what you run: `uvx --python 3.13 proliant-mcp@latest --check --connect`.

## More

[Tools](https://github.com/hjma29/proliant-mcp/blob/main/docs/tools.md) | [Configuration](https://github.com/hjma29/proliant-mcp/blob/main/docs/configuration.md) (inventory file, environment variables, API client) | [Advanced](https://github.com/hjma29/proliant-mcp/blob/main/docs/advanced.md) (pinning, testing, skills, security) | [Changelog](https://github.com/hjma29/proliant-mcp/blob/main/CHANGELOG.md)

Credentials stay on your computer and are never sent to the AI model. MIT licensed; not an official HPE product.

<!-- mcp-name: io.github.hjma29/proliant-mcp -->
