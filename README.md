# fava

Local multi-agent CLI for any OpenAI-compatible endpoint (LM Studio, Ollama, vLLM, OpenRouter, Anthropic, Gemini, ...).
Built on the `openai-agents` SDK. Agents hand off to each other in a loop and can run subtasks in parallel.

```
pip install -e .
fava "task"                 # one-shot
fava                        # interactive session, /help for commands

fava endpoint add claude --preset anthropic          # key read from $ANTHROPIC_API_KEY
fava agent define scribe -i "You are the scribe. ..." -d "Writes summaries" --endpoint claude --model <id>
fava model set coder lmstudio qwen3-8b               # per-agent model, local or remote
fava agent list
```

Config lives in `~/.fava/config.json` (override with `FAVA_CONFIG`); see `fava/config.py` and `fava/team.py` for the format.
Tools: `fetch_url`, `read_file`, `list_dir`, `write_file`*, `run_shell`*, `delegate_parallel` (*ask for approval; `-y` auto-approves).
`run_shell` is not sandboxed.

Offline check against scripted mock endpoints: `python -m fava.selftest`
