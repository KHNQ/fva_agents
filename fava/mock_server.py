"""Scripted OpenAI-compatible /v1/chat/completions server for testing.

Not an LLM: it deterministically calls the first real tool, then a
transfer_to_* handoff tool if offered, then answers with text. It exists to
prove the client/agents wiring (tool calls, handoffs, per-agent model names,
multiple endpoints) works over the OpenAI wire protocol.
"""

from __future__ import annotations

import json
import re
import time
import uuid

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

_INT_DEFAULT = 30


def _fake_args(schema: dict) -> dict:
    out = {}
    for key, prop in (schema.get("properties") or {}).items():
        t = prop.get("type")
        out[key] = _INT_DEFAULT if t in ("integer", "number") else "x"
    return out


def _completion(model: str, message: dict, finish: str) -> dict:
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _tool_call(name: str, args: dict) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


def make_app(label: str) -> Starlette:
    log: list[dict] = []

    async def chat(request: Request) -> JSONResponse:
        body = await request.json()
        model, messages = body["model"], body["messages"]
        tools = [t["function"] for t in body.get("tools") or []]
        real = [t for t in tools if not t["name"].startswith("transfer_to_")]
        handoffs = [t for t in tools if t["name"].startswith("transfer_to_")]

        last = messages[-1]
        last_tool_name = None
        if last["role"] == "tool":
            for m in reversed(messages):
                for tc in m.get("tool_calls") or []:
                    if tc["id"] == last["tool_call_id"]:
                        last_tool_name = tc["function"]["name"]
                        break
                if last_tool_name:
                    break

        action, args = "text", None
        sysmsg = next((m["content"] for m in messages if m["role"] in ("system", "developer")), "") or ""
        role = re.search(r"You are (?:the )?([a-z_]+)", str(sysmsg))
        if role:
            # Team script: lead fans out in parallel, hands to a specialist, who hands back, lead answers.
            who = role.group(1)
            if who == "lead" and last_tool_name is None and last["role"] != "tool":
                action = "delegate_parallel"
                args = {"tasks": [{"agent": "researcher", "task": "t1"}, {"agent": "coder", "task": "t2"}]}
            elif who == "lead" and last_tool_name == "delegate_parallel":
                action = "transfer_to_scribe" if any(t["name"] == "transfer_to_scribe" for t in handoffs) else "transfer_to_coder"
            elif who != "lead" and last_tool_name == f"transfer_to_{who}":
                action = "transfer_to_lead"
        elif last["role"] != "tool":
            if real:
                action = real[0]["name"]
            elif handoffs:
                action = handoffs[0]["name"]
        elif last_tool_name and not last_tool_name.startswith("transfer_to_") and handoffs:
            action = handoffs[0]["name"]

        log.append({"endpoint": label, "model": model, "action": action, "role": role.group(1) if role else None,
                    "tools": [t["name"] for t in tools]})

        if action == "text":
            prior = [m["content"] for m in messages if m["role"] == "tool" and "pearson" in str(m["content"])]
            note = prior[-1] if prior else str(last.get("content"))[:200]
            msg = {"role": "assistant", "content": f"[{label}/{model}] {note}"}
            return JSONResponse(_completion(model, msg, "stop"))
        if args is None:
            schema = next(t for t in tools if t["name"] == action).get("parameters") or {}
            args = _fake_args(schema)
        return JSONResponse(_completion(model, _tool_call(action, args), "tool_calls"))

    async def get_log(request: Request) -> JSONResponse:
        if request.method == "DELETE":
            log.clear()
        return JSONResponse(log)

    return Starlette(
        routes=[
            Route("/v1/chat/completions", chat, methods=["POST"]),
            Route("/__log", get_log, methods=["GET", "DELETE"]),
        ]
    )
