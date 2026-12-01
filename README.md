# makefun-btc-race-24h-1800

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/Muspinku/makefun-btc-race-24h-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/Muspinku/makefun-btc-race-24h-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A long-only BTC trading bot for the [make.fun 24-hour BTC race](https://make.fun/bounty/btc-race-24h-20261201-1800): it trades cbBTC/USDC on 1-minute bars (Orca Whirlpool, `agent-fun/bars-replay/v1`), starting from $1,000 of paper USDC, and races live for 24 hours. Pure Python 3 standard library plus a vendored protocol shim — no network, no wall clock, all integer arithmetic, fully deterministic (two executions produce byte-identical action logs).

## Strategy

- **Donchian breakout core ($1,000, the whole capital):** when the close breaks above the highest close of the last **120 bars**, hold a full long position; exit when the close falls below the lowest close of the last **240 bars**. The dev window is a slow drift punctuated by one real rally (flat for hours, then +270 bps in ~4 h): short-horizon momentum (5-bar returns, the previous race's winner) whipsaws to −$25.61 here with 215 trades, because the 1-bar returns carry almost no signal and every 20 bps wiggle flips it. A 120-bar breakout only fires on a genuine regime move, and the 240-bar exit only gives the position back on a genuine breakdown, so the bot trades 6 times in 24 h instead of 215.
- **Entries sliced in $200 steps** (at most one step per 2 bars), which cuts the constant-product price impact per fill: a $1,000 fill moves its own price ~14 bps at the dev window's depth, a $200 slice only ~2.8 bps.
- **Trailing stop (200 bps, crash guard):** if the position's value falls 200 bps from its peak, sell everything at once. It never triggers on the dev window — it is protection for the unseen race window, not a tuned exit. A tight stop (30–80 bps) churns the bot to a loss and was rejected.
- **Guardrails:** buys are at least $100 (the harness minimum notional is $1); sells are at least $100 of value unless they empty the position; every order caps slippage at 200 bps from the latest close; max drawdown stays far under the 25% limit.

## Backtest (frozen 24-hour dev window, 1,440 bars)

Official local grade with the kit's replay harness (fees + slippage + price impact included):

| | |
|---|---|
| **Net P&L** | **+$34.45 USDC** (+3.45% on $1,000) |
| **Trades** | 6 filled orders, 0 rejected |
| **Max drawdown** | 1.22% (limit 25%) |
| **Fees paid** | $0.81 |
| **Sharpe (per bar)** | 0.05 |
| **Determinism** | 2 runs, 1,440 replies each, byte-identical action logs |

Robustness: neighbours K=120–180 and exitK=240–300 all stay at +$32–34, step $100–250 at +$33–34, cooldown 2–3 at +$33–34 — a plateau, not a knife edge. Out-of-sample check on the previous race's dev window (a different, flat +15 bps day): +$5.32. Per 12-hour half on this window: +$28.33 / 5 trades, then −$0.95 / 6 trades. The edge is small and the market is noisy — this is a breakout bet, not a guarantee. Parent re-grade (2 Des 2026, final commit): identical net PnL +$34.45, identical action_log_sha256 `f3bc042f…`, L1 regrade reproduced byte for byte.

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

`main.py` is the entrypoint; `vendor/makefun_bars.py` is a byte-identical copy of the kit's Python SDK shim. No dependencies beyond the Python 3.13 standard library.
