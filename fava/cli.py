"""fava: local multi-agent CLI for any OpenAI-compatible endpoint.

    fava "prompt"             one-shot
    fava                      interactive session (slash commands: /help)
    fava endpoint add|rm|list|models ...   (--preset anthropic|gemini|openrouter|openai|ollama|lmstudio)
    fava agent define|list|show|rm ...     the agent army; all agents collaborate on each prompt
    fava model set|unset|list ...          which endpoint/model each agent uses (mix local and remote)
    fava config show|path
    fava demo [days]          USD/BTC correlation demo workflow
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shlex
import sys
from pathlib import Path

from . import __version__
from . import config as cfg
from . import ui
from .team import DEFAULT_AGENTS, ENTRY, TOOLS, effective_agents

ADMIN = {"endpoint", "agent", "model", "config", "demo"}


def _admin_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fava", add_help=False)
    top = p.add_subparsers(dest="cmd", required=True)

    ep = top.add_parser("endpoint").add_subparsers(dest="sub", required=True)
    add = ep.add_parser("add")
    add.add_argument("name")
    add.add_argument("base_url", nargs="?", help="OpenAI-compatible base URL (optional with --preset)")
    add.add_argument("--preset", choices=sorted(cfg.PRESETS), help="fill in URL and API-key env var for a provider")
    add.add_argument("--key", help='API key, or "$ENV_VAR" to read it from the environment')
    add.add_argument("--api", choices=["chat", "responses"], default="chat")

    ag = top.add_parser("agent").add_subparsers(dest="sub", required=True)
    df = ag.add_parser("define", help="add an agent to the army, or update one")
    df.add_argument("name")
    df.add_argument("--instructions", "-i")
    df.add_argument("--instructions-file")
    df.add_argument("--description", "-d", help="one line other agents see when deciding whom to hand off to")
    df.add_argument("--tools", help="comma-separated: " + ",".join(TOOLS))
    df.add_argument("--endpoint", help="endpoint this agent's model lives on (use with --model)")
    df.add_argument("--model", help="model name on that endpoint")
    ag.add_parser("list")
    ag.add_parser("show").add_argument("name")
    ag.add_parser("rm").add_argument("name")
    ep.add_parser("rm").add_argument("name")
    ep.add_parser("list")
    ep.add_parser("models").add_argument("name")

    m = top.add_parser("model").add_subparsers(dest="sub", required=True)
    st = m.add_parser("set")
    st.add_argument("role", help="default, or the name of any agent in the army")
    st.add_argument("endpoint")
    st.add_argument("model")
    m.add_parser("unset").add_argument("role")
    m.add_parser("list")

    c = top.add_parser("config").add_subparsers(dest="sub", required=True)
    c.add_parser("show")
    c.add_parser("path")

    top.add_parser("demo").add_argument("days", nargs="?", type=int, default=30)
    return p


def _show(raw: dict) -> None:
    ui.show_config(raw, effective_agents(raw), str(cfg.config_path()), cfg.config_path().exists())


async def _list_models(raw: dict, name: str) -> None:
    reg = cfg.ModelRegistry.from_dict(raw)
    try:
        page = await reg._client(name).models.list()
        for m in page.data:
            print(m.id)
    except Exception as e:
        ui.error(f"could not list models on {name!r}: {type(e).__name__}: {e}")
    finally:
        await reg.aclose()


def admin(argv: list[str]) -> int:
    """Handle config subcommands. Returns an exit code; never calls sys.exit."""
    try:
        a = _admin_parser().parse_args(argv)
    except SystemExit:
        return 2
    raw = cfg.load_raw()
    raw.setdefault("roles", {})
    try:
        if a.cmd == "demo":
            from .workflow import run_correlation

            async def go():
                reg = cfg.ModelRegistry.from_dict(raw)
                try:
                    print(await run_correlation(reg, a.days))
                finally:
                    await reg.aclose()

            asyncio.run(go())
            return 0
        if a.cmd == "config":
            print(cfg.config_path()) if a.sub == "path" else _show(raw)
            return 0
        if a.cmd == "endpoint":
            if a.sub == "list":
                _show(raw)
                return 0
            if a.sub == "models":
                if a.name not in raw["endpoints"]:
                    raise ValueError(f"unknown endpoint {a.name!r}; defined: {sorted(raw['endpoints'])}")
                asyncio.run(_list_models(raw, a.name))
                return 0
            if a.sub == "add":
                url, key = (cfg.PRESETS[a.preset] if a.preset else (None, "none"))
                url, key = a.base_url or url, a.key or key
                if not url:
                    raise ValueError("give a base URL or --preset")
                raw["endpoints"][a.name] = {"base_url": url, "api_key": key, "api": a.api}
                if key.startswith("$") and key[1:] not in os.environ:
                    ui.note(f"note: ${key[1:]} is not set in this shell; export it before running agents on {a.name!r}")
                if a.preset in cfg.PRESET_NOTES:
                    ui.note(f"note: {cfg.PRESET_NOTES[a.preset]}")
            else:  # rm
                if a.name not in raw["endpoints"]:
                    raise ValueError(f"unknown endpoint {a.name!r}")
                used = [r for r, s in [("default", raw["default"]), *raw["roles"].items()] if s["endpoint"] == a.name]
                if used:
                    raise ValueError(f"endpoint {a.name!r} is still used by: {', '.join(used)}")
                del raw["endpoints"][a.name]
        elif a.cmd == "agent":
            army = effective_agents(raw)
            if a.sub == "list":
                _show(raw)
                return 0
            if a.sub == "show":
                if a.name not in army:
                    raise ValueError(f"unknown agent {a.name!r}; agents: {', '.join(army)}")
                d = army[a.name]
                ui.out.print(f"[bold {ui.agent_color(d.name)}]{d.name}[/]  [dim]{d.description}[/]")
                ui.out.print(f"[dim]tools:[/] {', '.join(d.tools)}\n")
                ui.out.print(d.instructions, markup=False)
                return 0
            agents_cfg = raw.setdefault("agents", {})
            if a.sub == "rm":
                if a.name not in army:
                    raise ValueError(f"unknown agent {a.name!r}")
                if a.name == ENTRY:
                    raise ValueError(f"{ENTRY!r} is the entry agent; redefine it instead of removing it")
                if a.name in DEFAULT_AGENTS:
                    agents_cfg[a.name] = None
                else:
                    agents_cfg.pop(a.name, None)
                raw["roles"].pop(a.name, None)
            else:  # define
                entry = dict(agents_cfg.get(a.name) or {})
                if a.instructions_file:
                    entry["instructions"] = Path(a.instructions_file).expanduser().read_text()
                    entry.pop("instructions_file", None)
                elif a.instructions:
                    entry["instructions"] = a.instructions
                if a.description:
                    entry["description"] = a.description
                if a.tools:
                    entry["tools"] = [t.strip() for t in a.tools.split(",") if t.strip()]
                if bool(a.endpoint) != bool(a.model):
                    raise ValueError("--endpoint and --model go together")
                if a.endpoint:
                    if a.endpoint not in raw["endpoints"]:
                        raise ValueError(f"unknown endpoint {a.endpoint!r}; add it with `fava endpoint add`")
                    raw["roles"][a.name] = {"endpoint": a.endpoint, "model": a.model}
                if a.name not in army and "instructions" not in entry:
                    if not sys.stdin.isatty():
                        raise ValueError("a new agent needs --instructions (or --instructions-file)")
                    entry["instructions"] = input(f"instructions for {a.name}: ").strip()
                if entry:
                    agents_cfg[a.name] = entry
                effective_agents({**raw, "agents": agents_cfg})  # validate (names, tools, instructions)
                ui.note(f"agent {a.name!r} defined" if a.name not in army else f"agent {a.name!r} updated")
        elif a.cmd == "model":
            if a.sub == "list":
                _show(raw)
                return 0
            if a.sub == "set":
                if a.endpoint not in raw["endpoints"]:
                    raise ValueError(f"unknown endpoint {a.endpoint!r}; add it with `fava endpoint add`")
                spec = {"endpoint": a.endpoint, "model": a.model}
                if a.role == "default":
                    raw["default"] = spec
                else:
                    army = effective_agents(raw)
                    if a.role not in army:
                        raise ValueError(f"unknown agent {a.role!r}; use default or one of {', '.join(army)}")
                    raw["roles"][a.role] = spec
            else:  # unset
                if a.role == "default":
                    raise ValueError("the default model cannot be unset; set it to something else")
                raw["roles"].pop(a.role, None)
        cfg.ModelRegistry.from_dict(raw)  # validate before saving
        effective_agents(raw)
        cfg.save_raw(raw)
        _show(raw)
        return 0
    except (ValueError, KeyError) as e:
        ui.error(str(e))
        return 1


def _completions(raw: dict) -> list[str]:
    names = list(effective_agents(raw))
    words = ["/help", "/clear", "/yes", "/exit", "/agent list", "/agent define ", "/endpoint list", "/endpoint add ",
             "/endpoint models ", "/endpoint rm ", "/model list", "/model set default ", "/model unset ", "/config show", "/config path"]
    for n in names:
        words += [f"/agent show {n}", f"/agent rm {n}", f"/model set {n} "]
    for p in sorted(cfg.PRESETS):
        words.append(f"/endpoint add {p} --preset {p}")
    return words


def _make_prompt(raw: dict, team):
    """prompt_toolkit session (history, slash-command completion, status toolbar), or None when not a terminal."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import WordCompleter
    from prompt_toolkit.history import FileHistory

    hist = cfg.config_path().parent / "history"
    try:
        hist.parent.mkdir(parents=True, exist_ok=True)
        history = FileHistory(str(hist))
    except OSError:
        history = None

    def toolbar():
        d = raw["default"]
        approve = "auto-approve" if team.session.auto_yes else "asks first"
        return f" {team.session.cwd.name}  ·  {len(team.army)} agents  ·  default {d['endpoint']}/{d['model']}  ·  {approve}  ·  /help"

    return PromptSession(
        history=history,
        completer=WordCompleter(_completions(raw), sentence=True, ignore_case=True),
        complete_while_typing=True,
        bottom_toolbar=toolbar,
        message=[("ansicyan bold", "❯ ")],
    )


async def repl(yes: bool, max_turns: int, quiet: bool) -> int:
    from .run import Team

    def make() -> Team:
        return Team.from_config(yes=yes, max_turns=max_turns, verbose=not quiet)

    try:
        team = make()
    except (ValueError, KeyError) as e:
        ui.error(str(e))
        return 1
    raw = cfg.load_raw()
    ui.banner(str(team.session.cwd), f"{raw['default']['endpoint']} / {raw['default']['model']}", list(team.army), yes)
    prompt = _make_prompt(raw, team)
    try:
        while True:
            try:
                if prompt:
                    line = (await prompt.prompt_async()).strip()
                else:
                    line = (await asyncio.to_thread(input, "❯ ")).strip()
            except EOFError:
                ui.err.print()
                return 0
            except KeyboardInterrupt:
                continue
            if not line:
                continue
            if line.startswith("/"):
                cmd, *rest = line[1:].split(None, 1)
                if cmd in ("exit", "quit"):
                    return 0
                if cmd == "help":
                    ui.help_text()
                elif cmd == "clear":
                    team.clear()
                    ui.note("conversation cleared")
                elif cmd == "yes":
                    team.session.auto_yes = not team.session.auto_yes
                    ui.note(f"auto-approve {'on' if team.session.auto_yes else 'off'}")
                elif cmd in ADMIN - {"demo"}:
                    try:
                        argv = [cmd, *shlex.split(rest[0] if rest else "")]
                    except ValueError as e:
                        ui.error(str(e))
                        continue
                    if admin(argv) == 0 and cmd != "config":
                        try:
                            new = make()
                        except (ValueError, KeyError) as e:
                            ui.error(f"{e} (keeping the previous setup)")
                            continue
                        new.history, new.session.auto_yes = team.history, team.session.auto_yes
                        await team.aclose()
                        team = new
                        raw = cfg.load_raw()
                        prompt = _make_prompt(raw, team)
                else:
                    ui.error(f"unknown command /{cmd}; try /help")
                continue
            try:
                answer = await team.ask(line)
            except KeyboardInterrupt:
                ui.note("(interrupted)")
                continue
            if answer is not None:
                ui.answer(answer, team.elapsed)
    finally:
        await team.aclose()


async def one_shot(prompt: str, yes: bool, max_turns: int, quiet: bool) -> int:
    from .run import Team

    try:
        team = Team.from_config(yes=yes, max_turns=max_turns, verbose=not quiet)
    except (ValueError, KeyError) as e:
        ui.error(str(e))
        return 1
    try:
        answer = await team.ask(prompt)
    finally:
        await team.aclose()
    if answer is None:
        return 1
    ui.answer(answer, None if quiet else team.elapsed)
    return 0


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ADMIN:
        sys.exit(admin(argv))
    p = argparse.ArgumentParser(prog="fava", description="Local multi-agent CLI for any OpenAI-compatible endpoint.")
    p.add_argument("prompt", nargs="*", help="task to run; omit for an interactive session")
    p.add_argument("-y", "--yes", action="store_true", help="auto-approve file writes and shell commands")
    p.add_argument("--max-turns", type=int, default=30, help="max model turns per task (default 30)")
    p.add_argument("--version", action="version", version=f"fava {__version__}")
    p.add_argument("-q", "--quiet", action="store_true", help="hide agent activity; print only the answer")
    a = p.parse_args(argv)
    prompt = " ".join(a.prompt)
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    try:
        if prompt:
            sys.exit(asyncio.run(one_shot(prompt, a.yes, a.max_turns, a.quiet)))
        sys.exit(asyncio.run(repl(a.yes, a.max_turns, a.quiet)))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
