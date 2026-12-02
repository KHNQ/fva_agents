<p align="center">
<pre align="center">
   ▄████▄
  ████████
  ██●██●██
  ████████
  ██▀██▀██
</pre>
</p>

# fava

A local multi-agent CLI, in the spirit of Claude Code. You give it a task; a small army of agents (a lead, researchers, coders, reviewers, plus any you define) works on it together, handing work to each other in a loop and running independent subtasks in parallel.

It talks to **any OpenAI-compatible endpoint**: LM Studio, Ollama, vLLM, llama.cpp, OpenRouter, Anthropic, Gemini, OpenAI. Every agent can use a different model on a different provider, so you can mix local and remote models freely.

Built on the [`openai-agents`](https://github.com/openai/openai-agents-python) SDK. Tracing is off, so nothing is sent anywhere except to the endpoints you configure.

---

## 1. Requirements

- Python **3.10+**
- At least one OpenAI-compatible endpoint:
  - **local**: [LM Studio](https://lmstudio.ai) or [Ollama](https://ollama.com), or
  - **remote**: an API key for OpenRouter, Anthropic, Gemini or OpenAI.
- The model you pick must support **tool calling**. Agents hand off and use tools through it. Small or old models often don't.

## 2. Install

```bash
git clone https://github.com/KHNQ/fva_agents.git
cd fva_agents
./install.sh                    # creates .venv, installs with prebuilt wheels, checks that fava runs
source .venv/bin/activate
fava --version
```

`install.sh` finds a Python 3.10+, creates the venv, upgrades pip, prefers prebuilt wheels and retries with a wheel-only fallback if a build fails. Pass a path to put the venv elsewhere: `./install.sh ~/venvs/fava`.

Prefer to do it by hand? `python3 -m venv .venv && source .venv/bin/activate && pip install -e .` works too.

> **Intel Mac, and the install failed building `cryptography` (a Rust / `Cargo.lock` error)?** `cryptography` 49+ has no prebuilt wheel for Intel Macs, so pip tries to compile it. `pyproject.toml` already caps it at `<49` on that platform; if you still hit it (for example from an old checkout), run `pip install 'cryptography<49' --only-binary=:all:` and then `pip install -e .`, or update Rust with `rustup update`.

## 3. Connect a model

Pick one. You only need one to start.

**LM Studio** (local): load a model, open the *Developer* tab and start the server (port 1234).
```bash
fava endpoint add lmstudio --preset lmstudio
fava endpoint models lmstudio                    # lists the model ids the server offers
fava model set default lmstudio <model-id>
```

**Ollama** (local):
```bash
ollama pull qwen3:8b                             # any tool-capable model
fava endpoint add ollama --preset ollama
fava model set default ollama qwen3:8b
```

**OpenRouter / Anthropic / Gemini / OpenAI** (remote). The key is read from an environment variable, so it never lands in the config file:
```bash
export OPENROUTER_API_KEY=sk-...                 # ANTHROPIC_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY
fava endpoint add or --preset openrouter
fava model set default or openai/gpt-4o
```

**Any other server** that speaks the OpenAI API:
```bash
fava endpoint add mine http://host:8000/v1 --key sk-whatever
```

Check what you have with `fava config show`.

## 4. Use it

**One-shot**: runs the task, prints the answer, exits:
```bash
fava "list the python files here and summarise what each one does"
fava -y "write a script that prints the first 20 primes, then run it"    # -y auto-approves writes and shell
echo "explain this error" | fava -q                                       # -q hides agent activity
```

**Interactive**: just run `fava`. You get a prompt with history (↑/↓), tab-completion for `/` commands and a status bar. The conversation carries over between prompts.
```
❯ compare the last 30 days of USD/EUR and bitcoin and tell me if they correlate
⏺ lead delegate_parallel(...)          ← agents working, live
↪ lead hands off to coder
⏺ coder run_shell(python3 corr.py)
⏺ Over the last 30 days the correlation of daily returns is ...
  ✓ 41.2s
```

Handy commands inside the session (`/help` lists them all): `/agent list`, `/model set`, `/yes` (toggle auto-approve), `/clear` (forget the conversation), `/exit` or ctrl-d.
Everything you can do with `fava <cmd>` also works as `/<cmd>` inside the session, and takes effect immediately.

## 5. Your agent army

Four agents come built in: `lead` (plans, delegates, gives the final answer), `researcher`, `coder`, `reviewer`. On every prompt, **all agents in the army can collaborate**: they hand off to each other until the job is done, and `lead` can run independent subtasks in parallel.

Add your own:
```bash
fava agent define scribe \
  -i "You are the scribe. Turn findings into a clear, short report." \
  -d "Writes the final report" \
  --tools read_file,write_file \
  --endpoint or --model <model-id>      # e.g. an id from `fava endpoint models or`
```
- `-d` is the one-liner other agents see when deciding whom to hand off to. Write it well.
- Leave out `--endpoint/--model` to use the default model.
- Redefining an agent updates only the fields you pass. `fava agent show NAME` prints the full definition, `fava agent rm NAME` removes it (built-ins too, except `lead`).

**Mix providers**: give each agent the model that suits it:
```bash
fava model set lead       or openai/gpt-4o        # strong planner, remote
fava model set coder      lmstudio qwen3-coder    # code stays local
fava model set researcher ollama   qwen3:8b
```

## 6. Tools and approvals

Agents get tools by name (`--tools`, or the `tools` list in the config):

| Tool | Does | Asks first |
|---|---|---|
| `fetch_url` | HTTP GET, HTML stripped (also fine for JSON APIs) | no |
| `read_file`, `list_dir` | read inside the directory you launched `fava` from | no |
| `write_file` | create/overwrite a file in that directory | **yes** |
| `run_shell` | run a shell command there (60 s timeout) | **yes** |
| `delegate_parallel` | run several independent subtasks at once on specialists | no |

Writes and shell commands ask `[y/N]` in the terminal; with no terminal they are refused. `-y` (or `/yes`) approves everything automatically.

> ⚠️ **`run_shell` is not sandboxed.** It runs with your user's permissions. Keep approvals on unless you trust the model and the task. File tools are confined to the working directory; the shell is not.

## 7. Config file

Everything above is saved to `~/.fava/config.json` (mode 600). Override the location with `FAVA_CONFIG=/path/to/config.json`. You can edit it by hand:

```json
{
  "endpoints": {
    "lmstudio": {"base_url": "http://localhost:1234/v1", "api_key": "lm-studio"},
    "or":       {"base_url": "https://openrouter.ai/api/v1", "api_key": "$OPENROUTER_API_KEY"}
  },
  "default": {"endpoint": "lmstudio", "model": "qwen3-8b"},
  "roles":   {"lead": {"endpoint": "or", "model": "openai/gpt-4o"}},
  "agents": {
    "scribe":   {"instructions": "You are the scribe. ...", "description": "Writes the report",
                 "tools": ["read_file", "write_file"]},
    "reviewer": {"instructions_file": "~/prompts/reviewer.md"},
    "coder":    null
  }
}
```
- `"$NAME"` as an `api_key` reads that environment variable when the endpoint is first used.
- `roles` picks the model per agent; `agents` defines or overrides agents (`null` removes a built-in).
- An endpoint can set `"api": "responses"` if the server implements the Responses API (most local servers don't, so the default is Chat Completions).

## 8. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `✗ APIConnectionError` | Server not running, or wrong URL. Check `fava endpoint list`; for LM Studio start the server in the Developer tab. |
| `✗ ... 401` / "environment variable X is not set" | Export the key in the *same shell*: `export ANTHROPIC_API_KEY=...`. |
| `✗ ... 400` mentioning tools / `strict` | The model or server doesn't support tool calling, or rejects a request field. Try a different model. |
| Agents loop or never finish | The model is too weak to use handoffs. Use a stronger model for `lead` (`fava model set lead ...`), or raise `--max-turns` (default 30). |
| Wrong model name | `fava endpoint models <endpoint>` lists the ids the server accepts. |

**Provider notes**: Anthropic's OpenAI-compatibility layer ignores `strict` tool schemas and is documented as mainly for testing, so tool use may be less reliable there than via OpenRouter. Gemini uses the Gemini API endpoint (not Vertex). The three remote presets have not been exercised against live keys in this repo's tests.

## 9. Development

```bash
python -m fava.selftest
```
Runs the whole stack offline against two scripted OpenAI-compatible mock servers: tool calls, handoffs in both directions, parallel delegation, custom agents, per-agent models on separate endpoints, and the config commands. It does **not** test a real LLM.

Layout: `fava/cli.py` (commands + REPL), `fava/ui.py` (terminal output, mascot), `fava/team.py` (agent army), `fava/agent_tools.py` (tools), `fava/config.py` (endpoints, presets), `fava/run.py` (running a task).

Output conventions: answers go to stdout and everything else (activity, banner, errors) to stderr, so `fava "task" > answer.md` captures just the answer. Colors respect `NO_COLOR` and turn off when piped.
