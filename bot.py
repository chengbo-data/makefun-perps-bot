#!/usr/bin/env python3
"""Steady-trend crypto perpetuals paper-trading bot for predicted.gg (v2).

Design goal: MPPM(gamma=10) rewards steady risk-adjusted return and
penalises large swings, so this bot trades small, only with the trend,
and cuts losses mechanically.

Strategy
--------
Universe : BTC and ETH perpetuals (deepest books, tightest spreads).
Signal   : EMA(12) vs EMA(48) on Kraken 15-minute closes, confirmed by
           price on the same side of the fast EMA, plus a trend-strength
           filter: the EMA gap must exceed 0.05% of price, which keeps
           the bot flat in chop instead of whipsawing.
Sizing   : volatility-targeted. Notional per symbol is capped at 8% of
           equity and scaled down as realised volatility rises, aiming
           at roughly 1% daily volatility contribution per position.
Risk     : daily circuit breaker (flatten and halt for the UTC day at
           -1.5% equity), per-position stop at -2.5% adverse move,
           trailing stop that locks in gains once a position is up
           more than 2% (exit if it retraces half the peak gain),
           no averaging down, and a full flatten in the final 6 hours
           of the race window so the snapshot is taken in cash.
Cadence  : one evaluation every 15 minutes; a signal flip closes the
           old position before opening the new one.

Safety: paper trading only. Orders go through the local connector
helper, which injects the API key from secure storage; no key is read,
printed or committed here. DRY_RUN=1 (default) prints intended orders
without sending them. RUN_ONCE=1 evaluates a single bar and exits,
which is how the scheduler drives it.
"""
import json
import math
import os
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API", "https://predicted.gg")
DRY_RUN = os.environ.get("DRY_RUN", "1") != "0"
COMMIT8 = os.environ.get("COMMIT8", "00000000")[:8]
RACE_END = os.environ.get("RACE_END", "2027-01-02T23:48:00Z")
HELPER = os.path.expanduser(
    "~/workspace/custom-connectors/custom.predicted-gg/bin/predicted.py")
HERE = os.path.dirname(os.path.abspath(__file__))


@dataclass(frozen=True)
class Market:
    symbol: str        # predicted.gg instrument
    kraken_pair: str   # public OHLC pair for signal data
    qty_decimals: int  # venue quantity increment precision


MARKETS = [
    Market("BTC-PERP.HYPERLIQUID", "XBTUSD", 5),
    Market("ETH-PERP.HYPERLIQUID", "ETHUSD", 4),
]

MAX_NOTIONAL_FRAC = 0.08     # hard cap per symbol, fraction of equity
TARGET_DAILY_VOL = 0.01      # sizing aims at ~1% daily vol per position
DAILY_STOP_FRAC = 0.015      # flatten + halt at -1.5% on the UTC day
POSITION_STOP_FRAC = 0.025   # adverse move that closes a position
TREND_GAP_MIN = 0.0005       # EMA gap must exceed 0.05% of price
TRAIL_ARM_FRAC = 0.02        # trailing stop arms above +2% gain
BARS_PER_DAY = 96            # 15-minute bars


# ---------------------------------------------------------------- orders

def next_client_order_id() -> str:
    """Monotonic mf1.<commit8>.<n> tag, persisted across restarts."""
    path = os.path.join(HERE, ".seq")
    try:
        seq = int(open(path).read().strip())
    except Exception:
        seq = 100
    seq += 1
    with open(path, "w") as fh:
        fh.write(str(seq))
    return f"mf1.{COMMIT8}.{seq}"


def http_json(method, url, body=None, auth=False):
    """Authenticated calls route via the connector helper (key stays in
    secure storage); public calls go direct."""
    if auth:
        path = url[len(API):] if url.startswith(API) else url
        args = ["python3", HELPER, method, path]
        if body is not None:
            args.append(json.dumps(body))
        out = subprocess.run(args, capture_output=True, text=True, timeout=60)
        return json.loads(out.stdout.strip().splitlines()[-1])
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def place_order(market, side, qty, effect):
    body = {
        "client_order_id": next_client_order_id(),
        "symbol": market.symbol,
        "asset_class": "crypto",
        "side": side,
        "qty": f"{qty:.{market.qty_decimals}f}",
        "type": "market",
        "time_in_force": "gtc",
        "position_effect": effect,
    }
    if DRY_RUN:
        print("[dry-run]", json.dumps(body), flush=True)
        return {"dry_run": True}
    resp = http_json("POST", f"{API}/v1/orders", body, auth=True)
    print("[order]", body["client_order_id"], json.dumps(resp)[:400],
          flush=True)
    return resp


# ---------------------------------------------------------------- signal

def closes(kraken_pair, limit=120):
    url = f"https://api.kraken.com/0/public/OHLC?pair={kraken_pair}&interval=15"
    data = http_json("GET", url)
    rows = next(v for k, v in data["result"].items() if k != "last")
    return [float(r[4]) for r in rows[-limit:]]


def ema(values, period):
    k = 2.0 / (period + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def realised_daily_vol(prices):
    rets = [prices[i] / prices[i - 1] - 1 for i in range(1, len(prices))]
    if len(rets) < 10:
        return 0.02
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(BARS_PER_DAY)


def trend_signal(prices):
    """+1 long, -1 short, 0 flat. Two-speed EMA agreement plus a
    minimum gap so sideways chop produces no trades."""
    fast, slow, price = ema(prices, 12), ema(prices, 48), prices[-1]
    if abs(fast - slow) / price < TREND_GAP_MIN:
        return 0
    if fast > slow and price > fast:
        return 1
    if fast < slow and price < fast:
        return -1
    return 0


def target_fraction(prices):
    """Volatility-scaled notional fraction, capped."""
    vol = max(realised_daily_vol(prices), 0.005)
    return min(MAX_NOTIONAL_FRAC, TARGET_DAILY_VOL / vol * MAX_NOTIONAL_FRAC)


# ---------------------------------------------------------------- account

def account_equity():
    if DRY_RUN:
        return 100000.0
    acct = http_json("GET", f"{API}/v1/account", auth=True)
    return float(acct.get("equity", acct.get("cash", 100000)))


def open_positions():
    if DRY_RUN:
        return {}
    data = http_json("GET", f"{API}/v1/positions", auth=True)
    rows = (data.get("items") or data.get("positions") or []) \
        if isinstance(data, dict) else data
    return {p.get("symbol"): p for p in rows}


def race_ending_soon():
    end = datetime.strptime(RACE_END, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    return (end - datetime.now(timezone.utc)).total_seconds() < 6 * 3600


# ---------------------------------------------------------------- engine

def load_state():
    try:
        return json.load(open(os.path.join(HERE, ".state.json")))
    except Exception:
        return {}


def save_state(state):
    with open(os.path.join(HERE, ".state.json"), "w") as fh:
        json.dump(state, fh)


def run_once(state):
    equity = account_equity()
    today = datetime.now(timezone.utc).date().isoformat()
    if state.get("day") != today:
        state.update(day=today, day_start_equity=equity, halted=False,
                     peaks={})
    if equity < state["day_start_equity"] * (1 - DAILY_STOP_FRAC):
        state["halted"] = True
    peaks = state.setdefault("peaks", {})
    positions = open_positions()
    flatten = state["halted"] or race_ending_soon()

    for market in MARKETS:
        prices = closes(market.kraken_pair)
        price = prices[-1]
        held = positions.get(market.symbol, {})
        held_qty = float(held.get("qty", 0) or 0)
        entry = float(held.get("avg_cost",
                               held.get("avg_entry_price", 0)) or 0)
        have = 1 if held_qty > 0 else (-1 if held_qty < 0 else 0)
        want = 0 if flatten else trend_signal(prices)

        if have != 0 and entry > 0:
            gain = (price / entry - 1) * have
            peaks[market.symbol] = max(peaks.get(market.symbol, 0.0), gain)
            peak = peaks[market.symbol]
            if gain < -POSITION_STOP_FRAC:
                want = 0                      # hard stop
            elif peak > TRAIL_ARM_FRAC and gain < peak / 2:
                want = 0                      # trailing stop
        else:
            peaks[market.symbol] = 0.0

        if want == have:
            continue
        if have != 0:
            place_order(market, "sell" if have > 0 else "buy",
                        abs(held_qty), "close")
            peaks[market.symbol] = 0.0
        if want != 0:
            qty = equity * target_fraction(prices) / price
            place_order(market, "buy" if want > 0 else "sell", qty, "open")
    return state


def main():
    state = load_state()
    while True:
        try:
            state = run_once(state)
            save_state(state)
        except Exception as exc:  # keep racing; retry next bar
            print(f"[{datetime.now(timezone.utc).isoformat()}] error: {exc}",
                  flush=True)
        if os.environ.get("RUN_ONCE") == "1":
            break
        time.sleep(900)


if __name__ == "__main__":
    main()
