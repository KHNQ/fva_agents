"""Terminal presentation: ghost mascot, banner, live agent activity, tables.

Answers and tables go to stdout; banner, activity and errors go to stderr, so
`fava "task" > out.md` captures only the answer. Colors follow NO_COLOR and
turn off automatically when output is not a terminal (rich handles both).
"""

from __future__ import annotations

import os
import time
import zlib
from contextlib import contextmanager
from typing import Any, Iterator

from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from agents import RunHooks

from . import __version__

out = Console()
err = Console(stderr=True)

ACCENT = "cyan"
PALETTE = ["cyan", "magenta", "green", "yellow", "blue", "bright_red", "bright_cyan", "bright_magenta"]

# Row 3 holds the eyes; the bottom row is the wavy hem.
_GHOST = [
    "  ▄████▄  ",
    " ████████ ",
    " ██●██●██ ",
    " ████████ ",
    " ██▀██▀██ ",
]


def ghost() -> Text:
    t = Text()
    for i, row in enumerate(_GHOST):
        for ch in row:
            if ch == "●":
                t.append("●", style="bold black on bright_white")
            else:
                t.append(ch, style="bright_white")
        if i < len(_GHOST) - 1:
            t.append("\n")
    return t


def agent_color(name: str) -> str:
    return PALETTE[zlib.crc32(name.encode()) % len(PALETTE)]


def _short(s: Any, n: int = 100) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _short_path(path: str, n: int = 44) -> str:
    home = os.path.expanduser("~")
    if path.startswith(home):
        path = "~" + path[len(home):]
    return path if len(path) <= n else "…" + path[-(n - 1):]


def banner(cwd: str, default_model: str, agents: list[str], auto_approve: bool) -> None:
    info = Text()
    info.append("fava", style=f"bold {ACCENT}")
    info.append(f"  v{__version__}\n", style="dim")
    info.append("local multi-agent CLI\n\n", style="dim")
    info.append("cwd     ", style="dim")
    info.append(f"{_short_path(cwd)}\n")
    info.append("model   ", style="dim")
    info.append(f"{default_model}\n")
    info.append("agents  ", style="dim")
    for i, a in enumerate(agents):
        info.append(a, style=agent_color(a))
        if i < len(agents) - 1:
            info.append(" · ", style="dim")
    info.append("\n")
    info.append("approve ", style="dim")
    info.append("auto" if auto_approve else "ask before writes and shell", style="yellow" if auto_approve else "")
    body = Table.grid(padding=(0, 3))
    body.add_column(no_wrap=True)
    body.add_column()
    body.add_row(ghost(), info)
    err.print(Panel(body, border_style=ACCENT, padding=(1, 2), expand=False))
    err.print("[dim]Type a task, or [/][bold]/help[/][dim] for commands · ctrl-d to exit[/]\n")


def error(msg: str) -> None:
    err.print(f"[bold red]✗[/] {msg}")


def note(msg: str) -> None:
    err.print(f"[dim]{msg}[/]")


def answer(text: str, elapsed: float | None = None) -> None:
    if not out.is_terminal:
        print(text)  # plain, pipe-friendly
        return
    grid = Table.grid(padding=(0, 1))
    grid.add_column(width=1)
    grid.add_column()
    grid.add_row(Text("⏺", style=f"bold {ACCENT}"), Markdown(text))
    out.print()
    out.print(grid)
    if elapsed is not None:
        out.print(Text(f"  ✓ {elapsed:.1f}s", style="dim"))
    out.print()


def help_text() -> None:
    t = Table.grid(padding=(0, 2))
    t.add_column(style=f"bold {ACCENT}", max_width=46)
    t.add_column(ratio=1)
    rows = [
        ("<task>", "type anything; the agent army works on it together"),
        ("/agent list", "show the army and each agent's model and tools"),
        ("/agent define NAME -i TEXT [-d TEXT] [--tools a,b] [--endpoint E --model M]", "add or update an agent"),
        ("/agent show NAME · rm NAME", "inspect or remove an agent"),
        ("/endpoint add NAME --preset anthropic|gemini|openrouter|openai|ollama|lmstudio", "connect a provider (key from $ENV)"),
        ("/endpoint add NAME URL [--key K] [--api chat|responses]", "connect any OpenAI-compatible URL"),
        ("/endpoint list · models NAME · rm NAME", "manage endpoints / list a server's models"),
        ("/model set AGENT ENDPOINT MODEL", "pick a model per agent (AGENT may be 'default')"),
        ("/config show · path", "show or locate the config file"),
        ("/yes", "toggle auto-approve for file writes and shell commands"),
        ("/clear", "forget the conversation"),
        ("/exit", "quit (or ctrl-d)"),
    ]
    for k, v in rows:
        t.add_row(k, Text(v, style="dim"))
    err.print(t)
    err.print("[dim]Changes are saved and apply immediately.[/]")


def _mask(key: str) -> str:
    return key if key.startswith("$") or len(key) < 8 else key[:3] + "…" + key[-2:]


def show_config(raw: dict, army: dict, path: str, exists: bool) -> None:
    out.print(Text(f"config: {path}" + ("" if exists else "  (not created yet; showing defaults)"), style="dim"), soft_wrap=True)
    eps = Table(title="Endpoints", title_justify="left", title_style=f"bold {ACCENT}", header_style="dim", box=None, padding=(0, 2))
    for col in ("name", "base url", "api", "key"):
        eps.add_column(col)
    for n, e in raw["endpoints"].items():
        eps.add_row(n, e["base_url"], e.get("api", "chat"), _mask(e.get("api_key", "none")))
    out.print(eps)

    d = raw["default"]
    ag = Table(title="Agents", title_justify="left", title_style=f"bold {ACCENT}", header_style="dim", box=None, padding=(0, 2))
    for col in ("agent", "model", "tools"):
        ag.add_column(col)
    ag.add_row(Text("default", style="dim"), f"{d['endpoint']} / {d['model']}", "")
    for name, a in army.items():
        s = raw.get("roles", {}).get(name)
        model = f"{s['endpoint']} / {s['model']}" if s else Text("(default)", style="dim")
        ag.add_row(Text(name, style=agent_color(name)), model, ", ".join(a.tools))
    out.print(ag)


class Printer(RunHooks):
    """Live view of what the agents are doing, plus a spinner while the model works."""

    def __init__(self, show: bool = True) -> None:
        self.show = show
        self._status = None

    # --- spinner -------------------------------------------------------
    def _start(self, text: str = "thinking…") -> None:
        if self.show and err.is_terminal and self._status is None:
            self._status = err.status(f"[dim]{text}[/]", spinner="dots", spinner_style=ACCENT)
            self._status.start()

    def _stop(self) -> None:
        if self._status is not None:
            self._status.stop()
            self._status = None

    @contextmanager
    def working(self) -> Iterator[None]:
        self._start()
        try:
            yield
        finally:
            self._stop()

    @contextmanager
    def paused(self) -> Iterator[None]:
        """Hide the spinner while the user is asked something."""
        was_running = self._status is not None
        self._stop()
        try:
            yield
        finally:
            if was_running:
                self._start()

    # --- events --------------------------------------------------------
    def _p(self, renderable: Any) -> None:
        if self.show:
            err.print(renderable, no_wrap=True, overflow="ellipsis")

    async def on_agent_start(self, context, agent) -> None:
        if self._status is not None:
            self._status.update(f"[dim]{agent.name} is working…[/]")

    async def on_handoff(self, context, from_agent, to_agent) -> None:
        a, b = agent_color(from_agent.name), agent_color(to_agent.name)
        self._p(f"[bold magenta]↪[/] [{a}]{from_agent.name}[/] [dim]hands off to[/] [{b}]{to_agent.name}[/]")

    async def on_tool_start(self, context, agent, tool) -> None:
        args = _short(getattr(context, "tool_arguments", ""), 80)
        self._p(f"[{agent_color(agent.name)}]⏺ {agent.name}[/] [bold]{tool.name}[/][dim]({args})[/]")

    async def on_tool_end(self, context, agent, tool, result) -> None:
        self._p(f"  [dim]⎿ {_short(result, 110)}[/]")


class Stopwatch:
    def __enter__(self) -> "Stopwatch":
        self.t0 = time.monotonic()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.elapsed = time.monotonic() - self.t0
