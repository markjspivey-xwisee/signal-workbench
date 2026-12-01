"""Account-level limits, replayed in time order.

A what-if scores each signal by itself. A real account does not work that way: a daily loss limit stops the day, a cap
on open positions turns the next signal away, and which signals those are depends on the order things happened in.
So the taken signals of every strategy are replayed here as one account, session by session, minute by minute.

    daily_loss      once the session's realised result is this far down, no new position is opened that session.
                    Positions already open run to their own exit.
    max_positions   a signal is turned away while this many positions are open. Signals that share a `position`
                    are legs of one position and count once.
    max_gross       a signal is turned away when its notional would take the open notional above this.

Within one minute, entries are handled before exits: the conservative order for the two caps. A signal with no
modelled result cannot be placed in time and is left out of the replay.

Nothing here sizes, places or changes an order. It only says what the limits would have done to a modelled past.
"""
from __future__ import annotations

from . import stats
from .config import Config
from .whatif import dollars

REASONS = ("daily_loss", "max_positions", "max_gross")


def replay(config: Config, taken, index_of=None):
    """`taken`: the rows taken, of any strategies. `index_of(row)` gives the exit a row is scored under (default: its
    strategy's configured exit). Returns (kept, skipped, halts): the rows the account would have taken, the rows
    turned away as {reason: [rows]}, and the sessions the daily loss limit stopped as [(session, minute)]."""
    limits = config.account
    kept, skipped, halts = [], {r: [] for r in REASONS}, []
    by_day = {}
    for row in taken:
        st = config.strategies[row["s"]]
        index = st.live_index if index_of is None else index_of(row)
        one = dollars(config, st, row, index)
        if one is None:
            continue
        by_day.setdefault(row["d"], []).append((row, one[0] - one[1], st.notional * row.get("w", 1), row["xm"][index]))
    for day in sorted(by_day):
        events = []
        for n, (row, net, notional, out_minute) in enumerate(by_day[day]):
            events.append((row["m"], 0, n))
            events.append((out_minute, 1, n))
        events.sort()
        realised, halted, gross, open_now, legs = 0.0, False, 0.0, {}, set()
        for minute, leaving, n in events:
            row, net, notional, _ = by_day[day][n]
            key = row.get("pos", row["id"])
            if leaving:
                if n in legs:
                    legs.discard(n)
                    realised += net
                    gross -= notional
                    open_now[key] -= 1
                    if not open_now[key]:
                        del open_now[key]
                    if limits.daily_loss is not None and not halted and realised <= -limits.daily_loss:
                        halted = True
                        halts.append((day, minute))
                continue
            if halted:
                reason = "daily_loss"
            elif limits.max_positions is not None and key not in open_now and len(open_now) >= limits.max_positions:
                reason = "max_positions"
            elif limits.max_gross is not None and gross + notional > limits.max_gross + 1e-9:
                reason = "max_gross"
            else:
                legs.add(n)
                kept.append(row)
                gross += notional
                open_now[key] = open_now.get(key, 0) + 1
                continue
            skipped[reason].append(row)
    return kept, skipped, halts


def compare(config: Config, taken, index_of=None):
    """What the account limits would have forgone or saved over `taken`: the total without them, with them, and the
    signals each limit turned away with what those would have made."""
    def money(rows):
        gross = fees = 0.0
        n = 0
        for row in rows:
            st = config.strategies[row["s"]]
            one = dollars(config, st, row, st.live_index if index_of is None else index_of(row))
            if one is not None:
                gross += one[0]
                fees += one[1]
                n += 1
        return gross, fees, n

    kept, skipped, halts = replay(config, taken, index_of)
    everything, with_limits = money(taken), money(kept)
    without = stats.after_tax(everything[0], everything[1], config.tax_rate)
    within = stats.after_tax(with_limits[0], with_limits[1], config.tax_rate)
    turned = {}
    for reason in REASONS:
        gross, fees, n = money(skipped[reason])
        if n:
            turned[reason] = dict(signals=n, net=round(gross - fees, 2))
    difference = round(within - without, 2)
    return dict(signals=everything[2], kept=with_limits[2], after_tax_without_limits=round(without, 2), after_tax_with_limits=round(within, 2),
                difference=difference, turned_away=turned, sessions_stopped_by_daily_loss=len(halts),
                reading="the limits change nothing here" if not sum(v["signals"] for v in turned.values()) else
                f"the limits would have {'saved' if difference > 0 else 'forgone'} {abs(difference):,.2f} after tax")


def limits(config: Config):
    a = config.account
    return dict(daily_loss=a.daily_loss, max_positions=a.max_positions, max_gross=a.max_gross)


def report(config: Config, data, strategy=None, now=None, index=None, first=None, last=None, held_back="leave_out"):
    """The account over every strategy, as logged, and (when `strategy` and `now` are given) with that strategy's
    taken signals replaced by `now`, scored under exit `index`. Other strategies stay as logged."""
    scope = [r for r in data["rows"] if (first is None or r["d"] >= first) and (last is None or r["d"] <= last)
             and (held_back == "include" or bool(r.get("hb")) == (held_back == "only"))]
    logged = [r for r in scope if r["o"] == "taken"]
    out = dict(limits=limits(config), as_logged=compare(config, logged),
               note="One account over every strategy, replayed in time order. The totals elsewhere do not apply these limits. A model, not an account statement.")
    if strategy is not None:
        si = config.strategies.index(strategy)
        mine = {id(r) for r in now}
        mixed = [r for r in scope if (id(r) in mine if r["s"] == si else r["o"] == "taken")]
        out["proposed"] = compare(config, mixed, lambda row: index if row["s"] == si else config.strategies[row["s"]].live_index)
    return out
