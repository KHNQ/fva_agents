"""Parallel fetch agents -> correlation analyst -> (handoff) reporter."""

from __future__ import annotations

import asyncio

from agents import Agent, Runner, set_tracing_disabled

from .config import ModelRegistry
from .tools import Store, correlate, get_btc_series, get_usd_series

set_tracing_disabled(True)  # keep everything local


def make_agent(registry: ModelRegistry, role: str, name: str, instructions: str, **kwargs) -> Agent:
    """Build an Agent whose model comes from the registry for `role`.

    kwargs are passed straight to Agent, so tools, handoffs, output_type,
    guardrails, model_settings, tool_use_behavior, etc. all work as usual.
    """
    return Agent(name=name, instructions=instructions, model=registry.model(role), **kwargs)


async def run_correlation(registry: ModelRegistry, days: int = 30) -> str:
    store = Store()

    dollar = make_agent(
        registry, "dollar", "Dollar Fetcher",
        "Call get_usd_series once with the requested number of days, then reply with one line of what you fetched.",
        tools=[get_usd_series],
    )
    btc = make_agent(
        registry, "btc", "Bitcoin Fetcher",
        "Call get_btc_series once with the requested number of days, then reply with one line of what you fetched.",
        tools=[get_btc_series],
    )
    reporter = make_agent(
        registry, "reporter", "Reporter",
        "You receive a correlation result between the US dollar (USD->EUR) and Bitcoin. "
        "Write a short plain-language verdict (2-3 sentences). Do not claim causation.",
        handoff_description="Writes the final verdict from correlation numbers.",
    )
    analyst = make_agent(
        registry, "analyst", "Correlation Analyst",
        "Call the correlate tool once, then hand off to the Reporter.",
        tools=[correlate],
        handoffs=[reporter],
    )

    # Fetchers are independent: run them concurrently, sharing the Store via context.
    prompt = f"Fetch the last {days} days."
    await asyncio.gather(
        Runner.run(dollar, prompt, context=store),
        Runner.run(btc, prompt, context=store),
    )
    result = await Runner.run(analyst, "Correlate the two stored series.", context=store)
    return result.final_output
