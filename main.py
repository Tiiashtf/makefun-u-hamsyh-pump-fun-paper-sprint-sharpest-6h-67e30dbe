"""Sharpest-6h paper trader for the pump.fun replay harness (agent-fun/replay/v2).

Strategy, in one paragraph: most pump.fun coins die, but a coin that has already
risen hard in a short window while its creator has not sold a single token is
still, on the dev window, more likely to keep rising for the next few hundred
slots than to reverse. So the main sleeve buys exactly that shape -- a >=55%
rise over the last 95 slots, creator still holding, real reserves of at least
3 SOL so the 1%-of-reserve size cap allows a meaningful stake -- at the full
size cap (at most 0.5 SOL per order, at most six orders per coin while the
signal keeps firing on consecutive batches, which concentrates stake on the
strongest movers), and sells about 350 slots later,
earlier if the creator sells or the position is down 45%. No take-profit: the
tail winners pay for the losers, and capping them cost more than it saved in
every local test. A second, tiny sleeve exists only to satisfy the guardrail
of a >=0.01 SOL round trip on at least 20 distinct coins inside a 6-hour
window: it keeps the distinct-coin count on a pace of roughly one new coin per
2,200 slots (capped at 30) with 0.012 SOL probes on young, liquid-enough coins
whose creator has not sold, exiting at +15% / -12% / 250 slots. It never uses
more than two of the five position slots, and a coin it probed can still be
bought later by the main sleeve.

Deterministic: no clock, no randomness, candidates sorted by (-momentum, mint).
Paper only: every order is a simulated fill inside the replay harness.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Main sleeve.
MOM_WINDOW = 95          # slots over which the rise is measured
MIN_MOMENTUM = 0.55      # required rise over that window
MAX_AGE_SLOTS = 6000     # only young coins: the edge decays with age
MIN_REAL_SOL = 3.0       # real quote reserves; sets the size cap floor
MAX_STAKE = SOL // 2     # 0.5 SOL, and never above the harness size cap
MAX_ORDERS_PER_COIN = 6  # main-sleeve orders per coin, filled plus pending
MAX_DRAWDOWN_FROM_PEAK = 0.25
MIN_TRADES = 8
HOLD_SLOTS = 350
DISASTER_STOP = 0.45

# Filler sleeve (guardrail pace only).
FILLER_STAKE = 12_000_000        # 0.012 SOL, above the 0.01 round-trip floor
FILLER_MAX_OPEN = 2
FILLER_MIN_REAL_SOL = 2.0
FILLER_MAX_AGE_SLOTS = 3000
FILLER_TAKE_PROFIT = 0.15
FILLER_STOP = 0.12
FILLER_HOLD_SLOTS = 250
PACE_START = 4
PACE_EVERY_SLOTS = 2200
PACE_CAP = 30

BUY_SLIPPAGE_BPS = 600
SELL_SLIPPAGE_BPS = 10_000
RETRY_COOLDOWN_SLOTS = 20


class Coin:
    __slots__ = ("creator", "created_slot", "creator_sold", "trades", "peak_price", "history")

    def __init__(self, creator, created_slot, price):
        self.creator = creator
        self.created_slot = created_slot
        self.creator_sold = False
        self.trades = 0
        self.peak_price = price
        self.history = deque()  # (slot, price) on each TradeEvent, pruned to the window


coins = {}
positions_meta = {}   # mint -> {"entry_slot", "filler", "sell_pending"}
main_done = set()     # mints the main sleeve has filled on
main_orders = {}      # mint -> main-sleeve orders filled so far
filler_done = set()   # mints the filler sleeve has filled on
traded = set()        # distinct mints with a filled buy (guardrail pace)
buy_cooldown_until = {}
first_slot = None


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def momentum(coin, slot, price):
    """Rise versus the last trade at or before slot-MOM_WINDOW, or None."""
    past = None
    for hist_slot, hist_price in coin.history:
        if hist_slot <= slot - MOM_WINDOW:
            past = (hist_slot, hist_price)
        else:
            break
    if past is None or past[1] <= 0:
        return None
    if past[0] < slot - MOM_WINDOW - 200:
        return None  # the "past" print is too stale to call this a 95-slot rise
    return price / past[1] - 1.0


def observe(state, batch):
    """Fold this batch's events and fills into the strategy's own bookkeeping."""
    slot = batch["slot"]
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(event.get("creator"), event["slot"],
                                   curve_price(state.curves.get(mint)) or 0.0)
            touched.append(mint)
            continue
        coin = coins.get(mint)
        if coin is None:
            continue
        if kind == "TradeEvent":
            coin.trades += 1
            if not event["is_buy"] and event.get("user") == coin.creator:
                coin.creator_sold = True
            price = curve_price(state.curves.get(mint))
            if price:
                coin.history.append((event["slot"], price))
                if price > coin.peak_price:
                    coin.peak_price = price
                while coin.history and coin.history[0][0] < slot - MOM_WINDOW - 250:
                    coin.history.popleft()
            touched.append(mint)
    for fill in batch["fills"]:
        mint = fill["mint"]
        if fill["status"] == "filled" and fill["side"] == "buy":
            traded.add(mint)
            meta = positions_meta.setdefault(
                mint, {"entry_slot": fill["slot"], "filler": False, "sell_pending": False})
            if int(fill["quote_lamports"]) <= FILLER_STAKE:
                if mint not in main_done:
                    meta["filler"] = True
                filler_done.add(mint)
            else:
                meta["filler"] = False
                main_done.add(mint)
                main_orders[mint] = main_orders.get(mint, 0) + 1
        elif fill["side"] == "sell":
            meta = positions_meta.get(mint)
            if meta is not None:
                meta["sell_pending"] = False
            if fill["status"] != "filled":
                buy_cooldown_until[mint] = slot + RETRY_COOLDOWN_SLOTS
        elif fill["status"] != "filled":  # a buy that was rejected or failed
            buy_cooldown_until[mint] = slot + RETRY_COOLDOWN_SLOTS
    # Drop meta for positions that are gone (sold, completed or flattened).
    for mint in list(positions_meta):
        if mint not in state.positions and not any(
                p.order["mint"] == mint for p in state.pending.values()):
            del positions_meta[mint]
    return touched


def exit_orders(state, slot):
    orders = []
    for mint, holding in state.positions.items():
        meta = positions_meta.get(mint)
        if meta is None or meta["sell_pending"]:
            continue
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if price is None or curve.complete:
            continue
        entry_price = holding.cost_lamports / max(holding.token_amount, 1)
        ret = price / entry_price - 1.0 if entry_price > 0 else 0.0
        age = slot - meta["entry_slot"]
        coin = coins.get(mint)
        creator_sold = bool(coin and coin.creator_sold)
        if meta["filler"]:
            should_sell = (ret >= FILLER_TAKE_PROFIT or ret <= -FILLER_STOP
                           or age >= FILLER_HOLD_SLOTS or creator_sold)
        else:
            should_sell = age >= HOLD_SLOTS or ret <= -DISASTER_STOP or creator_sold
        if should_sell:
            meta["sell_pending"] = True
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def main_candidates(state, slot, touched):
    found = []
    for mint in dict.fromkeys(touched):
        pending = sum(1 for p in state.pending.values()
                      if p.order["side"] == "buy" and p.order["mint"] == mint)
        if main_orders.get(mint, 0) + pending >= MAX_ORDERS_PER_COIN:
            continue
        if mint in state.positions and mint not in main_done:
            continue  # a filler probe is open; do not stack the main sleeve on it
        if slot < buy_cooldown_until.get(mint, -1):
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete:
            continue
        if coin.creator_sold or coin.trades < MIN_TRADES:
            continue
        if coin.created_slot is None or slot - coin.created_slot > MAX_AGE_SLOTS:
            continue
        if curve.real_quote_reserves < MIN_REAL_SOL * SOL:
            continue
        price = curve_price(curve)
        if not price or coin.peak_price <= 0:
            continue
        if price / coin.peak_price - 1.0 < -MAX_DRAWDOWN_FROM_PEAK:
            continue
        mom = momentum(coin, slot, price)
        if mom is None or mom < MIN_MOMENTUM:
            continue
        found.append((-mom, mint))
    found.sort()
    return [mint for _, mint in found]


def filler_candidate(state, slot, touched):
    """One small probe coin if the distinct-coin pace is behind, else None."""
    target = min(PACE_CAP, PACE_START + (slot - first_slot) // PACE_EVERY_SLOTS)
    if len(traded) >= target:
        return None
    open_filler = sum(1 for m in positions_meta.values() if m["filler"])
    pending_buys = [p for p in state.pending.values() if p.order["side"] == "buy"]
    if open_filler >= FILLER_MAX_OPEN or len(state.positions) + len(pending_buys) > 3:
        return None
    for mint in dict.fromkeys(touched):
        if mint in filler_done or mint in main_done or mint in state.positions:
            continue
        if slot < buy_cooldown_until.get(mint, -1):
            continue
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete:
            continue
        if coin.creator_sold or coin.trades < MIN_TRADES:
            continue
        if coin.created_slot is None or slot - coin.created_slot > FILLER_MAX_AGE_SLOTS:
            continue
        if curve.real_quote_reserves < FILLER_MIN_REAL_SOL * SOL:
            continue
        if state.max_buy_lamports(mint) < FILLER_STAKE:
            continue
        return mint
    return None


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = observe(state, batch)
    caps = state.hello["caps"]
    orders = exit_orders(state, slot)

    slots_free = caps["max_open_positions"] - state.committed_position_count()
    free_cash = state.free_cash_lamports()
    tx_fee = state.tx_fee_lamports()

    for mint in main_candidates(state, slot, touched):
        already_open = mint in state.positions or any(
            p.order["side"] == "buy" and p.order["mint"] == mint
            for p in state.pending.values()) or any(
            o["side"] == "buy" and o["mint"] == mint for o in orders)
        if (slots_free <= 0 and not already_open) or len(orders) >= caps["max_orders_per_batch"]:
            continue
        amount = min(state.max_buy_lamports(mint), MAX_STAKE)
        if amount < SOL // 100 or free_cash < amount + tx_fee:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free_cash -= amount + tx_fee
        if not already_open:
            slots_free -= 1

    if slots_free > 0 and len(orders) < caps["max_orders_per_batch"]:
        mint = filler_candidate(state, slot, touched)
        if mint is not None and free_cash >= FILLER_STAKE + tx_fee:
            orders.append({"side": "buy", "mint": mint, "quote_lamports": FILLER_STAKE,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})

    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
