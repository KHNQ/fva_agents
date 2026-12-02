"""Function tools for the USD / BTC correlation workflow.

Agents run in parallel, so they share data through a Store passed as the run
context instead of pasting number series through the model.

Set FAVA_OFFLINE=1 to use deterministic synthetic series (no network).
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta

from agents import RunContextWrapper, function_tool


@dataclass
class Store:
    series: dict[str, dict[str, float]] = field(default_factory=dict)


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "fava-agents/0.1"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def _synthetic(seed: int, start: float, days: int, drift: float, vol: float, skip_weekends: bool):
    rng = random.Random(seed)
    out, price, d = {}, start, date.today() - timedelta(days=days)
    for _ in range(days + 1):
        if not (skip_weekends and d.weekday() >= 5):
            out[d.isoformat()] = round(price, 4)
        price *= 1 + rng.gauss(drift, vol)
        d += timedelta(days=1)
    return out


def _summary(name: str, s: dict[str, float]) -> str:
    dates = sorted(s)
    first, last = s[dates[0]], s[dates[-1]]
    return (
        f"{name}: {len(s)} daily points {dates[0]}..{dates[-1]}, "
        f"first={first:.4f} last={last:.4f} change={100 * (last / first - 1):+.2f}%"
    )


@function_tool
async def get_usd_series(ctx: RunContextWrapper[Store], days: int) -> str:
    """Fetch the US dollar's daily price in euros (USD->EUR) for the last `days` days and store it.

    Args:
        days: Number of days of history, 7 to 365.
    """
    days = max(7, min(days, 365))
    if os.environ.get("FAVA_OFFLINE"):
        series = _synthetic(1, 0.92, days, 0.0, 0.003, skip_weekends=True)
    else:
        end = date.today()
        url = f"https://api.frankfurter.dev/v1/{end - timedelta(days=days)}..{end}?base=USD&symbols=EUR"
        data = await asyncio.to_thread(_get_json, url)
        series = {d: v["EUR"] for d, v in data["rates"].items()}
    ctx.context.series["usd"] = series
    return _summary("USD->EUR", series)


@function_tool
async def get_btc_series(ctx: RunContextWrapper[Store], days: int) -> str:
    """Fetch Bitcoin's daily price in USD for the last `days` days and store it.

    Args:
        days: Number of days of history, 7 to 365.
    """
    days = max(7, min(days, 365))
    if os.environ.get("FAVA_OFFLINE"):
        series = _synthetic(2, 60000.0, days, 0.001, 0.02, skip_weekends=False)
    else:
        url = f"https://api.coingecko.com/api/v3/coins/bitcoin/market_chart?vs_currency=usd&days={days}&interval=daily"
        data = await asyncio.to_thread(_get_json, url)
        series = {date.fromtimestamp(ts / 1000).isoformat(): p for ts, p in data["prices"]}
    ctx.context.series["btc"] = series
    return _summary("BTC/USD", series)


def _pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return cov / (sx * sy) if sx and sy else float("nan")


@function_tool
async def correlate(ctx: RunContextWrapper[Store]) -> str:
    """Compute the Pearson correlation between the stored USD->EUR and BTC/USD series.

    Both get_usd_series and get_btc_series must have run first. Reports the
    correlation of price levels and of daily returns over the common dates.
    """
    s = ctx.context.series
    if "usd" not in s or "btc" not in s:
        return f"error: missing series, have {sorted(s)}"
    dates = sorted(set(s["usd"]) & set(s["btc"]))
    if len(dates) < 4:
        return f"error: only {len(dates)} common dates"
    u, b = [s["usd"][d] for d in dates], [s["btc"][d] for d in dates]
    ur = [u[i] / u[i - 1] - 1 for i in range(1, len(u))]
    br = [b[i] / b[i - 1] - 1 for i in range(1, len(b))]
    return json.dumps(
        {
            "common_days": len(dates),
            "pearson_levels": round(_pearson(u, b), 4),
            "pearson_daily_returns": round(_pearson(ur, br), 4),
        }
    )
