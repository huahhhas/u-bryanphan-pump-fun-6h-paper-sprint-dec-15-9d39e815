"""Pump.fun 6H paper sprint bot: confirmed-momentum entries, trailing exits.

Protocol: agent-fun/replay/v2. The hello message carries capital, caps and
fees; each batch carries the slot, fills, account, marks and chain events;
the bot answers every batch with orders (the vendored shim owns the wire).

Idea: most new pump.fun coins die within minutes, and the 1%-of-reserve
order cap means a meaningful stake is only possible once a coin already has
real SOL behind it. Dev-window grading showed buying straight into built-up
reserve buys the local top (latency plus ~1.25% fees), so this bot buys the
dip instead: a young coin that already proved itself (peak real reserve
past a few SOL, several distinct non-creator buyers, creator not dumping),
pulled back in price from its peak while keeping most of its reserve, and
is seeing fresh buying again. Winners are ridden with a trailing stop
armed after a solid gain, half is banked near a double, and losers are cut
by a hard stop, a dead-money exit, a creator-sell exit, a stale-peak exit
or a time stop.

Guardrails: at least 20 coins need a >= 0.01 SOL round trip and drawdown
must stay under 50%. A pacing rule relaxes entry standards with small
probe stakes when completed round trips lag the pace needed to clear 20
well inside a 6-hour window, and new entries halt if marked equity falls
far below its peak. Everything is integer arithmetic on batch data only:
no clock, no environment, no randomness, so two runs agree byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry proof thresholds (main tier). Dev grading showed loose proof churns
# hundreds of median-losing trades and bleeds fees, so proof is strict and
# entries are spaced out: quality over quantity.
MIN_RESERVE = 6 * SOL
MAX_AGE_SLOTS = 2400
MIN_BUYERS = 6
MAX_VIRTUAL_QUOTE = 43 * SOL
STAKE = 14 * SOL // 100
MIN_STAKE = 4 * SOL // 100        # 0.04 SOL; below this the trade is noise
ENTRY_COOLDOWN = 600
STRONG_RESERVE = 16 * SOL        # exceptional proof may skip the cooldown
STRONG_BUYERS = 14

# Probe tier: keeps the 20-coin round-trip guardrail fed.
PROBE_RESERVE = 3 * SOL // 2     # 1.5 SOL
PROBE_BUYERS = 2
PROBE_STAKE = 15 * SOL // 1000    # 0.015 SOL, still above the 0.01 floor
ROUND_TRIP_TARGET = 24
PACE_SLOTS = 42000               # aim to clear the target inside ~4.7h

# Exits, as ratios of cost (percent).
HARD_STOP_PCT = 70
BANK_PCT = 180
TRAIL_ARM_PCT = 150              # trailing stop arms at >= 150% of cost
TRAIL_KEEP_PCT = 60
STALE_SLOTS = 700
TIME_STOP_SLOTS = 2700
MAX_POSITIONS = 5
MAX_EXPOSURE = 3 * SOL // 2      # 1.5 SOL of cost at risk at once
EQUITY_HALT_PCT = 68             # stop opening below 68% of peak equity
SLIPPAGE_BPS = 2500


class Coin:
    __slots__ = ("creator", "born_slot", "buyers", "buy_vol", "sell_vol",
                 "creator_sold", "entered", "entry_slot", "peak_mark",
                 "peak_slot", "banked", "peak_vq", "peak_reserve")

    def __init__(self, creator, born_slot):
        self.creator = creator
        self.born_slot = born_slot
        self.buyers = set()
        self.buy_vol = 0
        self.sell_vol = 0
        self.creator_sold = False
        self.entered = False
        self.entry_slot = 0
        self.peak_mark = 0
        self.peak_slot = 0
        self.banked = False
        self.peak_vq = 0
        self.peak_reserve = 0


coins = {}
start_slot = None
round_trips = 0
peak_equity = 0
sold_mints = set()
last_entry_slot = -10 ** 9


def mark_value(state, mint, tokens):
    """Lamports the position would roughly fetch selling into the curve now."""
    curve = state.curves.get(mint)
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0
    # Constant-product sell: quote out = vq * t / (vt + t), less ~1.25% fees.
    out = curve.virtual_quote_reserves * tokens // (curve.virtual_token_reserves + tokens)
    return out * 9875 // 10000


def note_events(batch):
    for e in batch["events"]:
        kind = e.get("event")
        mint = e.get("mint")
        if not mint:
            continue
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(e.get("creator"), e.get("slot", batch["slot"]))
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                coin = coins[mint] = Coin(e.get("creator"), batch["slot"])
            vq = int(e.get("virtual_quote_reserves") or 0)
            if vq > coin.peak_vq:
                coin.peak_vq = vq
            rq = int(e.get("real_quote_reserves") or 0)
            if rq > coin.peak_reserve:
                coin.peak_reserve = rq
            amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            user = e.get("user")
            if e.get("is_buy"):
                coin.buy_vol += amount
                if user and user != coin.creator:
                    coin.buyers.add(user)
            else:
                coin.sell_vol += amount
                if user and user == coin.creator:
                    coin.creator_sold = True


def note_fills(batch):
    global round_trips
    for f in batch["fills"]:
        if f.get("status") not in (None, "filled"):
            continue
        order = f.get("order") or {}
        side = f.get("side") or order.get("side")
        mint = f.get("mint") or order.get("mint")
        if side == "sell" and mint and mint not in sold_mints:
            # A first sell on a coin we bought closes (part of) a round trip;
            # count it once per coin toward the guardrail pace.
            coin = coins.get(mint)
            if coin is not None and coin.entered:
                sold_mints.add(mint)
                round_trips += 1


def exit_orders(state, batch, budget):
    orders = []
    slot = batch["slot"]
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    for mint, holding in list(state.positions.items()):
        if len(orders) >= budget or mint in pending_sells:
            continue
        coin = coins.get(mint)
        cost = holding.cost_lamports
        if cost <= 0:
            continue
        mark = mark_value(state, mint, holding.token_amount)
        if coin is not None:
            if mark > coin.peak_mark:
                coin.peak_mark = mark
                coin.peak_slot = slot
            age = slot - coin.entry_slot
        else:
            age = 0
        sell_all = False
        sell_half = False
        if mark * 100 <= cost * HARD_STOP_PCT:
            sell_all = True
        elif coin is not None and coin.creator_sold and mark * 100 <= cost * 130:
            sell_all = True
        elif coin is not None and coin.peak_mark * 100 >= cost * TRAIL_ARM_PCT \
                and mark * 100 <= coin.peak_mark * TRAIL_KEEP_PCT:
            sell_all = True
        elif age >= TIME_STOP_SLOTS:
            sell_all = True
        elif age >= 250 and mark * 100 <= cost * 104:
            # Dead money: no follow-through soon after entry means the
            # momentum proof was a local top; recycle the slot cheaply.
            sell_all = True
        elif coin is not None and mark > cost and slot - coin.peak_slot >= STALE_SLOTS \
                and coin.peak_mark * 100 >= cost * 120:
            sell_all = True
        elif coin is not None and not coin.banked and mark * 100 >= cost * BANK_PCT:
            sell_half = True
        if sell_all:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
        elif sell_half:
            coin.banked = True
            coin.peak_mark = mark // 2
            coin.peak_slot = slot
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount // 2,
                           "max_slippage_bps": SLIPPAGE_BPS})
    return orders


def entry_orders(state, batch, budget, slots_free, free_cash):
    global last_entry_slot
    orders = []
    slot = batch["slot"]
    elapsed = slot - start_slot
    # Pace: fraction of the target that should be done by now (capped at
    # the target itself, so probes stop once the guardrail is fed).
    due = min(ROUND_TRIP_TARGET, ROUND_TRIP_TARGET * elapsed // PACE_SLOTS)
    behind = round_trips + state.committed_position_count() < due
    exposure = sum(h.cost_lamports for h in state.positions.values())
    for e in batch["events"]:
        if len(orders) >= budget or slots_free <= 0:
            break
        if e.get("event") != "TradeEvent" or not e.get("is_buy"):
            continue
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None or coin.entered or coin.creator_sold:
            continue
        if mint in state.positions:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.created_slot is None:
            continue
        if slot - curve.created_slot > MAX_AGE_SLOTS:
            continue
        if curve.virtual_quote_reserves > MAX_VIRTUAL_QUOTE:
            continue
        cap = state.max_buy_lamports(mint)
        reserve = curve.real_quote_reserves
        # Dip entry: dev grading showed buying straight into built-up
        # reserve buys the local top. Instead require the coin to have
        # proven itself (peak reserve), pulled back in price from its
        # peak virtual quote, kept most of its reserve, and be seeing
        # fresh buying again (this event is a buy).
        dip = (coin.peak_reserve >= MIN_RESERVE
               and reserve * 100 >= coin.peak_reserve * 55
               and curve.virtual_quote_reserves * 100 <= coin.peak_vq * 88
               and len(coin.buyers) >= MIN_BUYERS)
        if dip:
            strong = reserve >= STRONG_RESERVE and len(coin.buyers) >= STRONG_BUYERS
            if not strong and slot - last_entry_slot < ENTRY_COOLDOWN:
                continue
            stake = min(STAKE, cap)
            if stake < MIN_STAKE:
                continue
        elif behind and slot - last_entry_slot >= 1500 \
                and coin.sell_vol * 3 <= coin.buy_vol \
                and reserve >= PROBE_RESERVE and len(coin.buyers) >= PROBE_BUYERS:
            stake = min(PROBE_STAKE, cap)
            if stake < 11 * SOL // 1000:
                continue
        else:
            continue
        tx = state.tx_fee_lamports()
        if free_cash < stake + tx or exposure + stake > MAX_EXPOSURE:
            continue
        coin.entered = True
        coin.entry_slot = slot
        last_entry_slot = slot
        coin.peak_mark = stake
        coin.peak_slot = slot
        orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                       "max_slippage_bps": SLIPPAGE_BPS})
        free_cash -= stake + tx
        exposure += stake
        slots_free -= 1
    return orders


def on_batch(state, batch):
    global start_slot, peak_equity
    if start_slot is None:
        start_slot = batch["slot"]
    note_events(batch)
    note_fills(batch)
    equity = state.cash + sum(
        mark_value(state, mint, h.token_amount)
        for mint, h in state.positions.items())
    if equity > peak_equity:
        peak_equity = equity
    max_orders = state.hello["caps"]["max_orders_per_batch"]
    orders = exit_orders(state, batch, max_orders)
    halted = peak_equity > 0 and equity * 100 < peak_equity * EQUITY_HALT_PCT
    if not halted and len(orders) < max_orders:
        slots_free = MAX_POSITIONS - state.committed_position_count()
        if slots_free > 0:
            orders += entry_orders(state, batch, max_orders - len(orders),
                                   slots_free, state.free_cash_lamports())
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
