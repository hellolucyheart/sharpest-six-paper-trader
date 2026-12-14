"""Sharpest-6h paper trader for the make.fun pump.fun replay (agent-fun/replay/v2).

Paper only: the harness replays recorded pump.fun chain data; no real funds move.
The bot reads each hello/batch message, tracks every mint from its CreateEvent on,
and answers each batch with orders for that slot. Design, from studying the kit's
dev window: chasing a pump after it has run loses (the median coin is down ~30%
five minutes later), while entering in the first seconds -- a moderate creator
buy, a few other buyers, almost no selling yet -- has positive expectancy when
the exit is a trailing stop rather than a fixed target. So this bot snipes that
early confirmation small (the per-order cap is 1% of the curve's real reserve),
scales in only while fresh buy flow confirms, and leaves fast when the creator
sells, flow reverses, or the trailing stop trips. It is deterministic: no clock,
no randomness, iteration always in first-seen order.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = 1_000_000_000

# Tunable knobs (tuned on the dev window with walk-forward splits, kept round
# on purpose so the final 6h window is not being fit coin by coin).
P = {
    "entry_age_max": 45,        # seconds after CreateEvent to consider a snipe
    "entry_rq_min": 0.4,        # real quote reserve band at entry, SOL
    "entry_rq_max": 6.0,
    "dev_buy_min": 0.2,       # creator's own buy, SOL: skin in the game ...
    "dev_buy_max": 1.2,        # ... but not a whale dev who is the whole pump
    "uniq_buyers_min": 5,
    "sell_share_max": 0.0,     # sell volume / buy volume so far
    "price_mult_max": 2.4,      # price vs the curve's opening price
    "target_invest": 2.0,      # SOL per coin, reached by scaling in
    "add_every_sec": 8,         # minimum seconds between scale-in buys
    "add_age_max": 900,         # stop scaling in after this coin age
    "add_flow_min": 0.4,       # net buy flow (SOL, last 60s) to scale in
    "add_min_gain": -0.10,      # only scale in above this gain vs average entry
    "stop_loss": 0.15,          # exit at -15% vs average entry
    "pace_target_trips": 24,    # round trips to pace for over a 6h window
    "loose_target_invest": 0.2,  # smaller size when filters loosen for pace
    "trail_arm": 0.15,          # trailing stop arms after +15% peak gain
    "trail_drop": 0.20,         # ... and exits 20% below the peak price
    "timeout_sec": 1800,        # hard exit after 30 minutes held
    "stale_sec": 420,           # exit a loser with no trade for 7 minutes
    "flow_exit_sol": 0.25,       # net sell flow (SOL, last 120s) that forces exit
    "buy_slippage_bps": 2000,
    "sell_slippage_bps": 3000,
    "min_order_sol": 0.012,     # below this the tx fee eats the trade
    "creator_exit_min_sol": 0.000001,  # creator sell volume (SOL) that forces exit
    "partial_tp_gain": 1.5,    # sell half once at +150% gain, let the rest ride
    "brake_dd": 0.25,           # stop opening new risk past this equity drawdown
}


class Coin:
    __slots__ = ("mint", "creator", "t_create", "price0", "price", "rq", "peak",
                 "dev_buy", "buy_vol", "sell_vol", "buyers", "creator_sold", "creator_sell_vol",
                 "flow", "last_trade_t", "complete")

    def __init__(self, mint, creator, t, price, rq):
        self.mint = mint
        self.creator = creator
        self.t_create = t
        self.price0 = price
        self.price = price
        self.rq = rq
        self.peak = price
        self.dev_buy = 0.0
        self.buy_vol = 0.0
        self.sell_vol = 0.0
        self.buyers = set()
        self.creator_sold = False
        self.creator_sell_vol = 0.0
        self.flow = deque()          # (t, signed_sol) trades, pruned to 180s
        self.last_trade_t = t
        self.complete = False

    def net_flow(self, now, window):
        return sum(s for t, s in self.flow if now - t <= window)


class Position:
    __slots__ = ("mint", "t_entry", "peak", "invested", "last_add_t", "adds", "target", "partial_done")

    def __init__(self, mint, t, price, invested):
        self.mint = mint
        self.t_entry = t
        self.peak = price
        self.invested = invested
        self.last_add_t = t
        self.adds = 1
        self.target = P["target_invest"]
        self.partial_done = False


class Trader:
    def __init__(self):
        self.coins = {}              # mint -> Coin, first-seen order
        self.recent = deque()        # mints created lately: the only snipe candidates
        self.positions = {}          # mint -> Position (our intent; fills lag)
        self.selling = {}            # mint -> time the exit was sent (retry if it fails)
        self.now = 0
        self.first_t = None
        self.closed_trips = 0
        self.loose = False
        self.equity_peak = None
        self.braked = False

    # -- market data ------------------------------------------------------
    def _on_event(self, e):
        kind = e["event"]
        mint = e["mint"]
        t = int(e.get("timestamp") or self.now)
        self.now = max(self.now, t)
        if kind == "CreateEvent":
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            price = vq / vt if vt else 0.0
            self.coins[mint] = Coin(mint, e.get("creator"), t, price, 0.0)
            self.recent.append(mint)
            return
        coin = self.coins.get(mint)
        if coin is None:
            vq = int(e.get("virtual_quote_reserves") or 0)
            vt = int(e.get("virtual_token_reserves") or 0)
            coin = Coin(mint, e.get("creator"), t, vq / vt if vt else 0.0, 0.0)
            coin.t_create = t - 10_000      # seen mid-life: never a snipe
            self.coins[mint] = coin
        if kind == "CompleteEvent":
            coin.complete = True
            return
        # TradeEvent
        vq = int(e["virtual_quote_reserves"])
        vt = int(e["virtual_token_reserves"])
        if vt:
            coin.price = vq / vt
            coin.peak = max(coin.peak, coin.price)
        coin.rq = int(e["real_quote_reserves"]) / SOL
        sol = int(e["quote_amount"]) / SOL
        coin.last_trade_t = t
        if e["is_buy"]:
            coin.buy_vol += sol
            coin.buyers.add(e["user"])
            if e["user"] == coin.creator:
                coin.dev_buy += sol
            coin.flow.append((t, sol))
        else:
            coin.sell_vol += sol
            if e["user"] == coin.creator:
                coin.creator_sold = True
                coin.creator_sell_vol += sol
            coin.flow.append((t, -sol))
        while coin.flow and t - coin.flow[0][0] > 180:
            coin.flow.popleft()
        pos = self.positions.get(mint)
        if pos is not None:
            pos.peak = max(pos.peak, coin.price)

    # -- decisions --------------------------------------------------------
    def _entry_ok(self, coin):
        age = self.now - coin.t_create
        if age < 0 or age > P["entry_age_max"] or coin.complete:
            return False
        rq_max = 12.0 if self.loose else P["entry_rq_max"]
        dev_lo = 0.05 if self.loose else P["dev_buy_min"]
        dev_hi = 2.5 if self.loose else P["dev_buy_max"]
        uniq_min = 3 if self.loose else P["uniq_buyers_min"]
        sell_share = 0.08 if self.loose else P["sell_share_max"]
        if not (P["entry_rq_min"] <= coin.rq <= rq_max):
            return False
        if not (dev_lo <= coin.dev_buy <= dev_hi):
            return False
        if len(coin.buyers) < uniq_min or coin.creator_sold:
            return False
        if coin.buy_vol <= 0 or coin.sell_vol > sell_share * coin.buy_vol:
            return False
        if coin.price0 > 0 and coin.price > P["price_mult_max"] * coin.price0:
            return False
        return True

    def _exit_reason(self, state, coin, pos):
        held = state.positions.get(coin.mint)
        if held is None or held.token_amount <= 0:
            return None
        avg = held.cost_lamports / held.token_amount if held.token_amount else 0.0
        gain = coin.price / avg - 1.0 if avg > 0 else 0.0
        held_for = self.now - pos.t_entry
        if coin.creator_sell_vol >= P["creator_exit_min_sol"]:
            return "creator_sold"
        if gain <= -P["stop_loss"]:
            return "stop_loss"
        if pos.peak > 0 and avg > 0 and pos.peak / avg - 1.0 >= P["trail_arm"]:
            if coin.price <= pos.peak * (1.0 - P["trail_drop"]):
                return "trailing_stop"
        if held_for >= P["timeout_sec"]:
            return "timeout"
        if gain < 0 and self.now - coin.last_trade_t >= P["stale_sec"]:
            return "stale_loser"
        if gain < 0.20 and coin.net_flow(self.now, 120) <= -P["flow_exit_sol"]:
            return "flow_reversal"
        return None

    def on_batch(self, state, batch):
        for e in batch["events"]:
            self._on_event(e)
        if self.first_t is None and self.now:
            self.first_t = self.now
        # Drop positions the account no longer holds (filled exits, closes).
        for mint in list(self.positions):
            if mint not in state.positions and mint in self.selling:
                if self.positions[mint].invested >= 0.01:
                    self.closed_trips += 1
                del self.positions[mint]
                del self.selling[mint]
        # Guardrail pace: the bar is 20 round trips; if strict filters are
        # pacing below ~26 per 6h, loosen them (at smaller size) until caught up.
        if self.first_t is not None:
            elapsed = self.now - self.first_t
            done = self.closed_trips + len(self.positions)
            self.loose = elapsed > 1800 and done < P["pace_target_trips"] * elapsed / 21600.0
        # An exit that neither filled nor is pending after 30s failed: retry it.
        for mint, sent_t in list(self.selling.items()):
            pending_sell = any(p.order["side"] == "sell" and p.order["mint"] == mint
                               for p in state.pending.values())
            if not pending_sell and self.now - sent_t > 30:
                del self.selling[mint]
        orders = []
        cap_orders = state.hello["caps"]["max_orders_per_batch"]
        max_open = state.hello["caps"]["max_open_positions"]
        free_cash = state.free_cash_lamports() / SOL

        # Drawdown brake: mark equity, stop opening new risk past -25%.
        equity = state.cash / SOL
        for mint, held in state.positions.items():
            coin = self.coins.get(mint)
            if coin is not None:
                equity += held.token_amount * coin.price / SOL
        if self.equity_peak is None or equity > self.equity_peak:
            self.equity_peak = equity
        self.braked = equity < (1.0 - P["brake_dd"]) * self.equity_peak

        # 1) Exits first: they free position slots and stop the bleeding.
        for mint, pos in list(self.positions.items()):
            coin = self.coins.get(mint)
            if coin is None or mint in self.selling or coin.complete:
                continue
            held0 = state.positions.get(mint)
            if (not pos.partial_done and held0 is not None and held0.token_amount > 1
                    and held0.cost_lamports > 0):
                avg0 = held0.cost_lamports / held0.token_amount
                if avg0 > 0 and coin.price / avg0 - 1.0 >= P["partial_tp_gain"]:
                    orders.append({"side": "sell", "mint": mint,
                                   "token_amount": held0.token_amount // 2,
                                   "max_slippage_bps": P["sell_slippage_bps"]})
                    pos.partial_done = True
                    if len(orders) >= cap_orders:
                        return orders
                    continue
            if self._exit_reason(state, coin, pos) is None:
                continue
            held = state.positions.get(mint)
            if held is None or held.token_amount <= 0:
                continue
            if any(p.order["side"] == "sell" and p.order["mint"] == mint
                   for p in state.pending.values()):
                continue
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": held.token_amount,
                           "max_slippage_bps": P["sell_slippage_bps"]})
            self.selling[mint] = self.now
            if len(orders) >= cap_orders:
                return orders

        # 2) Scale in to confirmed winners, throttled, capped per coin.
        for mint, pos in list(self.positions.items()):
            if len(orders) >= cap_orders or mint in self.selling:
                continue
            coin = self.coins.get(mint)
            if coin is None or coin.complete or coin.creator_sold:
                continue
            if pos.invested >= pos.target:
                continue
            if self.now - pos.last_add_t < P["add_every_sec"]:
                continue
            if self.now - coin.t_create > P["add_age_max"]:
                continue
            if coin.net_flow(self.now, 60) < P["add_flow_min"]:
                continue
            held = state.positions.get(mint)
            if held is not None and held.token_amount > 0:
                avg = held.cost_lamports / held.token_amount
                if avg > 0 and coin.price < (1.0 + P["add_min_gain"]) * avg:
                    continue            # never average down into a dump
            room = pos.target - pos.invested
            size = min(state.max_buy_lamports(mint) / SOL * 0.98, room, free_cash * 0.5)
            if size < P["min_order_sol"]:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": int(size * SOL),
                           "max_slippage_bps": P["buy_slippage_bps"]})
            pos.invested += size
            pos.last_add_t = self.now
            pos.adds += 1
            free_cash -= size

        # 3) New snipes while a position slot and cash remain.
        while self.recent:
            head = self.coins.get(self.recent[0])
            if head is not None and self.now - head.t_create <= P["entry_age_max"]:
                break
            self.recent.popleft()
        if not self.braked:
            for mint in list(self.recent):
                coin = self.coins[mint]
                if len(orders) >= cap_orders:
                    break
                if mint in self.positions or mint in state.positions:
                    continue
                if state.committed_position_count() + len(
                        [o for o in orders if o["side"] == "buy"]) >= max_open:
                    break
                if not self._entry_ok(coin):
                    continue
                target = P["loose_target_invest"] if self.loose else P["target_invest"]
                size = min(state.max_buy_lamports(mint) / SOL * 0.98,
                           target, free_cash * 0.5)
                if size < P["min_order_sol"]:
                    continue
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": int(size * SOL),
                               "max_slippage_bps": P["buy_slippage_bps"]})
                pos = Position(mint, self.now, coin.price, size)
                pos.target = target
                self.positions[mint] = pos
                free_cash -= size
        return orders


def main():
    trader = Trader()
    makefun_bot.run(trader.on_batch)


if __name__ == "__main__":
    main()
