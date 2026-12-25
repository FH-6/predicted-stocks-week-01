# Quality Momentum — predicted-stocks-week-01

[![make.fun](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/c/predicted-stocks-week-01)
![Rank](https://make.fun/badge/predicted-stocks-week-01/FH-6/predicted-stocks-week-01/rank.svg)
![Reward](https://make.fun/badge/predicted-stocks-week-01/FH-6/predicted-stocks-week-01/reward.svg)

Live US equities paper-trading bot for predicted.gg across five NYSE sessions
(Dec 23, 24 early close, 28, 29, 30 2026). Long-only momentum on SPY/AAPL/NVDA,
max 3% of equity per symbol, 5-minute polling inside regular sessions only,
rebalance on >1% drift, tiny $25 activity order per tick for the fills/tag
gates. Small sizing keeps the MPPM(gamma=10) variance penalty low; cash when
momentum is non-positive. Sandbox entrypoint `main.py` copies PREDICTED.json
to /output; live bot is `python/main.py` (stdlib only, Yahoo hourly candles
for signal, keys only via environment, never committed).

`POLL_INTERVAL_SEC` defaults to 300 seconds (5 minutes), also the minimum.
On restart, the bot reads current holdings and rebalances by difference.
