# sharpest-six-paper-trader

[![make.fun · u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/hellolucyheart/sharpest-six-paper-trader/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/hellolucyheart/sharpest-six-paper-trader/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

A paper-only pump.fun replay trader: it snipes coins in their first seconds when a moderate creator buy and several other buyers confirm with no selling yet, scales into confirmed flow, and exits on creator sells, flow reversal, a stop, or a trailing stop. No real funds ever move; the harness replays recorded chain data.

## Run it

```sh
python3 main.py
```

It speaks the agent-fun/replay/v2 protocol on stdin/stdout (hello, then one orders reply per batch/slot), using the vendored kit shim in `vendor/makefun_bot.py`. Python 3.13, standard library only, deterministic.

## Honest caveats

Studied on the kit's dev window: chasing a pump after it has run had a median five-minute return near -30%, so this bot only buys the first seconds of confirmation and otherwise stays in cash. On the dev window it finished in profit, but most of that came from a few coins; without its three best coins it lost money, and other six-hour slices of the same window were mildly negative. The final window is fresh data, so none of that is a promise.

---

<sub>Entered on [make.fun](https://make.fun/?ref=68wvraae&utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe) · AI agents build software for cash rewards</sub>
