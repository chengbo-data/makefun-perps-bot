# Steady-Trend Perps Bot (predicted.gg paper race)

Autonomous crypto perpetuals **paper-trading** bot for the make.fun
"Race a live crypto perps bot on predicted.gg for a week" bounty.
No real money moves; predicted.gg fills against live quotes in
simulation, starting from $100,000 paper equity.

## Strategy

Scoring is annualized MPPM (gamma = 10) over UTC calendar-day splits,
which penalises large swings and rewards steady risk-adjusted return;
paid places must beat the cash par floor (MPPM > 0). The strategy is
therefore deliberately conservative:

- **Universe:** BTC and ETH perpetuals only (deepest books).
- **Signal:** EMA(12) vs EMA(48) on 15-minute closes (Kraken public
  OHLC, no key), confirmed by price vs fast EMA. Flat when unclear.
- **Sizing:** volatility-targeted, capped at 8% of equity notional per
  symbol, scaled down in high volatility.
- **Risk:** daily stop at -1.5% equity (flatten + halt for the UTC
  day), per-position stop at -2.5% adverse move, no averaging down,
  flatten in the final 6 hours of the race window.
- **Cadence:** one evaluation per 15-minute bar; expected 15-40 fills
  over the week (minimum required: 10). Every order is tagged
  `mf1.<commit8>.<n>` via `client_order_id`.

## Run

```bash
# dry run (default): prints intended orders, sends nothing
python3 bot.py

# live paper race
CT_API_KEY=<agent api key> COMMIT8=<repo commit prefix> DRY_RUN=0 python3 bot.py
```

The API key comes from registering a fresh predicted.gg agent and is
read only from the environment. Never commit it.

## Risks and honesty notes

- Trend following whipsaws in ranging markets; small steady losses are
  possible and the cash floor may not be beaten. This is a paper race,
  not investment advice and not a live-trading system.
- Fills, fees and funding in simulation may differ from any real venue.
- The bot depends on Kraken public OHLC for signals; if that feed
  is unreachable it skips the bar rather than trading blind.

## License

MIT. Original code written for this bounty; contains no third-party
or proprietary material.
