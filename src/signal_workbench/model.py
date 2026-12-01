"""Modelled exits over minute bars, and the after-cost score.

One rule, stated once: a position is entered at the signal's price. On each later minute the stop is checked before
the target, so a minute that touched both counts as the stop. With neither, the position is closed at the last
minute close before the time exit. Minute bars cannot say which came first inside a minute; this choice is the
conservative one.
"""
from __future__ import annotations


def grid_returns(side, entry, bars_after, stops, targets, ends):
    """The return of one signal under every stop x target x time-exit combination: grid_exits() without the minutes."""
    return grid_exits(side, entry, bars_after, stops, targets, ends)[0]


def grid_exits(side, entry, bars_after, stops, targets, ends):
    """The return of one signal under every stop x target x time-exit combination, in that nesting order, and the
    minute at which each of those exits happened.

    side         "short" or "long"
    entry        entry price
    bars_after   [(minute, high, low, close), ...] strictly after the signal's minute, in time order
    stops        percentages against the position, None = no stop
    targets      percentages in favour of the position, None = no target
    ends         for each time exit, the last bar minute that still counts (the minute before the exit time)

    Returns two flat lists: returns in basis points (1 = 0.01%), and the minute of the bar the position was closed
    in. Both hold None where no bar exists before that time exit.
    """
    if side not in ("short", "long"):
        raise ValueError("side must be 'short' or 'long'")
    if entry is None or entry <= 0:
        return [None] * (len(stops) * len(targets) * len(ends)), [None] * (len(stops) * len(targets) * len(ends))
    short = side == "short"
    stop_px = [None if s is None else entry * (1 + s / 100 if short else 1 - s / 100) for s in stops]
    target_px = [None if t is None else entry * (1 - t / 100 if short else 1 + t / 100) for t in targets]
    hit_s, hit_t = [None] * len(stops), [None] * len(targets)
    for i, (_minute, high, low, _close) in enumerate(bars_after):
        for a, px in enumerate(stop_px):
            if px is not None and hit_s[a] is None and (high >= px if short else low <= px):
                hit_s[a] = i
        for a, px in enumerate(target_px):
            if px is not None and hit_t[a] is None and (low <= px if short else high >= px):
                hit_t[a] = i
    counts = [sum(1 for b in bars_after if b[0] <= end) for end in ends]
    sign = -1.0 if short else 1.0
    out, minutes = [], []
    for a in range(len(stops)):
        for b in range(len(targets)):
            for n in counts:
                if not n:
                    out.append(None)
                    minutes.append(None)
                    continue
                si = hit_s[a] if hit_s[a] is not None and hit_s[a] < n else None
                ti = hit_t[b] if hit_t[b] is not None and hit_t[b] < n else None
                if si is not None and (ti is None or si <= ti):
                    px, at = stop_px[a], si
                elif ti is not None:
                    px, at = target_px[b], ti
                else:
                    px, at = bars_after[n - 1][3], n - 1
                out.append(round(sign * (px - entry) / entry * 10000))
                minutes.append(bars_after[at][0])
    return out, minutes


def path(side, entry, bars_after, stop, target, end, step):
    """One signal's modelled return through its session under ONE exit, for the session replay.

    Marks fall on every `step` minutes of the day. Before the exit, a mark holds the open position valued at the last
    minute close before the mark. The last value is the final modelled return, at the first mark at or after the exit.

    Returns [index of the first mark (mark minute // step), [return in basis points at each mark]], or None when no
    bar exists before `end`.
    """
    short = side == "short"
    if side not in ("short", "long"):
        raise ValueError("side must be 'short' or 'long'")
    if entry is None or entry <= 0:
        return None
    bars = [b for b in bars_after if b[0] <= end]
    if not bars:
        return None
    sign = -1.0 if short else 1.0

    def bps(px):
        return round(sign * (px - entry) / entry * 10000)
    stop_px = None if stop is None else entry * (1 + stop / 100 if short else 1 - stop / 100)
    target_px = None if target is None else entry * (1 - target / 100 if short else 1 + target / 100)
    exit_minute, final = bars[-1][0], bps(bars[-1][3])
    for minute, high, low, _close in bars:              # the stop is checked before the target, as in grid_returns
        if stop_px is not None and (high >= stop_px if short else low <= stop_px):
            exit_minute, final = minute, bps(stop_px)
            break
        if target_px is not None and (low <= target_px if short else high >= target_px):
            exit_minute, final = minute, bps(target_px)
            break
    first = bars[0][0] // step + 1                      # the first mark after the first bar's minute has started
    out, i, value, k = [], 0, 0, first
    while k * step <= exit_minute:
        while i < len(bars) and bars[i][0] < k * step:
            value = bps(bars[i][3])
            i += 1
        out.append(value)
        k += 1
    out.append(final)
    return [first, out]


def after_tax(gross, fees, tax_rate):
    """Gross result, less tax on a gain, less fees. A loss earns no tax credit here: the test is meant to be hard to pass."""
    return gross - max(gross, 0.0) * tax_rate - fees
