"""Modelled exits over minute bars, and the after-cost score.

One rule, stated once: a position is entered at the signal's price. On each later minute the stop is checked before
the target, so a minute that touched both counts as the stop. With neither, the position is closed at the last
minute close before the time exit. Minute bars cannot say which came first inside a minute; this choice is the
conservative one.

An exit model is a function

    exits(side, entry, bars_after, stops, targets, ends) -> (returns, minutes)

    side         "short" or "long"
    entry        entry price
    bars_after   [(minute, high, low, close), ...] strictly after the signal's minute, in time order
    stops        the strategy's stop values, None = no stop
    targets      the strategy's target values, None = no target
    ends         for each value of the time axis, the last bar minute that still counts

It returns two flat lists over every stop x target x time combination, in that nesting order: the return in basis
points (1 = 0.01%) and the minute of the bar the position was closed in, both None where no bar exists before that
time exit. Two are built in: "fixed" (grid_exits) and "trailing" (trailing_exits). A strategy can name its own as
"module:function" in [strategy.exit] model; everything else in the workbench only reads the two lists.
"""
from __future__ import annotations

import importlib


def _levels(side, entry, values, against):
    """Prices `values` percent from the entry: against the position (a stop) or in its favour (a target)."""
    up = (side == "short") == against
    return [None if v is None else entry * (1 + v / 100 if up else 1 - v / 100) for v in values]


def _first_touch(side, bars_after, prices, against):
    """For each price, the index of the first bar that touched it."""
    high_side = (side == "short") == against                 # a short's stop and a long's target are touched by the high
    hit = [None] * len(prices)
    for i, (_minute, high, low, _close) in enumerate(bars_after):
        for a, px in enumerate(prices):
            if px is not None and hit[a] is None and (high >= px if high_side else low <= px):
                hit[a] = i
    return hit


def _combine(side, entry, bars_after, stop_hits, target_px, ends):
    """`stop_hits`: for each stop, None or (bar index, exit price). Stop before target inside a minute."""
    hit_t = _first_touch(side, bars_after, target_px, against=False)
    counts = [sum(1 for b in bars_after if b[0] <= end) for end in ends]
    sign = -1.0 if side == "short" else 1.0
    out, minutes = [], []
    for stop in stop_hits:
        for b in range(len(target_px)):
            for n in counts:
                if not n:
                    out.append(None)
                    minutes.append(None)
                    continue
                si = stop[0] if stop is not None and stop[0] < n else None
                ti = hit_t[b] if hit_t[b] is not None and hit_t[b] < n else None
                if si is not None and (ti is None or si <= ti):
                    px, at = stop[1], si
                elif ti is not None:
                    px, at = target_px[b], ti
                else:
                    px, at = bars_after[n - 1][3], n - 1
                out.append(round(sign * (px - entry) / entry * 10000))
                minutes.append(bars_after[at][0])
    return out, minutes


def _check(side, entry, stops, targets, ends):
    if side not in ("short", "long"):
        raise ValueError("side must be 'short' or 'long'")
    if entry is None or entry <= 0:
        size = len(stops) * len(targets) * len(ends)
        return [None] * size, [None] * size
    return None


def grid_exits(side, entry, bars_after, stops, targets, ends):
    """The "fixed" exit model: stops and targets are percentages from the entry price and do not move."""
    bad = _check(side, entry, stops, targets, ends)
    if bad:
        return bad
    stop_px = _levels(side, entry, stops, against=True)
    hits = _first_touch(side, bars_after, stop_px, against=True)
    return _combine(side, entry, bars_after, [None if i is None else (i, px) for i, px in zip(hits, stop_px)], _levels(side, entry, targets, against=False), ends)


def grid_returns(side, entry, bars_after, stops, targets, ends):
    """grid_exits() without the minutes."""
    return grid_exits(side, entry, bars_after, stops, targets, ends)[0]


def trailing_levels(side, entry, bars_after, stop):
    """Where a trailing stop of `stop` percent stood going into each bar: that far from the best price since entry.
    The best price is the entry until a bar betters it, and a bar's own extreme moves the stop only for the bars
    after it. Returns [level before bar 0, before bar 1, ...]."""
    short = side == "short"
    best, out = entry, []
    for _minute, high, low, _close in bars_after:
        out.append(best * (1 + stop / 100) if short else best * (1 - stop / 100))
        best = min(best, low) if short else max(best, high)
    return out


def trailing_exits(side, entry, bars_after, stops, targets, ends):
    """The "trailing" exit model: each stop is a percentage from the best price since entry, so it follows a position
    that goes well and never moves back. Targets are fixed, as in grid_exits. A bar is tested against the stop as it
    stood before that bar."""
    bad = _check(side, entry, stops, targets, ends)
    if bad:
        return bad
    short = side == "short"
    hits = []
    for stop in stops:
        hit = None
        if stop is not None:
            for i, (level, (_minute, high, low, _close)) in enumerate(zip(trailing_levels(side, entry, bars_after, stop), bars_after)):
                if high >= level if short else low <= level:
                    hit = (i, level)
                    break
        hits.append(hit)
    return _combine(side, entry, bars_after, hits, _levels(side, entry, targets, against=False), ends)


BUILTIN = {"fixed": grid_exits, "trailing": trailing_exits}


def exit_model(name):
    """The function a [strategy.exit] model names: "fixed", "trailing", or "module:function" for your own."""
    if name in BUILTIN:
        return BUILTIN[name]
    module, _, function = name.partition(":")
    try:
        found = getattr(importlib.import_module(module), function)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f"cannot load the exit model {name!r}: {exc}") from None
    if not callable(found):
        raise ValueError(f"the exit model {name!r} is not a function")
    return found


def trail(side, entry, bars_after, exit_minute, final, step):
    """One signal's modelled return through its session, for the session replay, given where and how it ended.

    Marks fall on every `step` minutes of the day. Before the exit, a mark holds the open position valued at the last
    minute close before the mark. The last value is `final`, the modelled return, at the first mark at or after the
    exit. It reads only bars and the exit, so it serves every exit model.

    Returns [index of the first mark (mark minute // step), [return in basis points at each mark]], or None when no
    bar exists up to the exit.
    """
    if exit_minute is None or final is None or entry is None or entry <= 0:
        return None
    bars = [b for b in bars_after if b[0] <= exit_minute]
    if not bars:
        return None
    sign = -1.0 if side == "short" else 1.0
    first = bars[0][0] // step + 1                      # the first mark after the first bar's minute has started
    out, i, value, k = [], 0, 0, first
    while k * step <= exit_minute:
        while i < len(bars) and bars[i][0] < k * step:
            value = round(sign * (bars[i][3] - entry) / entry * 10000)
            i += 1
        out.append(value)
        k += 1
    out.append(final)
    return [first, out]


def path(side, entry, bars_after, stop, target, end, step, model="fixed"):
    """trail() for one exit of a built-in or named exit model: [first mark, [basis points at each mark]] or None."""
    returns, minutes = exit_model(model)(side, entry, bars_after, [stop], [target], [end])
    return trail(side, entry, bars_after, minutes[0], returns[0], step)


def after_tax(gross, fees, tax_rate):
    """Gross result, less tax on a gain, less fees. A loss earns no tax credit here: the test is meant to be hard to pass."""
    return gross - max(gross, 0.0) * tax_rate - fees
