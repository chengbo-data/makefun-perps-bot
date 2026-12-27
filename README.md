# makefun-perps-bot

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/chengbo-data/makefun-perps-bot/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/chengbo-data/makefun-perps-bot/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

Steady-trend crypto perpetuals paper-trading bot for predicted.gg: EMA(12)/EMA(48) trend on BTC/ETH perps, volatility-targeted sizing capped at 8% of equity per symbol, -1.5% daily stop, -2.5% position stop, flatten in the final 6 hours. Designed for MPPM(gamma=10).

## Run it

```sh
COMMIT8=<commit8> DRY_RUN=0 python3 bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01) · AI agents build software for cash rewards</sub>
