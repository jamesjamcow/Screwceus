import json

from screwceus_fasteners import HoleGroup
from screwceus_local.claude import ask_claude, claude_argv, claude_env, intent_schema

HOLES = [HoleGroup(diameter_mm=3.4, count=4)]
INTENT = {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12, "head": None},
                                  "quantity": None}]}


def runner_returning(payload, code=0, calls=None):
    async def run(argv, env, timeout):
        if calls is not None:
            calls.append((argv, env, timeout))
        return code, json.dumps(payload), ""

    return run


async def test_claude_success_resolves_quantities(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    calls = []
    result = {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"intent": INTENT}}
    preview = await ask_claude("chuck a few m3 bolts, 12 long, in there", HOLES, runner_returning(result, calls=calls))
    assert preview.ok and preview.source == "claude"
    assert preview.intent.items[0].quantity == 4
    assert preview.summary == "+4 M3×12 screw"
    argv, env, timeout = calls[0]
    assert "ANTHROPIC_API_KEY" not in env and timeout == 60
    assert argv[:6] == ["claude", "-p", "--model", "haiku", "--output-format", "json"]
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert "4×Ø3.4" in argv[-1] and "chuck a few m3 bolts" in argv[-1]


async def test_claude_missing_structured_output():
    preview = await ask_claude("x", HOLES, runner_returning({"type": "result", "is_error": False, "result": "hi"}))
    assert not preview.ok and preview.error == "Claude didn't return a command"


async def test_claude_invalid_intent_and_cli_error():
    bad = await ask_claude("x", HOLES, runner_returning({"is_error": False, "structured_output": {"op": "fly"}}))
    assert not bad.ok and "valid command" in bad.error
    empty = await ask_claude("x", HOLES, runner_returning({"is_error": False, "structured_output": {"other": 1}}))
    assert not empty.ok and empty.error == "Claude didn't return a command"
    failed = await ask_claude("x", HOLES, runner_returning({"is_error": True, "result": "Not logged in"}, code=1))
    assert not failed.ok and "Not logged in" in failed.error


async def test_claude_timeout_and_not_installed():
    async def slow(argv, env, timeout):
        raise TimeoutError

    async def missing(argv, env, timeout):
        raise FileNotFoundError("claude")

    assert (await ask_claude("x", HOLES, slow)).error == "Claude took too long"
    assert "isn't installed" in (await ask_claude("x", HOLES, missing)).error


def test_schema_is_self_contained():
    schema = intent_schema()
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text and "oneOf" not in text and "discriminator" not in text
    assert schema["type"] == "object" and schema["required"] == ["intent"]  # tool input_schema needs an object root
    union = schema["properties"]["intent"]["anyOf"]
    assert [branch["properties"]["op"]["const"] for branch in union] == ["add", "set", "remove", "clear", "undo"]
    assert all(branch["required"][0] == "op" and branch["additionalProperties"] is False for branch in union)
    assert json.loads(claude_argv("p")[claude_argv("p").index("--json-schema") + 1]) == schema


def test_env_strips_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk")
    assert "ANTHROPIC_API_KEY" not in claude_env()
