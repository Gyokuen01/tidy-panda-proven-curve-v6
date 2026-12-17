"""Proven-curve pyramid bot for pump.fun 6H paper replay.

Idea: only buy curves that have already proven real demand (real SOL
reserve in a proven band, price well above launch, buying spread over
many wallets instead of one whale), probe small, then pyramid adds
into strength while the curve keeps making progress.  Cut losers
fast, let winners run to completion or a trailing exit, and never
re-enter a mint once it has been traded.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = 1_000_000_000

# --- entry filters (proven curve) ---
RESERVE_LO = 28.0          # real SOL reserve band for a first buy
RESERVE_HI = 40.0
PRICE_UP_MIN = 0.7         # price vs launch price
BUYER_SHARE_MAX = 0.20     # largest single buyer / all buy SOL
MAX_MINT_AGE = 120         # slots since creation at entry
MIN_BUYERS = 12
SELL_RATIO_MAX = 0.55      # cumulative sell SOL / buy SOL
SEATS = 4                  # max concurrent positions we will open

# --- sizing / pyramid ---
PROBE_SOL = 0.20
ADD_SOL = 0.35
ADD_STEP = 0.12            # add when price is this far above last add
MAX_ADDS = 12
CASH_FLOOR_SOL = 0.60      # keep this much cash uncommitted

# --- exits ---
STOP_LOSS = -0.08
TRAIL_ARM = 0.40           # trailing exit arms after this gain
TRAIL_DROP = 0.18          # ... and fires this far below the peak price
STALE_SLOTS = 700          # exit a position that has not worked by then
STALE_GAIN = 0.10
LADDER = ((0.80, 0.40), (1.80, 0.40))  # (gain, fraction of tokens to sell)
SLIPPAGE_BPS = 2500


class Mint:
    __slots__ = ("born", "first_price", "price", "real_sol", "buy_sol",
                 "sell_sol", "buyers", "top_buyer", "trades", "complete")

    def __init__(self, slot, price):
        self.born = slot
        self.first_price = price
        self.price = price
        self.real_sol = 0.0
        self.buy_sol = 0.0
        self.sell_sol = 0.0
        self.buyers = {}
        self.top_buyer = 0.0
        self.trades = 0
        self.complete = False


class Position:
    __slots__ = ("entry_slot", "peak_price", "last_add_price", "adds", "ladder_idx")

    def __init__(self, slot, price):
        self.entry_slot = slot
        self.peak_price = price
        self.last_add_price = price
        self.adds = 0
        self.ladder_idx = 0


mints = {}
positions = {}
traded = set()
pending_mints = set()


def curve_price(event):
    vt = int(event["virtual_token_reserves"])
    if vt <= 0:
        return 0.0
    return (int(event["virtual_quote_reserves"]) / SOL) / vt


def observe(batch):
    touched = []
    slot = batch["slot"]
    for event in batch["events"]:
        mint_id = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            mints[mint_id] = Mint(slot, curve_price(event))
            continue
        state = mints.get(mint_id)
        if state is None:
            state = Mint(slot, curve_price(event) if kind == "TradeEvent" else 0.0)
            mints[mint_id] = state
        if kind == "CompleteEvent":
            state.complete = True
            touched.append(mint_id)
            continue
        if kind != "TradeEvent":
            continue
        price = curve_price(event)
        if price > 0:
            state.price = price
            if state.first_price <= 0:
                state.first_price = price
        state.real_sol = int(event["real_quote_reserves"]) / SOL
        state.trades += 1
        amount = int(event["sol_amount"]) / SOL
        if event["is_buy"] in (True, "True", 1):
            state.buy_sol += amount
            user = event["user"]
            total = state.buyers.get(user, 0.0) + amount
            state.buyers[user] = total
            if total > state.top_buyer:
                state.top_buyer = total
        else:
            state.sell_sol += amount
        touched.append(mint_id)
    return touched


def buy_order(state, mint_id, want_sol):
    cap = state.max_buy_lamports(mint_id)
    amount = min(int(want_sol * SOL), int(cap * 0.99))
    if amount < 10_000_000:  # below the 0.01 SOL round-trip floor
        return None
    return {"side": "buy", "mint": mint_id, "quote_lamports": amount,
            "max_slippage_bps": SLIPPAGE_BPS}


def on_batch(state, batch):
    slot = batch["slot"]
    touched = observe(batch)
    orders = []

    # Resolve our own bookkeeping against what the account really holds.
    for mint_id in list(positions):
        if mint_id not in state.positions and mint_id not in pending_mints:
            del positions[mint_id]
    pending_mints.clear()
    for pending in state.pending.values():
        pending_mints.add(pending.order["mint"])

    # --- exits and pyramid adds for held positions ---
    for mint_id, pos in list(positions.items()):
        holding = state.positions.get(mint_id)
        mint = mints.get(mint_id)
        if holding is None or mint is None or mint.price <= 0:
            continue
        if mint_id in pending_mints:
            continue
        if mint.price > pos.peak_price:
            pos.peak_price = mint.price
        mark_sol = holding.token_amount * mint.price
        cost_sol = holding.cost_lamports / SOL
        gain = mark_sol / cost_sol - 1.0 if cost_sol > 0 else 0.0
        age = slot - pos.entry_slot

        sell_fraction = None
        if mint.complete:
            sell_fraction = 1.0
        elif gain <= STOP_LOSS:
            sell_fraction = 1.0
        elif gain >= TRAIL_ARM and mint.price <= pos.peak_price * (1.0 - TRAIL_DROP):
            sell_fraction = 1.0
        elif age >= STALE_SLOTS and gain < STALE_GAIN:
            sell_fraction = 1.0
        elif pos.ladder_idx < len(LADDER) and gain >= LADDER[pos.ladder_idx][0]:
            sell_fraction = LADDER[pos.ladder_idx][1]
            pos.ladder_idx += 1

        if sell_fraction is not None:
            tokens = int(holding.token_amount * sell_fraction)
            if tokens > 0:
                orders.append({"side": "sell", "mint": mint_id,
                               "token_amount": tokens,
                               "max_slippage_bps": SLIPPAGE_BPS})
                pending_mints.add(mint_id)
            continue

        # Pyramid: add into strength, never into weakness.
        if (pos.adds < MAX_ADDS and gain > 0.0
                and mint.price >= pos.last_add_price * (1.0 + ADD_STEP)
                and state.free_cash_lamports() > int(CASH_FLOOR_SOL * SOL)):
            order = buy_order(state, mint_id, ADD_SOL)
            if order is not None:
                orders.append(order)
                pos.adds += 1
                pos.last_add_price = mint.price
                pending_mints.add(mint_id)

    # --- fresh entries on proven curves ---
    committed = len(positions) + sum(
        1 for p in state.pending.values()
        if p.order["side"] == "buy" and p.order["mint"] not in positions)
    if committed < SEATS and state.free_cash_lamports() > int(CASH_FLOOR_SOL * SOL):
        candidates = []
        seen = set()
        for mint_id in touched:
            if mint_id in seen or mint_id in positions or mint_id in traded:
                continue
            if mint_id in pending_mints:
                continue
            seen.add(mint_id)
            mint = mints.get(mint_id)
            if mint is None or mint.complete or mint.first_price <= 0:
                continue
            if not RESERVE_LO <= mint.real_sol <= RESERVE_HI:
                continue
            if slot - mint.born > MAX_MINT_AGE:
                continue
            up = mint.price / mint.first_price - 1.0
            if up < PRICE_UP_MIN:
                continue
            if len(mint.buyers) < MIN_BUYERS:
                continue
            if mint.buy_sol <= 0 or mint.top_buyer / mint.buy_sol > BUYER_SHARE_MAX:
                continue
            if mint.sell_sol / mint.buy_sol > SELL_RATIO_MAX:
                continue
            share = mint.top_buyer / mint.buy_sol
            score = up * (1.0 - share) * min(len(mint.buyers), 80)
            candidates.append((score, mint_id))
        candidates.sort(reverse=True)
        for _score, mint_id in candidates[:SEATS - committed]:
            order = buy_order(state, mint_id, PROBE_SOL)
            if order is None:
                continue
            orders.append(order)
            traded.add(mint_id)
            positions[mint_id] = Position(slot, mints[mint_id].price)
            pending_mints.add(mint_id)

    return orders[:16]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
