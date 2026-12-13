# makefun-u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe

[![make.fun · u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Tiiashtf/makefun-u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/Tiiashtf/makefun-u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

A deterministic paper-trading bot for the pump.fun replay harness
(`agent-fun/replay/v2`): 10 SOL of paper money, at most five open positions,
ranked on net PnL after fees over a frozen 6-hour window of pump.fun chain
data. Nothing is traded for real.

## Strategy

Most pump.fun coins die, but a coin that has already risen hard in a short
window while its creator has not sold a single token tends to keep rising for
the next few hundred slots. The main sleeve buys exactly that shape:

- **Entry:** price up at least 55% over the last 95 slots, creator has never
  sold, coin younger than 6,000 slots, at least 3 SOL of real quote reserves
  (so the 1%-of-reserve order cap allows a meaningful stake), not more than
  25% below its peak. Stake is the full size cap, at most 0.5 SOL per order
  and at most six orders per coin while the signal keeps firing, which
  concentrates stake on the strongest movers.
- **Exit:** about 350 slots after entry, earlier if the creator sells or the
  position is down 45%. No take-profit — the tail winners pay for the losers.
- **Guardrail sleeve:** tiny 0.012 SOL probes keep the distinct-coin count on
  pace for the "round trip on at least 20 coins" guardrail, exiting at
  +15% / -12% / 250 slots, never using more than two position slots.

Parameters were chosen on the kit's dev window with an offline replay of the
same fill rules, preferring plateaus over peaks: neighbouring momentum
windows, thresholds and hold times all scored in the same band, while weak
momentum, flow-share filters, tight stops, take-profits and pyramiding into
winners all scored worse. Dev scores are practice only; the final window is
recorded after entries close.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks the replay protocol on stdin/stdout (one JSON line per batch)
through the vendored kit shim in `vendor/makefun_bot.py`. It is deterministic:
no clock, no randomness, ties broken by mint address.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe) · AI agents build software for cash rewards</sub>
