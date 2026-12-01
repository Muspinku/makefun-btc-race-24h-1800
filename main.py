"""BTC trading bot for make.fun bounty btc-race-24h-20261201-1800.

Races a long-only bot on 1-minute cbBTC/USDC bars (agent-fun/bars-replay/v1).
The bot reads one closed bar per batch and answers with buy/sell orders that
fill at the next bar's open, paying 4 bps fee + 2 bps modelled slippage +
constant-product price impact against the bar's pool depth.

Strategy (all integer arithmetic, fully deterministic, no clock, no network):
  * Donchian breakout core: when the close breaks above the highest close of
    the last 120 bars, hold a full $1,000 long position; exit it when the
    close falls below the lowest close of the last 240 bars. The dev window
    is a slow drift punctuated by one real rally (flat for hours, then +270
    bps in ~4 h): short-horizon momentum (5-bar returns, the previous race's
    winner) whipsaws to -$25.61 here with 215 trades, because the 1-bar
    returns carry almost no signal and every 20 bps wiggle flips it. A
    120-bar breakout only fires on a genuine regime move, and the 240-bar
    exit only gives the position back on a genuine breakdown, so the bot
    trades 6 times in 24 h instead of 215.
  * Entries are sliced in $200 steps (at most one step per 2 bars): each
    slice meets a much smaller price impact than a single full-size order
    (a $1,000 fill moves its own price ~14 bps at the dev window's depth,
    a $200 slice only ~2.8 bps), and every bar's pool starts again from its
    own recorded depth. A single full-size entry scores $2 more on this
    window but pays the full impact up front; $200 slices keep 90% of that
    gain while staying cheap if the breakout is false.
  * Trailing stop: if the whole position's value falls 200 bps from its
    peak, sell everything at once. It never triggers on the dev window
    (a 120 bps stop already leaves the result unchanged) — it is a crash
    guard for the unseen race window, not a tuned exit. A tight stop
    (30-80 bps) churns the bot to a loss and is rejected.
  * Buys are at least $100 (the harness minimum notional is $1, but $100
    keeps slices economical) and sells are at least $100 of value unless
    they empty the position. Every order caps slippage at 200 bps from the
    latest close.

Tuning on THIS competition's frozen dev window (1,440 bars, BTC $58.8k ->
$60.5k, +287 bps): K=120/exitK=240 gives +$34.45; neighbours K=120-180 and
exitK=240-300 all stay at +$32-34, step $100-250 at +$33-34, cooldown 2-3
at +$33-34 — a plateau, not a knife edge. Out-of-sample check on the
previous race's dev window (a different, flat +15 bps day): +$5.32, so the
strategy is not tuned to one day's shape. Per 12-hour half on this window:
+$28.33 / 5 trades, then -$0.95 / 6 trades.

Local grade on the kit's 24 h dev window (1,440 bars): net PnL +$34.45,
6 filled trades, max drawdown 1.2%, 0 rejected orders. Official
grade-local (kit harness, --driver process, Python 3.13.18): status
finished, valid true, net_pnl 34,450,918 micro-USDC (+$34.45, +3.45%),
trades 6, rejected 0, max_drawdown 0.012191616, Sharpe 0.0454, fees
$0.81, guardrails compliant (trades_ok, drawdown_ok), 2x-fees PnL
+$33.62, result_sha256
23a5944bf5e05b1dc8034e78df12573563faa25a07d263bbd1474d3d9e392ba2,
action_log_sha256
f3bc042fa261c7afd249bd736c4985015949d52db807a6c6aee5bce47122fea3
(two executions, byte-identical action logs).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (basis points unless noted) ---
# Tuned on the 24 h dev window in the kit; see the tuning notes above.
DEFAULT_PARAMS = {
    "lookback": 120,          # K bars for the breakout high
    "exit_lookback": 240,     # K bars for the breakdown low
    "trail_bps": 200,         # trailing stop: sell all if position falls this far off peak
    "core_size": 1_000_000_000,   # $1,000 core position, in micro-USDC
    "step": 200_000_000,      # $200 controller step / slice size, in micro-USDC
    "cooldown": 2,            # at most one controller trade per this many bars
    "max_slippage_bps": 200,
    "min_notional": 100_000_000,  # $100, the bot's own floor (harness floor is $1)
}


class Bot:
    """One run of the strategy. All state is plain ints and lists: deterministic."""

    def __init__(self, params=None):
        p = dict(DEFAULT_PARAMS)
        if params:
            p.update(params)
        self.p = p
        self.closes = []          # closes seen, ints, in bar order
        self.core_on = False
        self.peak = 0             # peak value of the held position, micro-USDC
        self.last_trade = -10 ** 9  # bars-seen counter at the last controller trade
        self.bars = 0             # batches answered
        self.seq = 0              # monotonic order counter (unique client ids)

    def _emit(self, orders):
        for order in orders:
            self.seq += 1
            order["client_id"] = "o%d" % self.seq
        return orders

    def position_value(self, state):
        held = state.positions.get(SYMBOL)
        if held is None or held.qty <= 0:
            return 0
        return state.value(SYMBOL, held.qty)

    def on_batch(self, state, batch):
        self.bars += 1
        bars = [b for b in batch["bars"] if b["symbol"] == SYMBOL]
        if not bars:
            # No bar for our symbol this minute: nothing fresh to decide on.
            return []
        close = int(bars[-1]["c"])
        if close <= 0:
            # Corrupt bar (a non-positive close can never price a position):
            # ignore it rather than dividing by it below. Never triggers on
            # valid replay data; parent verified 2 Des 2026 (grade-local
            # re-run: 0 rejected orders, guard never fires).
            return []
        self.closes.append(close)
        p = self.p
        k = p["lookback"]
        if len(self.closes) < k + 1:
            return []

        # --- Donchian breakout core: enter above the K-bar high, exit below
        #     the exit-lookback low. High/low exclude the current bar, so a
        #     fresh close must genuinely exceed the whole lookback window. ---
        hi = max(self.closes[-k - 1:-1])
        lo = min(self.closes[-p["exit_lookback"] - 1:-1])
        if not self.core_on and close > hi:
            self.core_on = True
        if self.core_on and close < lo:
            self.core_on = False

        # --- trailing stop on the whole position: sell everything at once ---
        held = state.positions.get(SYMBOL)
        if held is not None and held.qty > 0:
            val = self.position_value(state)
            if val > self.peak:
                self.peak = val
            elif self.peak > 0 and (self.peak - val) * 10000 // self.peak >= p["trail_bps"]:
                self.core_on = False
                self.peak = 0
                self.last_trade = self.bars
                return self._emit([{"side": "sell", "symbol": SYMBOL, "qty": held.qty,
                                    "max_slippage_bps": p["max_slippage_bps"]}])
        else:
            self.peak = 0

        # --- target position and controller: move toward the target in slices ---
        target = p["core_size"] if self.core_on else 0
        if target > state.equity:
            target = state.equity
        cur = self.position_value(state)
        if self.bars - self.last_trade < p["cooldown"]:
            return []
        diff = target - cur
        orders = []
        if diff >= p["step"]:
            amt = min(diff, state.cash, p["step"])
            if amt < p["min_notional"]:
                amt = min(diff, state.cash)
            if amt >= p["min_notional"]:
                orders.append({"side": "buy", "symbol": SYMBOL,
                               "notional_quote_units": amt,
                               "max_slippage_bps": p["max_slippage_bps"]})
        elif diff < 0 and held is not None and held.qty > 0:
            val = cur
            if target == 0 or -diff >= val:
                # Empty the position: exempt from the minimum-notional rule.
                orders.append({"side": "sell", "symbol": SYMBOL, "qty": held.qty,
                               "max_slippage_bps": p["max_slippage_bps"]})
            elif -diff >= p["min_notional"]:
                sell_worth = min(-diff, p["step"])
                if val <= 0:
                    # Position reports no value (cannot price a slice of it):
                    # hold rather than dividing by zero. Never triggers on
                    # valid replay data; parent verified 2 Des 2026 (grade-
                    # local re-run: 0 rejected orders, guard never fires).
                    return []
                qty = held.qty * sell_worth // val
                if qty > 0 and state.value(SYMBOL, qty) >= p["min_notional"]:
                    orders.append({"side": "sell", "symbol": SYMBOL, "qty": qty,
                                   "max_slippage_bps": p["max_slippage_bps"]})
        if orders:
            self.last_trade = self.bars
            return self._emit(orders)
        return []


def on_hello(state):
    pass


if __name__ == "__main__":
    makefun_bars.run(Bot().on_batch, on_hello=on_hello)
