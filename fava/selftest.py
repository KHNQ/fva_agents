"""Offline end-to-end check against two scripted OpenAI-compatible endpoints.

    FAVA_OFFLINE=1 python -m fava.selftest
"""

import asyncio
import json
import os
import tempfile
import threading
import time
import urllib.request

import uvicorn

os.environ["FAVA_OFFLINE"] = "1"

from .config import ModelRegistry  # noqa: E402
from .mock_server import make_app  # noqa: E402
from .workflow import run_correlation  # noqa: E402
from .run import Team  # noqa: E402
from . import cli  # noqa: E402

PORTS = {"alpha": 18081, "beta": 18082}


def start(label: str, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(make_app(label), port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return server


def clear_log(port: int) -> None:
    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/__log", method="DELETE")).read()


def log_of(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/__log") as r:
        return json.load(r)


servers = [start(label, port) for label, port in PORTS.items()]


async def main() -> None:
    registry = ModelRegistry.from_dict(
        {
            "endpoints": {l: {"base_url": f"http://127.0.0.1:{p}/v1", "api_key": "k"} for l, p in PORTS.items()},
            "default": {"endpoint": "alpha", "model": "model-a"},
            "roles": {
                "btc": {"endpoint": "beta", "model": "model-b"},
                "reporter": {"endpoint": "beta", "model": "model-c"},
            },
        }
    )
    try:
        out = await run_correlation(registry, days=30)
    finally:
        await registry.aclose()

    print("final output:", out)
    seen = {(e["endpoint"], e["model"], e["action"]) for p in PORTS.values() for e in log_of(p)}
    for row in sorted(seen):
        print("  ", row)

    assert "pearson_levels" in out and out.startswith("[beta/model-c]"), "reporter on beta/model-c via handoff"
    assert ("alpha", "model-a", "get_usd_series") in seen
    assert ("beta", "model-b", "get_btc_series") in seen
    assert ("alpha", "model-a", "correlate") in seen
    assert ("alpha", "model-a", "transfer_to_reporter") in seen
    print("OK: demo workflow (parallel agents, tool calls, handoff, per-agent models/endpoints)")


async def team() -> None:
    """Generic team via the same code path the CLI uses, with config built by the CLI admin commands."""
    with tempfile.TemporaryDirectory() as d:
        os.environ["FAVA_CONFIG"] = f"{d}/config.json"
        for argv in (
            ["endpoint", "add", "alpha", f"http://127.0.0.1:{PORTS['alpha']}/v1", "--key", "k"],
            ["endpoint", "add", "beta", f"http://127.0.0.1:{PORTS['beta']}/v1", "--key", "$FAVA_TEST_KEY"],
            ["model", "set", "default", "alpha", "model-a"],
            ["model", "set", "coder", "beta", "model-b"],
            ["agent", "define", "scribe", "-i", "You are the scribe. Summarise results.", "-d", "Writes summaries",
             "--tools", "read_file", "--endpoint", "beta", "--model", "model-s"],
            ["agent", "rm", "reviewer"],
        ):
            os.environ["FAVA_TEST_KEY"] = "secret"
            assert cli.admin(argv) == 0, argv
        assert cli.admin(["model", "set", "coder", "nope", "m"]) == 1  # unknown endpoint rejected
        assert cli.admin(["endpoint", "rm", "beta"]) == 1  # still used by coder
        assert oct(os.stat(os.environ["FAVA_CONFIG"]).st_mode & 0o777) == "0o600"

        for port in PORTS.values():
            clear_log(port)
        assert cli.admin(["agent", "define", "bad name", "-i", "x"]) == 1  # invalid name
        assert cli.admin(["agent", "define", "z", "-i", "x", "--tools", "nope"]) == 1  # unknown tool
        assert cli.admin(["agent", "rm", "lead"]) == 1  # entry agent is protected
        assert cli.admin(["agent", "define", "z", "-i", "x", "--endpoint", "alpha"]) == 1  # needs --model too
        assert "z" not in json.load(open(os.environ["FAVA_CONFIG"])).get("agents", {}), "failed define not saved"
        t = Team.from_config(yes=False, max_turns=20, verbose=False)
        assert set(t.army) == {"lead", "researcher", "coder", "scribe"}, set(t.army)
        try:
            answer = await t.ask("do the thing")
        finally:
            await t.aclose()
        print("team answer:", answer)
        seen = {(e["endpoint"], e["model"], e["role"], e["action"]) for p in PORTS.values() for e in log_of(p)}
        for row in sorted(seen, key=str):
            print("  ", row)
        assert answer and answer.startswith("[alpha/model-a]"), "lead (default model) gives the final answer"
        assert ("alpha", "model-a", "lead", "delegate_parallel") in seen
        assert ("alpha", "model-a", "researcher", "text") in seen  # parallel leaf on default model
        assert ("beta", "model-b", "coder", "text") in seen  # parallel leaf on its own model/endpoint
        assert ("alpha", "model-a", "lead", "transfer_to_scribe") in seen  # custom agent is in the mesh
        assert ("beta", "model-s", "scribe", "transfer_to_lead") in seen  # ...runs on its own model, hands back
        assert not any("reviewer" in a for _, _, _, a in seen), "removed built-in is gone"
        lead_tools = next(e["tools"] for p in PORTS.values() for e in log_of(p) if e["role"] == "lead")
        assert "transfer_to_scribe" in lead_tools and "transfer_to_reviewer" not in lead_tools
        assert t.history, "history kept for the next REPL turn"

        # hybrid: an endpoint whose $ENV key is unset only fails when an agent actually uses it
        os.environ.pop("FAVA_NOKEY", None)
        assert cli.admin(["endpoint", "add", "remote", "--preset", "openrouter", "--key", "$FAVA_NOKEY"]) == 0
        Team.from_config(yes=False, max_turns=5, verbose=False)  # unused -> fine
        assert cli.admin(["model", "set", "scribe", "remote", "x/y"]) == 0
        try:
            Team.from_config(yes=False, max_turns=5, verbose=False)
            raise AssertionError("expected a missing-key error")
        except ValueError as e:
            assert "FAVA_NOKEY" in str(e), e
        print("OK: army (custom + removed agents, per-agent models, hybrid endpoints) + CLI config")


async def both() -> None:
    await main()
    await team()


asyncio.run(both())
