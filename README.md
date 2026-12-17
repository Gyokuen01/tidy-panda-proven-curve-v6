# Proven-Curve Pyramid — pump.fun 6H Paper Trading

![make.fun](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5.svg)
![rank](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/Gyokuen01/tidy-panda-proven-curve-v6/rank.svg)
![reward](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/Gyokuen01/tidy-panda-proven-curve-v6/reward.svg)

Entry for the [make.fun bounty](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5).

## Strategy

Most pump.fun curves die. This bot only buys curves that have already
proven real demand, then pyramids into the rare ones that keep going:

- **Proven entry**: real SOL reserve inside a proven band (28–40 SOL),
  price well above launch, buying spread across many wallets (largest
  single buyer at most 20% of buy SOL), mint still young, and sell
  pressure not yet dominant.
- **Probe, then pyramid**: a small first buy (capped by the harness
  order-size limit), then fixed-size adds each time price steps up
  from the last add — never adding into weakness.
- **Exits**: fast stop-loss, a partial take-profit ladder, a trailing
  exit once a position is well in profit, a stale-position exit, and
  the harness close on curve completion.
- **Discipline**: at most four concurrent positions, a cash floor kept
  uncommitted, and no re-entry into a mint once traded.

Standard library only. `main.py` is the entrypoint; `vendor/` holds
the make.fun Python protocol shim from the competition kit.
