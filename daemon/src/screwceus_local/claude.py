"""Claude fallback: turn free text the grammar rejected into an Intent with `claude -p`.

Runs on James's Claude subscription: ANTHROPIC_API_KEY is removed from the child environment so
the CLI cannot bill an API key. Only called on an explicit "ask Claude".
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
from collections.abc import Awaitable, Callable
from functools import cache
from typing import Any

from pydantic import ValidationError
from screwceus_fasteners import HoleGroup, describe_holes

from .logic import finish_preview
from .models import IntentAdapter, Preview

TIMEOUT_S = 60.0

# (argv, env, timeout) -> (returncode, stdout, stderr). Raises FileNotFoundError / TimeoutError.
Runner = Callable[[list[str], dict[str, str], float], Awaitable[tuple[int, str, str]]]

_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "minItems", "maxItems", "discriminator"}

EXAMPLES = """\
add 3 m3x12 screws            -> {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12, "head": null}, "quantity": 3}]}
+2 m3 nuts and 2 m3 washers   -> add, two items: nut M3 (length_mm null) ×2, washer M3 ×2
add m3x12 button head         -> add, screw M3 length 12 head "button", quantity null (filled from holes later)
add 2 m3 heat-set inserts     -> add, kind "insert", thread M3, quantity 2
add 2 4-40 x 1/4" screws      -> add, screw thread "#4-40", length_mm 6.35, quantity 2
set m3x12 to 2                -> {"op": "set", "items": [{"spec": {...M3x12 screw...}, "quantity": 2}]}
remove m3 nuts                -> {"op": "remove", "specs": [{"kind": "nut", "thread": "M3", "length_mm": null, "head": null}]}
clear                         -> {"op": "clear"}
undo                          -> {"op": "undo"}"""


@cache
def intent_schema() -> dict[str, Any]:
    """Self-contained Intent JSON Schema: $refs inlined, oneOf as anyOf, no constraints the API rejects.

    The CLI passes --json-schema to the API as a tool input_schema, which must be an object at the root
    and cannot be a union there (a bare anyOf root fails with "input_schema.type: Field required"). So
    the Intent union sits under one property: {"intent": Intent}.
    """
    schema = IntentAdapter.json_schema()
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            merged = {**copy.deepcopy(defs[name]), **{k: v for k, v in node.items() if k != "$ref"}}
            return walk(merged)
        out = {}
        for key, value in node.items():
            if key in _UNSUPPORTED:
                continue
            out["anyOf" if key == "oneOf" else key] = walk(value)
        if out.get("type") == "object":
            out["additionalProperties"] = False
            if "op" in out.get("properties", {}):  # the discriminator must always be present
                out["required"] = ["op", *[r for r in out.get("required", []) if r != "op"]]
        return out

    return {
        "type": "object",
        "properties": {"intent": walk(schema)},
        "required": ["intent"],
        "additionalProperties": False,
    }


def build_prompt(text: str, holes: list[HoleGroup]) -> str:
    return (
        "Convert a fastener command typed in a CAD overlay into a JSON intent matching the schema.\n"
        "Rules: thread is canonical (M3, M2.5, #4-40, 1/4-20); length_mm is in millimetres (convert inches "
        "×25.4); screws and standoffs need a length, nuts/washers/inserts have length_mm null; head is only for "
        "screws (socket, button, flat, pan, hex) or null; quantity is the per-body count, or null when the "
        "user did not say a number in an add. If unsure, choose the most likely reading. "
        'Answer as {"intent": <intent>}.\n\n'
        f"Grammar examples:\n{EXAMPLES}\n\n"
        f"Selected body's holes: {describe_holes(holes)}\n"
        f"Command: {text}\n"
    )


def claude_argv(prompt: str) -> list[str]:
    return [
        "claude", "-p", "--model", "haiku", "--output-format", "json",
        "--json-schema", json.dumps(intent_schema()), "--tools", "",
        "--strict-mcp-config", "--no-session-persistence", prompt,
    ]


def claude_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    return env


def claude_installed() -> bool:
    return shutil.which("claude") is not None


async def subprocess_runner(argv: list[str], env: dict[str, str], timeout: float) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv, env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


def _error(message: str) -> Preview:
    return Preview(ok=False, source="claude", error=message, can_ask_claude=False)


async def ask_claude(
    text: str, holes: list[HoleGroup], runner: Runner = subprocess_runner, timeout: float = TIMEOUT_S
) -> Preview:
    if not text.strip():
        return _error("type a command first")
    try:
        code, stdout, stderr = await runner(claude_argv(build_prompt(text, holes)), claude_env(), timeout)
    except FileNotFoundError:
        return _error("Claude Code isn't installed (no `claude` on PATH)")
    except TimeoutError:
        return _error("Claude took too long")

    try:
        result = json.loads(stdout)
    except ValueError:
        detail = (stderr or stdout).strip().splitlines()
        return _error(f"Claude failed: {detail[-1] if detail else f'exit {code}'}")
    if not isinstance(result, dict):
        return _error("Claude returned an unexpected result")
    if result.get("is_error") or code != 0:
        return _error(f"Claude failed: {result.get('result') or result.get('subtype') or f'exit {code}'}")
    output = result.get("structured_output")
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except ValueError:
            output = None
    if isinstance(output, dict) and "op" not in output:
        output = output.get("intent")  # unwrap {"intent": Intent}; see intent_schema()
    if output is None:
        return _error("Claude didn't return a command")
    try:
        intent = IntentAdapter.validate_python(output)
    except ValidationError as exc:
        return _error(f"Claude's answer wasn't a valid command: {exc.errors()[0]['msg']}")
    return finish_preview(intent, holes, "claude")
