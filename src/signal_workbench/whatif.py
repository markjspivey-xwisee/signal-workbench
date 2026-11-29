"""What-if in Python: the same rules the page applies in the browser, for scripts, agents and proposals.

`data` is what dataset.collect() returned. `values` maps a condition id (a slider's name) to a proposed threshold.
"""
from __future__ import annotations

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


def total(config: Config, st: Strategy, rows, index=None):
    """Signals, how many have a modelled result, and the gross, fees, net and after-tax dollars of those."""
    index = st.live_index if index is None else index
    gross = fees = 0.0
    modelled = 0
    for row in rows:
        g = row["gx"][index] if "gx" in row else None
        if g is None:
            continue
        size = st.notional * row.get("w", 1)
        spread = measure(row, config.spread_column)
        fee = measure(row, config.fee_column)
        gross += (g / 10000 - (st.default_spread_pct if spread is None else spread) / 100) * size
        fees += (st.default_fee_pct if fee is None else fee) / 100 * size
        modelled += 1
    return dict(signals=len(rows), modelled=modelled, gross=round(gross, 2), fees=round(fees, 2), net=round(gross - fees, 2),
                after_tax=round(gross - max(gross, 0.0) * config.tax_rate - fees, 2))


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


def evaluate(config: Config, data, strategy, values=None, exit=None, first=None, last=None, hold=True, by_session=True):
    """Score a set of threshold changes (and optionally another exit) against the log.

    Returns the as-logged and proposed totals, how many signals change, and the result session by session."""
    st = config.strategy(strategy)
    if st is None:
        raise ConfigError(f"no strategy named {strategy!r}; there are: {', '.join(s.name for s in config.strategies)}")
    values = check_values(st, values)
    index = exit_index(st, exit)
    si = config.strategies.index(st)
    rows = [r for r in data["rows"] if r["s"] == si and (first is None or r["d"] >= first) and (last is None or r["d"] <= last)]
    after = [(r, outcome(st, r, values, hold)) for r in rows]
    was = [r for r in rows if r["o"] == "taken"]
    now = [r for r, o in after if o == "taken"]
    sessions = []
    for day in sorted({r["d"] for r in rows}):
        a, b = total(config, st, [r for r in was if r["d"] == day]), total(config, st, [r for r in now if r["d"] == day], index)
        sessions.append(dict(session=day, as_logged_net=a["net"], proposed_net=b["net"]))
    moved = {}
    for r, o in after:
        if o != r["o"]:
            key = f"{r['o']} -> {o}"
            moved[key] = moved.get(key, 0) + 1
    return dict(strategy=st.name, values=values, exit=dict(stop_pct=st.stops[index // (len(st.targets) * len(st.times))],
                                                           target_pct=st.targets[index // len(st.times) % len(st.targets)], time=clock(st.times[index % len(st.times)])),
                sessions_scored=len(sessions), first=sessions[0]["session"] if sessions else None, last=sessions[-1]["session"] if sessions else None,
                as_logged=total(config, st, was), proposed=total(config, st, now, index),
                newly_taken=sum(1 for r, o in after if o == "taken" and r["o"] != "taken"),
                newly_stopped=sum(1 for r, o in after if o != "taken" and r["o"] == "taken"), changed=moved,
                sessions_better=sum(1 for s in sessions if s["proposed_net"] > s["as_logged_net"] + 0.005),
                sessions_worse=sum(1 for s in sessions if s["proposed_net"] < s["as_logged_net"] - 0.005), **({"by_session": sessions} if by_session else {}),
                after_tax_rule=f"after_tax = gross, less {config.tax_rate:.0%} of a positive gross, less fees. gross is after the spread; net = gross less fees.",
                caution="Scored on the same sessions the change was chosen from. This is a model on minute bars, not an account.")
