"""Run one user turn through the team, printing agent activity to stderr."""

from __future__ import annotations

import sys
from pathlib import Path

from agents import MaxTurnsExceeded, Runner, RunHooks, set_tracing_disabled

from .agent_tools import Session
from . import config as cfg
from .config import ModelRegistry
from .team import AgentDef, build_team, effective_agents, leaf_factory

set_tracing_disabled(True)  # fully local

_TTY = sys.stderr.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def _short(s: str, n: int = 90) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


class Printer(RunHooks):
    def __init__(self, show: bool = True) -> None:
        self.show = show

    def _p(self, line: str) -> None:
        if self.show:
            print(line, file=sys.stderr, flush=True)

    async def on_agent_start(self, context, agent) -> None:
        self._p(_c("36", f"▸ {agent.name}"))

    async def on_handoff(self, context, from_agent, to_agent) -> None:
        self._p(_c("35", f"  ⇢ {from_agent.name} hands off to {to_agent.name}"))

    async def on_tool_start(self, context, agent, tool) -> None:
        args = getattr(context, "tool_arguments", "")
        self._p(_c("2", f"  [{agent.name}] {tool.name}({_short(args)})"))

    async def on_tool_end(self, context, agent, tool, result) -> None:
        self._p(_c("2", f"  [{agent.name}] ↳ {_short(result)}"))


class Team:
    """Holds the registry and conversation history across REPL turns."""

    def __init__(
        self, registry: ModelRegistry, army: dict[str, AgentDef], *, yes: bool, max_turns: int, verbose: bool = True
    ) -> None:
        self.registry = registry
        self.army = army
        self.max_turns = max_turns
        self.history: list = []
        self.lead = build_team(registry, army)
        self.session = Session(
            cwd=Path.cwd(),
            auto_yes=yes,
            interactive=sys.stdin.isatty(),
            leaf_factory=leaf_factory(registry, army),
            hooks=Printer(verbose),
        )

    @classmethod
    def from_config(cls, *, yes: bool, max_turns: int, verbose: bool = True) -> Team:
        """Build from the saved config. Raises ValueError with a readable message if it is unusable."""
        raw = cfg.load_raw()
        army = effective_agents(raw)
        registry = ModelRegistry.from_dict(raw)
        return cls(registry, army, yes=yes, max_turns=max_turns, verbose=verbose)

    async def ask(self, prompt: str) -> str | None:
        """Returns the final answer, or None if the run failed (error already printed)."""
        try:
            result = await Runner.run(
                self.lead,
                [*self.history, {"role": "user", "content": prompt}],
                context=self.session,
                hooks=self.session.hooks,
                max_turns=self.max_turns,
            )
        except MaxTurnsExceeded:
            print(f"fava: stopped after {self.max_turns} turns without a final answer "
                  "(raise --max-turns, or use a stronger model for 'lead')", file=sys.stderr)
            return None
        except Exception as e:
            print(f"fava: {type(e).__name__}: {e}", file=sys.stderr)
            print("fava: check `fava endpoint list` / `fava endpoint models <name>`; the model must support tool calling",
                  file=sys.stderr)
            return None
        self.history = result.to_input_list()
        return str(result.final_output)

    def clear(self) -> None:
        self.history = []

    async def aclose(self) -> None:
        await self.registry.aclose()
