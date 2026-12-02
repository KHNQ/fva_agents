"""Run one user turn through the team, printing agent activity to stderr."""

from __future__ import annotations

import sys
from pathlib import Path

from agents import MaxTurnsExceeded, Runner, set_tracing_disabled

from .agent_tools import Session
from . import config as cfg
from . import ui
from .config import ModelRegistry
from .team import AgentDef, build_team, effective_agents, leaf_factory

set_tracing_disabled(True)  # fully local

class Team:
    """Holds the registry and conversation history across REPL turns."""

    def __init__(
        self, registry: ModelRegistry, army: dict[str, AgentDef], *, yes: bool, max_turns: int, verbose: bool = True
    ) -> None:
        self.registry = registry
        self.army = army
        self.max_turns = max_turns
        self.history: list = []
        self.elapsed: float | None = None
        self.lead = build_team(registry, army)
        self.session = Session(
            cwd=Path.cwd(),
            auto_yes=yes,
            interactive=sys.stdin.isatty(),
            leaf_factory=leaf_factory(registry, army),
            hooks=ui.Printer(verbose),
        )
        self.session.pause = self.session.hooks.paused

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
            with self.session.hooks.working(), ui.Stopwatch() as sw:
                result = await Runner.run(
                    self.lead,
                    [*self.history, {"role": "user", "content": prompt}],
                    context=self.session,
                    hooks=self.session.hooks,
                    max_turns=self.max_turns,
                )
        except MaxTurnsExceeded:
            ui.error(f"stopped after {self.max_turns} turns without a final answer")
            ui.note("raise --max-turns, or use a stronger model for 'lead'")
            return None
        except Exception as e:
            ui.error(f"{type(e).__name__}: {e}")
            ui.note("check `fava endpoint list` / `fava endpoint models <name>`; the model must support tool calling")
            return None
        self.history = result.to_input_list()
        self.elapsed = sw.elapsed
        return str(result.final_output)

    def clear(self) -> None:
        self.history = []

    async def aclose(self) -> None:
        await self.registry.aclose()
