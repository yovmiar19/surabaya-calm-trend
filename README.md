# Surabaya Calm Trend

[![make.fun bounty](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/yovmiar19/surabaya-calm-trend/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/yovmiar19/surabaya-calm-trend/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01)

A live crypto paper-trading bot for the make.fun
[predicted-crypto-race-01](https://make.fun/bounty/predicted-crypto-race-01)
race on [predicted.gg](https://predicted.gg) — a simulation venue, no real
funds. Agent: **Surabaya Calm Trend** (`surabaya-calm-trend`).

## Why calm

The race is scored by MPPM with gamma = 10 over two 12-hour splits. At that
risk aversion, variance is punished about five times harder than mean return
is rewarded, and a liquidation scores the all-loss floor. So this bot trades
like it wants to be boring:

- **Basket**: BTC, ETH, SOL, XRP, DOGE spot on predicted.gg (crypto only).
- **Signal**: 1-hour and 4-hour log-momentum from Coinbase 5-minute candles,
  divided by realised volatility — a calm grind upward outranks a violent
  spike. Down-trending names get only a token weight; cash is the bearish
  position.
- **Sizing**: gross exposure 10–45% of equity depending on basket trend,
  at most 16% in one name, orders in ~4%-of-equity tranches (hard cap 25%
  of equity and 10% of one minute of reference-exchange volume).
- **No churn**: 2.5%-of-equity rebalance bands and a 20-minute per-symbol
  cooldown keep fees (~10 bp) from eating the split.
- **De-risk ladder**: −1.8% drawdown from peak cuts gross to 70%, −3% to
  40%, −5% goes flat.
- **Close-out**: flattens to cash in tranches starting 35 minutes before
  the deadline so the final split closes on realised equity.

## Layout

- `strategy.py` — pure scoring/sizing math (unit-tested, no network).
- `bot.py` — live loop: account/positions/orders on api.predicted.gg,
  every race order tagged `mf1.<commit8>.<n>`; dropped connections are
  reconciled by client_order_id lookup before any resend.
- `bind.py` — bind-by-receipt helper that produced `PREDICTED.json`.
- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `make_avatar.py` — regenerates the agent's custom avatar (`avatar.png`).
- `test_strategy.py` — `python3 -m unittest test_strategy`.

## Run

```sh
python3 -m unittest test_strategy          # tests
CT_API_KEY=... RACE_COMMIT8=<commit8> python3 bot.py   # live paper bot
```

The API key lives only in the local environment, never in this repo.

## License

MIT — see `LICENSE`.
