"""The agent army: built-in agents plus any the user defines.

Agents come from DEFAULT_AGENTS merged with config["agents"]:

    "agents": {
      "scribe":   {"instructions": "You are the scribe. ...", "description": "Writes docs",
                   "tools": ["read_file", "write_file"]},          # new agent
      "reviewer": {"instructions_file": "prompts/reviewer.md"},     # override a built-in
      "coder":    null                                              # remove a built-in
    }

A model for an agent is set separately in config["roles"][name] (or with
`fava model set`); agents without one use the default model, so one army can
mix local and remote providers.

Every agent can hand off to every other, so work loops between them until one
answers without handing off. Specialists finish by handing back to `lead`,
which can also run independent subtasks concurrently with delegate_parallel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agents import Agent

from .agent_tools import (
    delegate_parallel,
    fetch_url,
    list_dir,
    read_file,
    run_shell,
    write_file,
)
from .config import ModelRegistry

TOOLS = {
    "fetch_url": fetch_url,
    "read_file": read_file,
    "list_dir": list_dir,
    "write_file": write_file,
    "run_shell": run_shell,
    "delegate_parallel": delegate_parallel,
}
DEFAULT_TOOLS = ("fetch_url", "read_file", "list_dir")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
ENTRY = "lead"

_HANDBACK = " When done, hand off to lead with your findings."
_LEAF = " When done, reply with your findings."


@dataclass(frozen=True)
class AgentDef:
    name: str
    instructions: str
    description: str = ""
    tools: tuple[str, ...] = DEFAULT_TOOLS


DEFAULT_AGENTS: dict[str, AgentDef] = {
    "lead": AgentDef(
        "lead",
        "You are the lead of a team of agents working in the user's current directory. Plan the work and "
        "get it done. For independent subtasks, call delegate_parallel so they run at the same time. For "
        "sequential work, hand off to a specialist from your team. Specialists hand back to you; loop "
        "until the job is really done, then give the user the final answer directly (do not hand off for "
        "it). Be concise and do not invent data.",
        "Plans the work, delegates, and gives the final answer.",
        ("delegate_parallel", "fetch_url", "read_file", "list_dir"),
    ),
    "researcher": AgentDef(
        "researcher",
        "You are the researcher. Find the facts the task needs using fetch_url and the file tools. Report "
        "what you found with sources and exact numbers.",
        "Finds information on the web and in local files.",
    ),
    "coder": AgentDef(
        "coder",
        "You are the coder. Write and run code to do the task (write_file, run_shell; prefer python3 with "
        "the standard library). Show results you actually obtained.",
        "Writes and runs code, analyses data.",
        ("read_file", "list_dir", "write_file", "run_shell"),
    ),
    "reviewer": AgentDef(
        "reviewer",
        "You are the reviewer. Check the work so far for mistakes, unsupported claims and missing steps. "
        "State clearly what is fine and what must change.",
        "Reviews results for correctness.",
        ("read_file", "list_dir"),
    ),
}


def _load_def(name: str, base: AgentDef | None, entry: dict[str, Any]) -> AgentDef:
    instructions = entry.get("instructions") or (base.instructions if base else "")
    if entry.get("instructions_file"):
        instructions = Path(entry["instructions_file"]).expanduser().read_text()
    if not instructions.strip():
        raise ValueError(f"agent {name!r} has no instructions")
    tools = tuple(entry.get("tools") or (base.tools if base else DEFAULT_TOOLS))
    bad = [t for t in tools if t not in TOOLS]
    if bad:
        raise ValueError(f"agent {name!r}: unknown tool(s) {', '.join(bad)}; available: {', '.join(TOOLS)}")
    return AgentDef(name, instructions, entry.get("description") or (base.description if base else ""), tools)


def effective_agents(raw: dict[str, Any]) -> dict[str, AgentDef]:
    """Built-ins merged with config["agents"]; raises ValueError on a bad definition."""
    army = dict(DEFAULT_AGENTS)
    for name, entry in (raw.get("agents") or {}).items():
        if not NAME_RE.match(name):
            raise ValueError(f"bad agent name {name!r}: use lowercase letters, digits, underscore (max 32)")
        if entry is None:
            if name == ENTRY:
                raise ValueError(f"the entry agent {ENTRY!r} cannot be removed (redefine it instead)")
            army.pop(name, None)
        else:
            army[name] = _load_def(name, army.get(name), entry)
    for role in raw.get("roles", {}):
        if role not in army:
            raise ValueError(f"model set for unknown agent {role!r}; agents: {', '.join(army)}")
    return army


def _build(registry: ModelRegistry, d: AgentDef, army: dict[str, AgentDef], mesh: bool) -> Agent:
    instructions = d.instructions
    if d.name == ENTRY:
        others = [f"- {a.name}: {a.description or '(no description)'}" for a in army.values() if a.name != d.name]
        if others:
            instructions += "\n\nYour team (hand off to them, or name them in delegate_parallel):\n" + "\n".join(others)
    else:
        instructions += _HANDBACK if mesh else _LEAF
    tools = [t for t in d.tools if mesh or t != "delegate_parallel"]  # leaves never fan out further
    return Agent(
        name=d.name,
        instructions=instructions,
        handoff_description=d.description or None,
        tools=[TOOLS[t] for t in tools],
        model=registry.model(d.name),
    )


def build_team(registry: ModelRegistry, army: dict[str, AgentDef]) -> Agent:
    """Return the entry agent, with a fully connected handoff mesh across the army."""
    agents = {n: _build(registry, d, army, mesh=True) for n, d in army.items()}
    for name, agent in agents.items():
        agent.handoffs = [a for n, a in agents.items() if n != name]
    return agents[ENTRY]


def leaf_factory(registry: ModelRegistry, army: dict[str, AgentDef]):
    """Specialists without handoffs, for delegate_parallel (prevents recursive fan-out)."""

    def make(name: str) -> Agent:
        if name not in army or name == ENTRY:
            specialists = ", ".join(n for n in army if n != ENTRY)
            raise ValueError(f"unknown specialist {name!r}; available: {specialists}")
        return _build(registry, army[name], army, mesh=False)

    return make
