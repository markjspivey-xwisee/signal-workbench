"""What-if in Python: the same rules the page applies in the browser, for scripts, agents and proposals.

`data` is what dataset.collect() returned. `values` maps a condition id (a slider's name) to a proposed threshold.
"""
from __future__ import annotations

import math

from . import stats
from .config import Config, ConfigError, Strategy, clock, parse_clock


def measure(row, column):
    if column == "price":
        return row.get("px")
    if column == "time":                    # the signal's time of day: minutes after midnight of its session
        return row.get("m")
    return (row.get("v") or {}).get(column)


def outcome(st: Strategy, row, values=None, hold=True):
    """What a signal becomes under `values`. See "What-if, exactly" in docs/data-contract.md.

    With `hold`, a rule none of whose thresholds is changed repeats the log instead of re-testing, so with no changes
    the answer is the logged outcome."""
    values = values or {}
    logged = row["o"]

    def held(rule):
        return hold and all(values.get(c.id, c.value) == c.value for c in rule.conditions)

    def test(rule):
        if logged == rule.key and all(measure(row, c.column) is None for c in rule.conditions):
            return False                    # stopped by this rule with no figure to test: it stays stopped
        return rule.passes(lambda column: measure(row, column), values)

    for rule in st.rules:
        if held(rule):
            if logged == rule.key:
                return rule.key
        elif not test(rule):
            return rule.key
    if logged == "taken":
        return "taken"
    if row.get("lk") or logged not in st.governed:
        return logged
    for rule in st.rules:                   # it never reached the held rules: test those at their configured values
        if rule.key != logged and held(rule) and not test(rule):
            return rule.key
    return row.get("ic", "taken")


def exit_index(st: Strategy, exit=None):
    """The position in a signal's grid of results of the exit {"stop_pct", "target_pct", "time"}; None = as configured.
    A key left out keeps the configured value; null means no stop / no target."""
    if not exit:
        return st.live_index
    unknown = set(exit) - {"stop_pct", "target_pct", "time"}
    if unknown:
        raise ConfigError(f"exit: unknown key(s) {', '.join(sorted(unknown))}; use stop_pct, target_pct, time")
    stop = exit.get("stop_pct", st.exit.stop_pct)
    target = exit.get("target_pct", st.exit.target_pct)
    time = parse_clock(exit["time"], "exit time") if "time" in exit else st.exit.time
    for name, value, grid in (("stop_pct", stop, st.stops), ("target_pct", target, st.targets), ("time", time, st.times)):
        if value not in grid:
            shown = ", ".join(clock(v) if name == "time" else "null" if v is None else f"{v:g}" for v in grid)
            raise ConfigError(f"exit {name} is not in the strategy's exit grid; choose one of: {shown}" + (" (null means none)" if None in grid else ""))
    return (st.stops.index(stop) * len(st.targets) + st.targets.index(target)) * len(st.times) + st.times.index(time)


def dollars(config: Config, st: Strategy, row, index=None):
    """(gross after the spread, fee) of one signal under an exit, in dollars; None when it has no modelled result."""
    g = row["gx"][st.live_index if index is None else index] if "gx" in row else None
    if g is None:
        return None
    size = st.notional * row.get("w", 1)
    spread = measure(row, config.spread_column)
    fee = measure(row, config.fee_column)
    return ((g / 10000 - (st.default_spread_pct if spread is None else spread) / 100) * size,
            (st.default_fee_pct if fee is None else fee) / 100 * size)


def sums(config: Config, st: Strategy, rows, index=None):
    """(gross, fees, how many have a modelled result), unrounded."""
    gross = fees = 0.0
    modelled = 0
    for row in rows:
        one = dollars(config, st, row, index)
        if one is not None:
            gross += one[0]
            fees += one[1]
            modelled += 1
    return gross, fees, modelled


def total(config: Config, st: Strategy, rows, index=None):
    """Signals, how many have a modelled result, and the gross, fees, net and after-tax dollars of those."""
    gross, fees, modelled = sums(config, st, rows, index)
    return dict(signals=len(rows), modelled=modelled, gross=round(gross, 2), fees=round(fees, 2), net=round(gross - fees, 2),
                after_tax=round(gross - max(gross, 0.0) * config.tax_rate - fees, 2))


def paired(config: Config, st: Strategy, was, now, index, days):
    """One (gross as logged, fees as logged, gross what-if, fees what-if) per session: what stats.verdict() reads."""
    out = []
    for day in days:
        a, b = sums(config, st, [r for r in was if r["d"] == day]), sums(config, st, [r for r in now if r["d"] == day], index)
        out.append((a[0], a[1], b[0], b[1]))
    return out


def check_values(st: Strategy, values):
    """Thresholds an agent or script sent, as {condition id: float}. Raises ConfigError naming what is wrong."""
    known = {c.id: c for rule in st.rules for c in rule.conditions}
    out = {}
    for key, value in (values or {}).items():
        c = known.get(key)
        if c is None:
            raise ConfigError(f"strategy {st.name!r} has no threshold {key!r}; it has: {', '.join(known) or 'none'}")
        if c.column == "time" and isinstance(value, str):
            value = parse_clock(value, f"threshold {key!r}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            raise ConfigError(f"threshold {key!r}: expected a number, got {value!r}")
        if not c.min <= value <= c.max:
            raise ConfigError(f"threshold {key!r}: {value} is outside the range the strategy allows, {c.min} to {c.max}")
        out[key] = float(value)
    return out


def warnings(config: Config, st: Strategy, logged, taken, index):
    """What a what-if total hides, in plain sentences. `logged` are the signals taken as logged, `taken` those taken in
    the what-if, `index` the exit they are scored under.

    Two things make a total look better than it is: signals an exit cannot apply to drop out of it, and signals a
    rule stopped before anyone quoted them carry no spread or fee, so they are charged the default."""
    out = []
    left = [r for r in taken if "gx" in r and r["gx"][index] is None and r["gx"][st.live_index] is not None]
    if left:
        was = total(config, st, left)
        out.append(f"{len(left)} of the {len(taken)} signals taken in the what-if have no result under this exit: they came at or after its "
                   f"closing time, or no bar followed them before it. They are left out of the proposed total, not counted as zero. Under the "
                   f"configured exit those {len(left)} net {was['net']:+,.2f}, so compare like with like before believing the difference.")
    before = {id(r) for r in logged}
    new = [r for r in taken if id(r) not in before and "gx" in r and r["gx"][index] is not None]
    for column, word, default in ((config.spread_column, "spread", st.default_spread_pct), (config.fee_column, "fee", st.default_fee_pct)):
        bare = [r for r in new if measure(r, column) is None]
        if bare:
            out.append(f"{len(bare)} of the {len(new)} newly taken signals carry no {word} figure ({column}), so each is charged the default, "
                       f"{default:g}%. A signal a rule stopped early was often never quoted: its result here may be before its real {word}.")
    return out


def sweep(lo, hi, step, current, points=9):
    """The values a setting is tried at: `points` of them spread evenly over its range, on its step, and the value it
    has now. The page uses the same arithmetic, so both try exactly the same numbers."""
    out = {current}
    for i in range(points):
        k = math.floor((hi - lo) * i / (points - 1) / step + 0.5)
        out.add(math.floor((lo + k * step) * 1e6 + 0.5) / 1e6)
    return sorted(v for v in out if lo - 1e-9 <= v <= hi + 1e-9)


def sensitivity(config: Config, data, strategy, values=None, exit=None, first=None, last=None):
    """Which setting moves the after-tax total most. Each threshold is swept over its range, and each part of the exit
    over the exit grid, one at a time, with every other setting where `values` and `exit` put it (as configured when
    left out). Ranked by how far the total moves. The best value of each comes with its real-or-noise verdict
    against the log: a best value was picked after the fact, and most of them are noise."""
    st = config.strategy(strategy)
    if st is None:
        raise ConfigError(f"no strategy named {strategy!r}; there are: {', '.join(s.name for s in config.strategies)}")
    base = {c.id: c.value for r in st.rules for c in r.conditions}
    base.update(check_values(st, values))
    index = exit_index(st, exit)
    si = config.strategies.index(st)
    rows = [r for r in data["rows"] if r["s"] == si and not r.get("hb") and (first is None or r["d"] >= first) and (last is None or r["d"] <= last)]
    days = sorted({r["d"] for r in rows})
    was = [r for r in rows if r["o"] == "taken"]
    logged = sums(config, st, was)
    nt, nx = len(st.targets), len(st.times)
    parts = [index // (nt * nx), index // nx % nt, index % nx]

    def score(vals, ix):
        now = [r for r in rows if outcome(st, r, vals) == "taken"]
        gross, fees, modelled = sums(config, st, now, ix)
        return now, stats.after_tax(gross, fees, config.tax_rate), modelled

    settings = []                                             # every setting scored: what the agent server counts as tried

    def entry(setting, kind, label, unit, configured, current, tried):
        """`tried`: [(value as shown, vals, exit index)]."""
        points, best = [], None
        for shown, vals, ix in tried:
            settings.append((vals, ix))
            now, after, modelled = score(vals, ix)
            points.append(dict(value=shown, after_tax=round(after, 2), taken=len(now), modelled=modelled))
            if modelled and (best is None or after > best[1]):
                best = (shown, after, now, ix)
        scored = [p["after_tax"] for p in points if p["modelled"]]
        out = dict(setting=setting, kind=kind, label=label, unit=unit, configured=configured, current=current,
                   moves=round(max(scored) - min(scored), 2) if scored else 0.0, points=points)
        if best is not None:
            v, _ = stats.verdict(paired(config, st, was, best[2], best[3], days), config.tax_rate)
            out.update(best=best[0], best_after_tax=round(best[1], 2), verdict=v["verdict"], interval_95=v["interval_95"],
                       effective_breadth=v["effective_breadth"], sentence=v["sentence"])
        return out

    ranking = []
    for rule in st.rules:
        for c in rule.conditions:
            label = c.label if len(rule.conditions) == 1 else f"{rule.label}: {c.label}"
            ranking.append(entry(c.id, "threshold", label, c.unit, c.value, base[c.id],
                                 [(v, {**base, c.id: v}, index) for v in sweep(c.min, c.max, c.step, base[c.id])]))
    for n, (name, label, grid) in enumerate((("exit.stop_pct", "Stop", st.stops), ("exit.target_pct", "Target", st.targets), ("exit.time", "Close at", st.times))):
        if len(grid) > 1:
            show = (lambda v: clock(v)) if n == 2 else (lambda v: v)
            live = (st.exit.stop_pct, st.exit.target_pct, st.exit.time)[n]
            tried = []
            for i, v in enumerate(grid):
                p = parts[:n] + [i] + parts[n + 1:]
                tried.append((show(v), base, (p[0] * nt + p[1]) * nx + p[2]))
            ranking.append(entry(name, "exit", label, "clock" if n == 2 else "%", show(live), show(grid[parts[n]]), tried))
    ranking.sort(key=lambda e: -e["moves"])
    return dict(strategy=st.name, sessions_scored=len(days), first=days[0] if days else None, last=days[-1] if days else None,
                as_logged_after_tax=round(stats.after_tax(logged[0], logged[1], config.tax_rate), 2), ranking=ranking, settings=settings,
                reading="`moves` is how far the after-tax total travels as that one setting is swept over its range, every other setting held. `best` is the "
                        "value with the highest total, and `verdict` is the real-or-noise verdict of that value against the log. A best value was picked after "
                        "the fact: with several settings tried, some look good by luck. A model on minute bars, not an account.")


def evaluate(config: Config, data, strategy, values=None, exit=None, first=None, last=None, hold=True, by_session=True, held_back="leave_out"):
    """Score a set of threshold changes (and optionally another exit) against the log.

    Returns the as-logged and proposed totals, how many signals change, and the result session by session.
    Sessions held back by [model] hold_back are left out. `held_back="only"` scores those alone and "include" scores
    every session; both need `data` collected with reveal=True, and are for the one-time scoring of a proposal and
    for the forward ledger, never for a what-if."""
    st = config.strategy(strategy)
    if st is None:
        raise ConfigError(f"no strategy named {strategy!r}; there are: {', '.join(s.name for s in config.strategies)}")
    values = check_values(st, values)
    index = exit_index(st, exit)
    si = config.strategies.index(st)
    if held_back not in ("leave_out", "only", "include"):
        raise ValueError("held_back must be leave_out, only or include")
    if held_back != "leave_out" and not data["meta"].get("revealed", True):
        raise ValueError("the held-back sessions can only be scored on data collected with reveal=True")
    rows = [r for r in data["rows"] if r["s"] == si and (first is None or r["d"] >= first) and (last is None or r["d"] <= last)
            and (held_back == "include" or bool(r.get("hb")) == (held_back == "only"))]
    kept_back = sorted({r["d"] for r in data["rows"] if r.get("hb")}) if held_back == "leave_out" else []
    after = [(r, outcome(st, r, values, hold)) for r in rows]
    was = [r for r in rows if r["o"] == "taken"]
    now = [r for r, o in after if o == "taken"]
    days = sorted({r["d"] for r in rows})
    pairs = paired(config, st, was, now, index, days)
    sessions = [dict(session=day, as_logged_net=round(p[0] - p[1], 2), proposed_net=round(p[2] - p[3], 2)) for day, p in zip(days, pairs)]
    real_or_noise, _ = stats.verdict(pairs, config.tax_rate)
    warn = warnings(config, st, was, now, index)
    moved = {}
    for r, o in after:
        if o != r["o"]:
            key = f"{r['o']} -> {o}"
            moved[key] = moved.get(key, 0) + 1
    was_total, now_total = total(config, st, was), total(config, st, now, index)
    for totals, nets in ((was_total, [p[0] - p[1] for p in pairs]), (now_total, [p[2] - p[3] for p in pairs])):
        totals.update({k: v if v is None or k == "tail_sessions" else round(v, 2) for k, v in stats.risk(nets).items()})
    extra = {}
    if config.account is not None:
        from . import account                                 # here, not at the top: account.py reads this module
        extra["account"] = account.report(config, data, st, now, index, first, last, held_back)
    return dict(strategy=st.name, values=values, exit_index=index, exit=dict(stop_pct=st.stops[index // (len(st.targets) * len(st.times))],
                                                           target_pct=st.targets[index // len(st.times) % len(st.targets)], time=clock(st.times[index % len(st.times)])),
                sessions_scored=len(sessions), first=sessions[0]["session"] if sessions else None, last=sessions[-1]["session"] if sessions else None,
                as_logged=was_total, proposed=now_total,
                newly_taken=sum(1 for r, o in after if o == "taken" and r["o"] != "taken"),
                newly_stopped=sum(1 for r, o in after if o != "taken" and r["o"] == "taken"), changed=moved,
                sessions_better=sum(1 for s in sessions if s["proposed_net"] > s["as_logged_net"] + 0.005),
                sessions_worse=sum(1 for s in sessions if s["proposed_net"] < s["as_logged_net"] - 0.005), real_or_noise=real_or_noise,
                **({"by_session": sessions} if by_session else {}),
                **({"warnings": warn} if warn else {}), **extra,
                **({"held_back": dict(sessions=len(kept_back), first=kept_back[0], last=kept_back[-1], note="These sessions are kept out of every what-if. They are "
                                      "scored once, separately, when a change is proposed, and that score goes to the person deciding.")} if kept_back else {}),
                after_tax_rule=f"after_tax = gross, less {config.tax_rate:.0%} of a positive gross, less fees. gross is after the spread; net = gross less fees.",
                risk_rule="From the net result of each session: max_drawdown is the largest fall of the running total from an earlier high; cvar_95 is the "
                          "average of the worst twentieth of the sessions (tail_sessions of them, at least one).",
                caution="Scored on the same sessions the change was chosen from. This is a model on minute bars, not an account.")
