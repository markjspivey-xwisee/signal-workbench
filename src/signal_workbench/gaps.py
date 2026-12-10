"""Why the real result differs from the modelled one, sorted into buckets.

The model enters at the signal price with a fixed notional and leaves at its modelled exit. A real trade is filled a
little later, at another price, in another size, pays other costs, leaves somewhere else, or is never filled at all.
For every signal taken as logged that has a modelled result under the configured exit, the difference

    gap = real result - modelled net result

is split so that the buckets add up to it exactly:

    no_fill          the signal has no real result: the model counted a trade that did not happen
    entry_timing     the market moved between the signal and the minute of the fill (needs the fill's time)
    entry_slippage   the fill price against the market in that minute
    exit_mismatch    the real exit price against the modelled exit price, on the shares the strategy closed itself
    closed_outside   the same, on the shares closed outside the strategy's own orders (by hand, or by another tool):
                     trade rows marked `outside`
    cost             real fees against the modelled spread and fee
    size             the real position against the modelled notional
    unexplained      the trade row gives a result and no prices, so nothing can be split

All but `size` are measured on the real quantity, so they are dollars that were really made or lost.
"""
from __future__ import annotations

from .config import Config, ConfigError

BUCKETS = (("no_fill", "n", "Not filled: the model counted a signal that has no real result"),
           ("entry_timing", "t", "Entry timing: the market moved between the signal and the fill"),
           ("entry_slippage", "e", "Entry slippage: the fill price against the market in that minute"),
           ("exit_mismatch", "x", "Exit: the real exit price against the modelled exit price"),
           ("closed_outside", "o", "Closed outside: the exit of shares closed by hand or by another tool, against the modelled exit"),
           ("cost", "c", "Costs: real fees against the modelled spread and fee"),
           ("size", "z", "Size: the real position against the modelled notional"),
           ("unexplained", "u", "Not broken down: the trade row gives a result and no prices"))


def split(side, price, bps, notional, model_costs, fill, market=None):
    """The gap of one signal as {short bucket key: dollars}, zero parts left out.

    side, price     the signal's side and price
    bps             its modelled return under the configured exit, in basis points
    notional        the modelled position in dollars; model_costs: the modelled spread and fee in dollars
    fill            None when the signal has no real result, else a dict: q (quantity filled, 0 when the trade rows
                    give only a result), entry and exit (average prices), fees, other (results given without prices),
                    and optionally qo and exit_o: the quantity closed outside the strategy's own orders, at that average price
    market          the market price in the minute of the fill, when its time is known"""
    sign = -1.0 if side == "short" else 1.0
    r = bps / 10000
    if fill is None:
        out = {"n": -(r * notional - model_costs)}
    else:
        q = fill["q"]
        out = {"u": fill["other"]}
        if q:
            market = price if market is None else market
            modelled_exit = price * (1 + sign * r)
            qo = fill.get("qo") or 0.0
            closed_outside = sign * (fill.get("exit_o", 0.0) - modelled_exit) * qo if qo else 0.0
            out.update(t=sign * (price - market) * q, e=sign * (market - fill["entry"]) * q,
                       x=sign * (fill["exit"] - modelled_exit) * q - closed_outside, o=closed_outside,
                       c=model_costs - fill["fees"], z=r * (price * q - notional))
        else:
            out["u"] -= r * notional - model_costs
    return {k: round(v, 2) for k, v in out.items() if abs(v) >= 0.005}


def buckets(config: Config, data, strategy=None, first=None, last=None):
    """The gap between the real and the modelled result of the signals taken as logged, bucket by bucket."""
    if not data["meta"].get("has_trades"):
        raise ConfigError("there are no real results to compare with: the configuration has no [sources.trades]")
    st = None
    if strategy is not None:
        st = config.strategy(strategy)
        if st is None:
            raise ConfigError(f"no strategy named {strategy!r}; there are: {', '.join(s.name for s in config.strategies)}")
    rows = [r for r in data["rows"] if r["o"] == "taken" and (st is None or config.strategies[r["s"]] is st)
            and (first is None or r["d"] >= first) and (last is None or r["d"] <= last)]
    scored = [r for r in rows if "gap" in r]
    out = []
    for name, key, meaning in BUCKETS:
        hit = [r["gap"][key] for r in scored if key in r["gap"]]
        out.append(dict(bucket=name, signals=len(hit), dollars=round(sum(hit), 2), meaning=meaning))
    gap = round(sum(b["dollars"] for b in out), 2)
    real = round(sum(r["real"] for r in scored if "real" in r), 2)
    return dict(strategy=st.name if st else "all strategies", signals_taken=len(rows), compared=len(scored),
                not_compared=len(rows) - len(scored), modelled_net=round(real - gap, 2), real=real, gap=gap, buckets=out,
                reading="gap = real less modelled net, over the signals taken as logged that have a modelled result under the configured exit; the buckets add "
                        "up to it. A negative bucket is money the model counted and the account did not make. `not_compared` signals have no modelled "
                        "result, so there is nothing to compare. Entry timing needs the fill's time in the trades table; without it, it shows in entry slippage.")
