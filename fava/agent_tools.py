"""Tools for the general agent team, plus the Session they run against.

File tools are confined to the session's working directory. Anything that
writes or executes (write_file, run_shell) needs approval: interactive y/n,
or --yes to auto-approve. Without a TTY and without --yes it is refused.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import urllib.request
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from agents import Agent, RunContextWrapper, Runner, RunHooks, function_tool

MAX_OUT = 20_000


def clip(text: str, limit: int = MAX_OUT) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n...[truncated {len(text) - limit} chars]"


@dataclass
class Session:
    cwd: Path
    auto_yes: bool = False
    interactive: bool = False
    leaf_factory: Callable[[str], Agent] | None = None
    hooks: RunHooks | None = None
    leaf_max_turns: int = 15
    pause: Callable[[], Any] = nullcontext  # hides the spinner while the user is asked something
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def approve(self, what: str) -> bool:
        if self.auto_yes:
            return True
        if not self.interactive:
            return False
        async with self._lock:  # parallel agents must not interleave prompts
            with self.pause():
                answer = await asyncio.to_thread(input, f"\n? Allow {what}  [y/N] ")
        return answer.strip().lower() in ("y", "yes")

    def path(self, p: str) -> Path:
        full = (self.cwd / p).resolve()
        if not full.is_relative_to(self.cwd.resolve()):
            raise ValueError(f"path {p!r} is outside the working directory")
        return full


Ctx = RunContextWrapper[Session]
DENIED = "denied: the user did not approve this action (interactive approval needed, or run with --yes)"


@function_tool
async def fetch_url(url: str) -> str:
    """HTTP GET a URL and return its text (HTML tags stripped, JSON as-is).

    Args:
        url: An http(s) URL.
    """
    if not url.startswith(("http://", "https://")):
        return "error: only http(s) URLs are allowed"

    def get() -> str:
        req = urllib.request.Request(url, headers={"User-Agent": "fava-agents/0.1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read(2_000_000).decode(resp.headers.get_content_charset() or "utf-8", "replace")
            if "html" in resp.headers.get("Content-Type", ""):
                body = re.sub(r"(?is)<(script|style).*?</\1>", " ", body)
                body = re.sub(r"<[^>]+>", " ", body)
                body = re.sub(r"\s+", " ", body)
            return body

    try:
        return clip(await asyncio.to_thread(get))
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


@function_tool
async def read_file(ctx: Ctx, path: str) -> str:
    """Read a text file in the working directory.

    Args:
        path: File path relative to the working directory.
    """
    try:
        return clip(ctx.context.path(path).read_text(errors="replace"))
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


@function_tool
async def list_dir(ctx: Ctx, path: str) -> str:
    """List a directory in the working directory.

    Args:
        path: Directory relative to the working directory; use "." for the root.
    """
    try:
        d = ctx.context.path(path)
        return "\n".join(sorted(f"{p.name}/" if p.is_dir() else p.name for p in d.iterdir())) or "(empty)"
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


@function_tool
async def write_file(ctx: Ctx, path: str, content: str) -> str:
    """Create or overwrite a text file in the working directory (needs user approval).

    Args:
        path: File path relative to the working directory.
        content: Full new file content.
    """
    try:
        target = ctx.context.path(path)
        if not await ctx.context.approve(f"write {len(content)} chars to {path}"):
            return DENIED
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return f"wrote {len(content)} chars to {path}"
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"


@function_tool
async def run_shell(ctx: Ctx, command: str) -> str:
    """Run a shell command in the working directory, 60s timeout (needs user approval).

    Args:
        command: The shell command line.
    """
    if not await ctx.context.approve(f"run: {command}"):
        return DENIED

    def run() -> str:
        try:
            p = subprocess.run(
                command, shell=True, cwd=ctx.context.cwd, capture_output=True, text=True, timeout=60
            )
            return clip(f"exit={p.returncode}\n--stdout--\n{p.stdout}\n--stderr--\n{p.stderr}")
        except subprocess.TimeoutExpired:
            return "error: timed out after 60s"

    return await asyncio.to_thread(run)


class Subtask(BaseModel):
    agent: str  # name of a specialist on the team
    task: str


@function_tool
async def delegate_parallel(ctx: Ctx, tasks: list[Subtask]) -> str:
    """Run several independent subtasks at the same time, each on its own specialist agent.

    Each subtask runs in isolation (it sees only its own task text), so make each task
    self-contained. Returns every agent's result.

    Args:
        tasks: Subtasks; `agent` is the name of a specialist on your team (not yourself).
    """
    s = ctx.context
    if s.leaf_factory is None:
        return "error: delegation is not available"

    async def one(t: Subtask) -> dict[str, Any]:
        try:
            result = await Runner.run(
                s.leaf_factory(t.agent), t.task, context=s, hooks=s.hooks, max_turns=s.leaf_max_turns
            )
            return {"agent": t.agent, "result": clip(str(result.final_output), 8000)}
        except Exception as e:
            return {"agent": t.agent, "error": f"{type(e).__name__}: {e}"}

    return json.dumps(await asyncio.gather(*(one(t) for t in tasks)), indent=1)
