"""`screwceus-local` command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import httpx

from . import paths
from .auth import TokenStore
from .backend import BackendClient, BackendError, BackendOffline, BackendUnauthenticated
from .core import CLIENT_NAME, poll_device_token

PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{paths.LAUNCH_AGENT_LABEL}.plist"


def build_core():
    from .bridge import BridgeClient
    from .core import Core
    from .outbox import Outbox

    tokens = TokenStore()
    backend = BackendClient(paths.api_base_url(), tokens.get)
    return Core(BridgeClient(), backend, Outbox(paths.home() / "outbox.sqlite3"), tokens)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .server import create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    key = paths.ensure_daemon_key()
    app = create_app(build_core(), key)
    uvicorn.run(app, host=paths.DAEMON_HOST, port=args.port, log_level="info")
    return 0


def cmd_login(_: argparse.Namespace) -> int:
    tokens = TokenStore()
    backend = BackendClient(paths.api_base_url(), tokens.get)

    async def run() -> int:
        try:
            data = await backend.device_code(CLIENT_NAME)
        except (BackendOffline, BackendError) as exc:
            print(f"Can't reach Screwceus at {paths.api_base_url()}: {exc}", file=sys.stderr)
            return 1
        print(f"Opening {data['verification_uri_complete']}")
        print(f"Confirm the code {data['user_code']} in the browser, then pick your organization and approve.")
        await asyncio.create_subprocess_exec("open", data["verification_uri_complete"])
        token = await poll_device_token(backend, data["device_code"], data.get("interval", 2),
                                        data.get("expires_in", 600))
        await backend.aclose()
        if not token:
            print("Login didn't complete (expired or denied).", file=sys.stderr)
            return 1
        tokens.set(token)
        where = "Keychain" if tokens.use_keychain else paths.home() / "token"
        print(f"Signed in. Token stored in {where}.")
        return 0

    return asyncio.run(run())


def cmd_status(_: argparse.Namespace) -> int:
    from .outbox import Outbox

    tokens = TokenStore()

    async def run() -> None:
        async with httpx.AsyncClient(timeout=2.5) as client:
            try:
                r = await client.get(f"http://{paths.DAEMON_HOST}:{paths.DAEMON_PORT}/healthz")
                daemon = "running" if r.status_code == 200 else f"http {r.status_code}"
            except httpx.TransportError:
                daemon = "not running"
            try:
                r = await client.get(f"{paths.BRIDGE_URL}/v1/health")
                fusion = "ok" if r.status_code == 200 else "busy" if r.status_code == 503 else f"http {r.status_code}"
            except httpx.TimeoutException:
                fusion = "busy"
            except httpx.TransportError:
                fusion = "unavailable"
        backend = BackendClient(paths.api_base_url(), tokens.get)
        try:
            await backend.me()
            api = "ok"
        except BackendOffline:
            api = "offline"
        except BackendUnauthenticated:
            api = "unauthenticated (run `screwceus-local login`)"
        except BackendError as exc:
            api = f"error {exc.status_code} {exc.detail}"
        await backend.aclose()
        outbox = Outbox(paths.home() / "outbox.sqlite3")
        print(f"daemon:   {daemon}")
        print(f"backend:  {api} ({paths.api_base_url()})")
        print(f"fusion:   {fusion}")
        print(f"pending:  {outbox.pending_count()}")
        for capture_id, error in outbox.failed():
            print(f"rejected: {capture_id}: {error}")

    asyncio.run(run())
    return 0


def agent_plist() -> dict:
    home = paths.home()
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")}
    if os.environ.get("SCREWCEUS_HOME"):
        env["SCREWCEUS_HOME"] = os.environ["SCREWCEUS_HOME"]
    return {
        "Label": paths.LAUNCH_AGENT_LABEL,
        "ProgramArguments": [sys.executable, "-m", "screwceus_local.cli", "serve"],
        "EnvironmentVariables": env,  # PATH from install time, so the daemon finds `claude`
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Interactive",
        "WorkingDirectory": str(home),
        "StandardOutPath": str(home / "daemon.log"),
        "StandardErrorPath": str(home / "daemon.log"),
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def cmd_install_agent(_: argparse.Namespace) -> int:
    paths.ensure_daemon_key()
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.write_bytes(plistlib.dumps(agent_plist()))
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{domain}/{paths.LAUNCH_AGENT_LABEL}")
    result = _launchctl("bootstrap", domain, str(PLIST_PATH))
    if result.returncode != 0:
        print(f"launchctl bootstrap failed: {result.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"Installed {PLIST_PATH}; logs in {paths.home() / 'daemon.log'}")
    return 0


def cmd_uninstall_agent(_: argparse.Namespace) -> int:
    _launchctl("bootout", f"gui/{os.getuid()}/{paths.LAUNCH_AGENT_LABEL}")
    PLIST_PATH.unlink(missing_ok=True)
    print(f"Removed {PLIST_PATH}")
    return 0


def cmd_mcp_stdio(_: argparse.Namespace) -> int:
    from .tools import HttpOps, build_mcp

    build_mcp(HttpOps()).run("stdio")
    return 0


def cmd_print_mcp_config(_: argparse.Namespace) -> int:
    key = paths.ensure_daemon_key()
    url = f"http://{paths.DAEMON_HOST}:{paths.DAEMON_PORT}/mcp"
    print("Claude Code:")
    print(f'  claude mcp add --transport http screwceus {url} --header "X-Daemon-Key: {key}"')
    print()
    print("Claude Desktop (add to ~/Library/Application Support/Claude/claude_desktop_config.json):")
    snippet = {"mcpServers": {"screwceus": {"command": sys.executable,
                                             "args": ["-m", "screwceus_local.cli", "mcp-stdio"]}}}
    print(json.dumps(snippet, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screwceus-local", description="Screwceus local daemon")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the daemon on 127.0.0.1:47820")
    serve.add_argument("--port", type=int, default=paths.DAEMON_PORT)
    serve.set_defaults(func=cmd_serve)
    for name, func, help_text in [
        ("login", cmd_login, "sign in with the browser device flow and store the token"),
        ("status", cmd_status, "show backend, Fusion and outbox state"),
        ("install-agent", cmd_install_agent, "run the daemon at login (LaunchAgent)"),
        ("uninstall-agent", cmd_uninstall_agent, "remove the LaunchAgent"),
        ("mcp-stdio", cmd_mcp_stdio, "stdio MCP server proxying to the daemon (Claude Desktop)"),
        ("print-mcp-config", cmd_print_mcp_config, "print Claude Code / Desktop MCP setup"),
    ]:
        sub.add_parser(name, help=help_text).set_defaults(func=func)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
