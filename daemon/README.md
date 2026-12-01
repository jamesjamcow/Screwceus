# screwceus-local

The local daemon between the Fusion add-in, the Screwceus overlay and the Screwceus API. It listens on
`127.0.0.1:47820` and:

- serves the overlay API (`/overlay/*`): the context for the selected body (its fastener lines, hole drift,
  issues, project totals), keystroke previews from the command grammar, and commits;
- reads the design through the Fusion bridge (`127.0.0.1:47821`), tags bodies with anchors and reconciles
  them with the API;
- queues commands in `outbox.sqlite3` while the API is unreachable and retries them every 10 s;
- runs `claude -p` (Haiku, on your Claude subscription, never an API key) only when you ask Claude to
  read a command the grammar didn't understand;
- serves the same operations to Claude Code and Claude Desktop as MCP tools at `/mcp`.

The wire contract is `docs/contracts.md` §3. Local files live in `~/Library/Application Support/Screwceus/`
(`SCREWCEUS_HOME` overrides it).

## Setup

From the repository root:

```sh
uv sync --all-packages
uv run screwceus-local login      # opens the browser; approve the code, pick the org
uv run screwceus-local serve      # foreground, 127.0.0.1:47820
```

`login` stores the personal access token in the Keychain (service `com.screwceus.local`, account
`api-token`), or in a 0600 `token` file when the Keychain is unavailable. The API base URL comes from
`config.json` (default `http://localhost:8000`).

To run the daemon at login instead of in a terminal:

```sh
uv run screwceus-local install-agent     # ~/Library/LaunchAgents/com.screwceus.local.plist, KeepAlive
uv run screwceus-local uninstall-agent
```

The agent runs this checkout's virtualenv Python and copies your current `PATH` so it can find `claude`.
Logs go to `daemon.log` in the app-support directory.

`uv run screwceus-local status` shows whether the daemon, the API and Fusion are reachable and how many
commands are queued.

## Connecting Claude

`uv run screwceus-local print-mcp-config` prints both snippets with your key filled in.

Claude Code (Streamable HTTP, straight to the daemon):

```sh
claude mcp add --transport http screwceus http://127.0.0.1:47820/mcp --header "X-Daemon-Key: <key>"
```

The key is in `~/Library/Application Support/Screwceus/daemon.key`.

Claude Desktop uses a stdio proxy (`mcp-stdio`) that forwards each tool call to the running daemon with the
key. Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{"mcpServers": {"screwceus": {"command": "/path/to/Screwceus/.venv/bin/python",
                              "args": ["-m", "screwceus_local.cli", "mcp-stdio"]}}}
```

Tools: `get_context`, `preview_command`, `apply_command` (grammar only; on a parse error it returns the error
so Claude rephrases), `undo`, `get_bom`, `list_issues`, `resolve_issue`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `fusion: unavailable` | Fusion is closed or the add-in isn't running, or `bridge.key` doesn't exist yet. Start the add-in. |
| `fusion: busy` | Fusion's main thread didn't answer within 2 s (a long recompute). The overlay keeps the last context. |
| `backend: unauthenticated` | No token or it was revoked. Run `screwceus-local login`. |
| `backend: offline`, `pending_writes` > 0 | The API is down. Commands are queued and sent in order, with their original `capture_id`, when it's back. |
| `status` lists `rejected:` rows | The API refused a queued command with a 4xx (e.g. 409). It won't be retried. |
| 401 from the daemon | Missing or wrong `X-Daemon-Key`. Only `/healthz` is open. |
| 421 from `/mcp` | The Host header isn't `127.0.0.1` or `localhost` (DNS-rebinding protection). |
| Ask Claude: "isn't installed" | `claude` isn't on the daemon's `PATH`. Re-run `install-agent` from a shell where `which claude` works. |
| Ask Claude: "Not logged in" | Run `claude` once and sign in with your subscription. |

## Development

```sh
uv run pytest daemon/tests
uv run ruff check daemon
```

`core.py` owns all behaviour; `server.py` and `tools.py` are adapters. The rules for issues, drift and
previews are pure functions in `logic.py`. Tests use fakes for the bridge and the API and a fake runner for
`claude`; they never call the real CLI.
