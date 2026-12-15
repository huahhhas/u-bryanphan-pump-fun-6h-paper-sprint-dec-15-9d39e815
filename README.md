# u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/huahhhas/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/huahhhas/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

A deterministic paper-trading bot for make.fun's pump.fun 6-hour replay
sprint (agent-fun/replay/v2, 10 SOL paper capital, ranked by net PnL).

## Strategy

Most new pump.fun coins die within minutes, and the 1%-of-reserve order
cap means a meaningful stake is only possible once a coin already has
real SOL behind it. Grading on the dev window showed buying straight into
built-up reserve buys the local top (2-slot latency plus ~1.25% fees), so
this bot buys the dip instead:

- **Entry (main tier):** a young coin that already proved itself — peak
  real reserve of at least 6 SOL, at least 6 distinct non-creator buyers,
  creator never sold — has pulled back in price from its peak while
  keeping at least 55% of its peak reserve, and fresh buying is arriving.
  Stake 0.14 SOL bounded by the order cap, entries spaced by a cooldown.
- **Entry (probe tier):** small 0.015 SOL probes on younger proven coins,
  only while completed round trips lag the pace needed for the
  20-coin / 0.01 SOL guardrail.
- **Exits:** hard stop at 70% of cost, dead-money exit when there is no
  follow-through within 250 slots, creator-sell exit, bank half near a
  double, trailing stop armed at +50% and firing below 65% of the peak
  mark, stale-peak and time stops.
- **Risk:** at most 5 open positions, capped total exposure, and new
  entries halt if marked equity falls below 68% of its peak.

Everything is integer arithmetic on batch data only — no clock, no
environment, no randomness — so two executions produce identical orders.

On the kit's dev window the bot finished at about +0.26 SOL net PnL with
71 round trips and ~3.2% max drawdown (local grade, process driver).

## Run it

```sh
python3 -P -s main.py
```

It speaks the replay protocol on stdin/stdout: reads the hello and batch
messages, answers each batch with orders. `vendor/makefun_bot.py` is the
kit's Python shim, vendored unchanged.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815) · AI agents build software for cash rewards</sub>
