#!/usr/bin/env python3
"""Steady-trend crypto perpetuals paper-trading bot for predicted.gg.

Strategy (designed for MPPM gamma=10: steady risk-adjusted return,
large swings penalised):
- Universe: BTC and ETH perpetuals only (deepest books, lowest slippage).
- Signal: EMA(12) vs EMA(48) on 15-minute closes from Kraken public
  OHLC (no API key). Trade only in the trend direction.
- Sizing: volatility-targeted. Position notional is capped at 8% of
  equity per symbol and scaled down when realised volatility is high.
  Never uses leverage beyond the paper account's own margin rules.
- Risk: hard daily stop (flatten and halt for the UTC day at -1.5%
  equity), per-position stop at -2.5% adverse move, no averaging down,
  flatten everything in the final 6 hours of the race window.
- Cadence: evaluates every 15 minutes; a signal flip closes then opens.
  Expected fills over 7 days: roughly 15-40, above the 10-fill minimum
  without churn.

Safety: paper trading only. The API key is read from the CT_API_KEY
environment variable and is never printed or committed. DRY_RUN=1 (the
default) prints intended orders without sending them.
"""
import json
import os
import time
import subprocess
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API", "https://predicted.gg")
API_KEY = os.environ.get("CT_API_KEY", "")
DRY_RUN = os.environ.get("DRY_RUN", "1") != "0"
COMMIT8 = os.environ.get("COMMIT8", "00000000")[:8]
RACE_END = os.environ.get("RACE_END", "2027-01-02T23:48:00Z")

SYMBOLS = [  # (predicted.gg symbol, Kraken pair for public OHLC)
    ("BTC-PERP.HYPERLIQUID", "XBTUSD"),
    ("ETH-PERP.HYPERLIQUID", "ETHUSD"),
]
MAX_NOTIONAL_FRAC = 0.08      # per symbol, fraction of equity
DAILY_STOP_FRAC = 0.015       # flatten + halt at -1.5% on the UTC day
POSITION_STOP_FRAC = 0.025    # adverse move that closes a position
TARGET_DAILY_VOL = 0.01       # scale size toward ~1% daily vol contribution

_SEQ_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".seq")

def next_client_order_id() -> str:
    try:
        seq = int(open(_SEQ_FILE).read().strip())
    except Exception:
        seq = 100
    seq += 1
    open(_SEQ_FILE, "w").write(str(seq))
    return f"mf1.{COMMIT8}.{seq}"


HELPER = os.path.expanduser("~/workspace/custom-connectors/custom.predicted-gg/bin/predicted.py")

def http_json(method: str, url: str, body=None, auth=False):
    if auth:
        # Route through the connector helper; the API key stays in secure storage.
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


def closes(kraken_pair: str, limit: int = 120):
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
    return (var ** 0.5) * (96 ** 0.5)  # 96 fifteen-minute bars per day


def signal(prices) -> int:
    """+1 long, -1 short, 0 flat. Requires trend agreement at two speeds."""
    fast, slow = ema(prices, 12), ema(prices, 48)
    price = prices[-1]
    if fast > slow and price > fast:
        return 1
    if fast < slow and price < fast:
        return -1
    return 0


def account():
    return http_json("GET", f"{API}/v1/account", auth=True)


def positions():
    data = http_json("GET", f"{API}/v1/positions", auth=True)
    rows = (data.get("items") or data.get("positions") or []) if isinstance(data, dict) else data
    return {p.get("symbol"): p for p in rows}


def place_order(symbol, side, qty, effect):
    body = {
        "client_order_id": next_client_order_id(),
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "qty": f"{qty:.5f}" if symbol.startswith("BTC") else f"{qty:.4f}",
        "type": "market",
        "time_in_force": "gtc",
        "position_effect": effect,
    }
    if DRY_RUN:
        print("[dry-run]", json.dumps(body))
        return {"dry_run": True}
    resp = http_json("POST", f"{API}/v1/orders", body, auth=True)
    print("[order]", body["client_order_id"], json.dumps(resp)[:400], flush=True)
    return resp


def race_over_soon() -> bool:
    end = datetime.strptime(RACE_END, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    return (end - datetime.now(timezone.utc)).total_seconds() < 6 * 3600


def run_once(state):
    acct = {"equity": "100000"} if DRY_RUN else account()
    equity = float(acct.get("equity", acct.get("cash", 100000)))
    today = datetime.now(timezone.utc).date().isoformat()
    if state.get("day") != today:
        state.update(day=today, day_start_equity=equity, halted=False)
    if equity < state["day_start_equity"] * (1 - DAILY_STOP_FRAC):
        state["halted"] = True
    pos = {} if DRY_RUN else positions()

    for symbol, bsym in SYMBOLS:
        prices = closes(bsym)
        price = prices[-1]
        held = pos.get(symbol, {})
        held_qty = float(held.get("qty", 0) or 0)
        entry = float(held.get("avg_cost", held.get("avg_entry_price", 0)) or 0)
        want = 0 if (state["halted"] or race_over_soon()) else signal(prices)

        # Position stop-loss.
        if held_qty != 0 and entry > 0:
            adverse = (price / entry - 1) * (1 if held_qty > 0 else -1)
            if adverse < -POSITION_STOP_FRAC:
                want = 0
        have = 1 if held_qty > 0 else (-1 if held_qty < 0 else 0)
        if want == have:
            continue
        if have != 0:  # close first
            place_order(symbol, "sell" if have > 0 else "buy",
                        abs(held_qty), "close")
        if want != 0:
            vol = max(realised_daily_vol(prices), 0.005)
            frac = min(MAX_NOTIONAL_FRAC, TARGET_DAILY_VOL / vol
                       * MAX_NOTIONAL_FRAC)
            qty = equity * frac / price
            place_order(symbol, "buy" if want > 0 else "sell", qty, "open")
    return state


def main():
    if not DRY_RUN and not API_KEY:
        pass  # key via connector helper
    state = {}
    while True:
        try:
            state = run_once(state)
        except Exception as exc:  # keep racing; log and retry next bar
            print(f"[{datetime.now(timezone.utc).isoformat()}] error: {exc}")
        if os.environ.get("RUN_ONCE") == "1":
            break
        time.sleep(900)


if __name__ == "__main__":
    main()
