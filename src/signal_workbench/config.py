"""The workbench configuration: one TOML file that declares the sources, the strategies, their rules and exits.

Nothing here knows about any broker, data vendor or trading framework.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import tomllib
import zoneinfo
from dataclasses import dataclass, field, replace
from pathlib import Path
from zoneinfo import ZoneInfo

OPS = ("<=", ">=", "<", ">")
SIDES = ("short", "long")


class ConfigError(ValueError):
    """A problem in the configuration file, worded for the person who wrote it."""


from . import formula as formula_mod                         # noqa: E402  after ConfigError, which formula.py words its errors with


def parse_clock(value, where):
    try:
        hour, minute = str(value).split(":")
        hour, minute = int(hour), int(minute)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
        return hour * 60 + minute
    except ValueError:
        raise ConfigError(f"{where}: expected a time like \"15:55\", got {value!r}") from None


def clock(minute):
    minute = int(minute) % 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


def session_minute(minute, rollover):
    """A clock time as a minute of the session. With a rollover, the evening belongs to the next session date and its
    minutes are negative, exactly as Config.session() counts them: 22:00 under a 21:00 rollover is -120."""
    return minute - 1440 if rollover is not None and minute >= rollover else minute


@dataclass(frozen=True)
class Condition:
    """One threshold: `column` (a numeric column of the signal table, "price", or "time" for the signal's time of day
    in minutes after midnight of its session) compared with `value`. With a `formula`, the number compared is worked
    out from several columns (formula.py) and `column` holds the formula's text.
    `id` is the name of its slider: the rule's key, or "<rule key>.<condition key>" in a rule with several."""
    id: str
    label: str
    column: str
    op: str
    value: float
    min: float
    max: float
    step: float
    missing: str = "pass"        # what a signal with no value in the column does: "pass" or "fail"
    unit: str = ""
    group: int = 1
    formula: tuple | None = None

    def read(self, measure_of):
        """The number this condition tests for one signal: `measure_of(column)` gives a signal's number or None."""
        return measure_of(self.column) if self.formula is None else formula_mod.value(self.formula, measure_of)

    def passes(self, measure, value=None):
        value = self.value if value is None else value
        if measure is None:
            return self.missing == "pass"
        return {"<=": measure <= value, ">=": measure >= value, "<": measure < value, ">": measure > value}[self.op]


@dataclass(frozen=True)
class Rule:
    """What a signal must pass to be taken. A rule holds one condition or several. Conditions that share a `group`
    must all pass; the rule passes when any one group passes. So "A and B" is two conditions in one group, and
    "(A and B) or C" puts C in a group of its own.

    `always`: the system that wrote the log never applied this rule, so no signal carries its key and there is no
    logged decision to keep. A what-if tests every signal against it, wherever its slider stands. A rule that an
    approved proposal added is one of these."""
    key: str
    label: str
    conditions: tuple
    always: bool = False

    def passes(self, measure_of, values=None):
        """`measure_of(column)` gives the signal's number or None. `values` may override thresholds by condition id."""
        values = values or {}
        groups = {}
        for c in self.conditions:
            groups[c.group] = groups.get(c.group, True) and c.passes(c.read(measure_of), values.get(c.id))
        return any(groups.values())


@dataclass(frozen=True)
class Exit:
    """Percentages are distances from the entry price: `stop_pct` against the position, `target_pct` in its favour.
    None means no stop / no target. `time` is where the position is closed whatever the price does: the minute of
    the session day for a strategy that closes by the clock, the minutes held for one that closes after a hold."""
    stop_pct: float | None
    target_pct: float | None
    time: float


@dataclass(frozen=True)
class Strategy:
    name: str
    side: str
    notional: float
    exit: Exit
    stops: tuple
    targets: tuple
    times: tuple
    rules: tuple
    default_fee_pct: float
    default_spread_pct: float
    exit_model: str = "fixed"     # "fixed", "trailing", or "module:function" of your own: see model.py
    time_kind: str = "clock"      # "clock": `times` are minutes of the session day; "hold": minutes after the signal
    latest: int | None = None     # with "hold": a clock time no position is held past, as a session minute
    rollover: int | None = None   # the workbench's session rollover, so clock times are read the same way everywhere

    def ends(self, minute):
        """For each value of the time axis, the last bar minute that still counts for a signal fired at `minute`."""
        if self.time_kind == "hold":
            cap = 10 ** 9 if self.latest is None else self.latest - 1
            return [min(minute + int(h) - 1, cap) for h in self.times]
        return [int(t) - 1 for t in self.times]

    def time_text(self, value):
        """A value of the time axis as shown and as written in a proposal: "15:55", or 45 for a hold."""
        return value if self.time_kind == "hold" else clock(value)

    def time_value(self, given, where):
        """The reverse: what a person or an agent wrote, as a value of the time axis."""
        if self.time_kind == "hold":
            if isinstance(given, bool) or not isinstance(given, (int, float)) or given != int(given) or given < 1:
                raise ConfigError(f"{where}: expected a whole number of minutes held, got {given!r}")
            return float(given)
        return float(session_minute(parse_clock(given, where), self.rollover))

    def exit_dict(self, index=None):
        """The exit at a position of the grid (default: the configured one) as {"stop_pct", "target_pct"} and "time"
        or "hold_minutes": the form proposals, tools and approved.json use."""
        index = self.live_index if index is None else index
        nt, nx = len(self.targets), len(self.times)
        return {"stop_pct": self.stops[index // (nt * nx)], "target_pct": self.targets[index // nx % nt],
                "hold_minutes" if self.time_kind == "hold" else "time": self.time_text(self.times[index % nx])}

    def exit_from(self, given):
        """An Exit from such a dict. A key left out keeps the configured value; None means no stop / no target."""
        unknown = set(given) - {"stop_pct", "target_pct", "time", "hold_minutes"}
        if unknown:
            raise ConfigError(f"exit: unknown key(s) {', '.join(sorted(unknown))}; use stop_pct, target_pct, and "
                              + ("hold_minutes" if self.time_kind == "hold" else "time"))
        key = "hold_minutes" if self.time_kind == "hold" else "time"
        other = "time" if key == "hold_minutes" else "hold_minutes"
        if other in given:
            raise ConfigError(f"exit: strategy {self.name!r} closes " + ("after a hold: give hold_minutes, not time" if key == "hold_minutes" else "by the clock: give time, not hold_minutes"))
        return Exit(given.get("stop_pct", self.exit.stop_pct), given.get("target_pct", self.exit.target_pct),
                    self.time_value(given[key], f"exit {key}") if key in given else self.exit.time)

    @property
    def live_index(self):
        return ((self.stops.index(self.exit.stop_pct) * len(self.targets) + self.targets.index(self.exit.target_pct))
                * len(self.times) + self.times.index(self.exit.time))

    @property
    def governed(self):
        """Outcomes the rules explain. A signal stopped for one of these can be let through by moving a slider."""
        return frozenset(r.key for r in self.rules)


@dataclass(frozen=True)
class Account:
    """Limits of the whole account, across strategies. None switches a limit off. See account.py."""
    daily_loss: float | None       # once a session's realised result is this far down, no new position that session
    max_positions: int | None      # at most this many positions open at once
    max_gross: float | None        # at most this much notional open at once


@dataclass(frozen=True)
class Source:
    adapter: str
    path: str | None
    options: dict


@dataclass(frozen=True)
class Config:
    title: str
    timezone: ZoneInfo
    rollover: int | None          # minute of the day from which a timestamp belongs to the NEXT session date
    notional: float
    tax_rate: float
    fee_column: str
    spread_column: str
    price_check: float            # a signal price further than this factor from what traded is not modelled; 0 = off
    replay_step: int              # minutes between the marks of the session replay
    signals: Source
    bars: Source | None
    trades: Source | None
    strategies: tuple
    base_dir: Path = field(default_factory=Path.cwd)
    proposals: str = "proposals"  # folder where proposals are kept, and approved.json with the ones a person approved
    cache: str | None = ".workbench-cache"   # folder where minute bars already read are kept; None = keep nothing
    applied: tuple = ()           # what was read from approved.json, as sentences for the build log
    account: Account | None = None
    chart: str = "all"            # minute bars kept on the page for the trade chart: "all" signals, "taken" only, or "none"
    chart_max_bars: int = 400_000  # and at most this many of them: taken signals first, the latest sessions first
    hold_back: int = 0            # the last N sessions are kept out of every what-if and scored once, when a change is proposed

    def strategy(self, name):
        """By name: exactly, else ignoring case when that picks out one strategy."""
        for s in self.strategies:
            if s.name == name:
                return s
        loose = [s for s in self.strategies if isinstance(name, str) and s.name.lower() == name.strip().lower()]
        return loose[0] if len(loose) == 1 else None

    def session(self, stamp: dt.datetime):
        """(session date as YYYY-MM-DD, minute of that date). With a rollover, an evening timestamp belongs to the
        next date and its minute is negative, so one session's minutes always sort in time order."""
        local = stamp.astimezone(self.timezone)
        minute = local.hour * 60 + local.minute
        day = local.date()
        if self.rollover is not None and minute >= self.rollover:
            day += dt.timedelta(days=1)
            minute -= 1440
        return day.isoformat(), minute

    def resolve(self, path):
        p = Path(path)
        return p if p.is_absolute() else self.base_dir / p


def zone_data_hint():
    """What to do when this Python knows no time zones at all. Windows keeps no time-zone database of its own, so
    there Python reads the `tzdata` package; installing signal-workbench brings it, a bare copy of the source does not."""
    try:
        known = zoneinfo.available_timezones()
    except Exception:                                                     # noqa: BLE001
        known = ()
    return "" if known else (" This Python has no time-zone data at all, which is usual on Windows: install it with  pip install tzdata")


def _number(table, key, where, default=None, optional=False):
    value = table.get(key, default)
    if value is None:
        if optional:
            return None
        raise ConfigError(f"{where}: '{key}' is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: '{key}' must be a number, got {value!r}")
    return float(value)


def _source(table, name, required):
    raw = table.get(name)
    if raw is None:
        if required:
            raise ConfigError(f"[sources.{name}] is required")
        return None
    if isinstance(raw, str):
        raw = {"path": raw}
    options = {k: v for k, v in raw.items() if k not in ("adapter", "path")}
    return Source(adapter=str(raw.get("adapter", "csv")), path=raw.get("path"), options=options)


def _grid(values, live, where, reverse=False):
    out = set()
    for v in values or ():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise ConfigError(f"{where}: grid values must be positive numbers, got {v!r}")
        out.add(float(v))
    if live is not None:
        out.add(live)
    return sorted(out, reverse=reverse)


def _condition(c, where, ident, label, rollover=None):
    if bool(c.get("column")) == bool(c.get("formula")):
        raise ConfigError(f"{where}: give 'column' (a numeric column of the signal table, \"price\", or \"time\") or a 'formula' over such columns, and not both")
    tree = None
    if c.get("formula"):
        tree = formula_mod.freeze(formula_mod.parse(c["formula"]))
        c = {**c, "column": " ".join(str(c["formula"]).split())}
    op = c.get("op", "<=")
    if op not in OPS:
        raise ConfigError(f"{where}: 'op' must be one of {', '.join(OPS)}")
    timed = c["column"] == "time"
    if timed:                                 # the signal's own time of day: thresholds are clock times, kept as session minutes
        c = {**c, **{k: session_minute(parse_clock(c[k], f"{where} '{k}'"), rollover) for k in ("value", "min", "max") if isinstance(c.get(k), str)}}
    value = _number(c, "value", where)
    if timed:
        first = 0.0 if rollover is None else rollover - 1440.0                 # the session's first minute
        lo, hi = _number(c, "min", where, default=max(first, value - 120)), _number(c, "max", where, default=min(first + 1439, value + 120))
    else:
        lo, hi = _number(c, "min", where, default=min(0.0, value)), _number(c, "max", where, default=max(value * 2, value + 1))
    if not lo <= value <= hi:
        raise ConfigError(f"{where}: 'value' {value} must lie between min {lo} and max {hi}")
    step = _number(c, "step", where, default=5.0 if timed else (hi - lo) / 100 or 1)
    if step <= 0:
        raise ConfigError(f"{where}: 'step' must be above 0")
    missing = c.get("missing", "pass")
    if missing not in ("pass", "fail"):
        raise ConfigError(f"{where}: 'missing' must be \"pass\" or \"fail\"")
    group = c.get("group", 1)
    if isinstance(group, bool) or not isinstance(group, int) or group < 1:
        raise ConfigError(f"{where}: 'group' must be a whole number from 1 up")
    return Condition(id=ident, label=label, column=str(c["column"]), op=op, value=value, min=lo, max=hi, step=step,
                     missing=missing, unit=str(c.get("unit", "clock" if timed else "")), group=group, formula=tree)


def _strategy(raw, i, defaults):
    where = f"[[strategy]] #{i + 1}"
    name = raw.get("name")
    if not name or not isinstance(name, str):
        raise ConfigError(f"{where}: 'name' is required")
    where = f"strategy {name!r}"
    side = raw.get("side", "long")
    if side not in SIDES:
        raise ConfigError(f"{where}: 'side' must be \"short\" or \"long\", got {side!r}")
    ex = raw.get("exit") or {}
    rollover = defaults.get("rollover")
    stop, target = _number(ex, "stop_pct", where, optional=True), _number(ex, "target_pct", where, optional=True)
    for label, v in (("stop_pct", stop), ("target_pct", target)):
        if v is not None and v <= 0:
            raise ConfigError(f"{where}: exit {label} must be above 0 (leave it out for none)")
    exit_model = str(ex.get("model", "fixed"))
    if exit_model not in ("fixed", "trailing") and ":" not in exit_model:
        raise ConfigError(f"{where}: exit model must be \"fixed\", \"trailing\", or your own as \"module:function\", got {exit_model!r}")
    hold = _number(ex, "hold_minutes", where, optional=True)
    if hold is None and "time" not in ex:
        raise ConfigError(f"{where}: [strategy.exit] needs a 'time', the latest a position is held, like \"15:55\", or 'hold_minutes'")
    grid = raw.get("exit_grid") or {}
    wrong = "times" if hold is not None else "holds"
    if grid.get(wrong):
        raise ConfigError(f"{where}: exit_grid '{wrong}' does not fit an exit that closes " + ("after a hold: use 'holds'" if hold is not None else "by the clock: use 'times'"))
    at = lambda text, what: session_minute(parse_clock(text, f"{where} {what}"), rollover)
    latest = None
    if hold is None:
        time_kind, time_exit = "clock", float(at(ex["time"], "exit time"))
        times = tuple(sorted({time_exit, *(float(at(t, "exit_grid times")) for t in grid.get("times") or ())}))
    else:
        time_kind, time_exit = "hold", hold
        latest = at(ex["time"], "exit time") if "time" in ex else None
        holds = [hold, *(grid.get("holds") or ())]
        if any(isinstance(h, bool) or not isinstance(h, (int, float)) or h != int(h) or h < 1 for h in holds):
            raise ConfigError(f"{where}: hold_minutes and exit_grid holds must be whole numbers of minutes, 1 or more")
        times = tuple(sorted({float(h) for h in holds}))
    stops = tuple(_grid(grid.get("stops"), stop, where) + [None])
    targets = tuple([None] + _grid(grid.get("targets"), target, where))
    rules, seen = [], set()
    for j, r in enumerate(raw.get("rule") or ()):
        rules.append(parse_rule(r, f"{where}, rule #{j + 1}", seen, rollover))
        seen.add(rules[-1].key)
    notional = _number(raw, "notional", where, default=defaults["notional"])
    if notional <= 0:
        raise ConfigError(f"{where}: 'notional' must be above 0")
    costs = raw.get("costs") or {}
    return Strategy(name=name, side=side, notional=notional, exit=Exit(stop, target, time_exit), stops=stops, targets=targets,
                    times=times, rules=tuple(rules), default_fee_pct=_number(costs, "default_fee_pct", where, default=defaults["fee"]),
                    default_spread_pct=_number(costs, "default_spread_pct", where, default=defaults["spread"]),
                    exit_model=exit_model, time_kind=time_kind, latest=latest, rollover=rollover)


def parse_rule(r, rw, seen=(), rollover=None, always=None):
    """One rule from its table: the form a [[strategy.rule]] takes, and the form an agent proposes a new rule in.
    `seen` are the keys the strategy already has. `always` overrides the table's own setting."""
    if not isinstance(r, dict):
        raise ConfigError(f"{rw}: a rule is a table of settings")
    key = r.get("key")
    if not key or not isinstance(key, str) or key in seen or key == "taken" or "." in key:
        raise ConfigError(f"{rw}: 'key' is required, must be unique in the strategy, cannot be \"taken\" and cannot contain a dot")
    nested = r.get("condition")
    if nested is not None and ("column" in r or "formula" in r):
        raise ConfigError(f"{rw}: give either 'column' on the rule itself, or [[strategy.rule.condition]] tables, not both")
    if nested is not None and (not isinstance(nested, list) or not nested):
        raise ConfigError(f"{rw}: [[strategy.rule.condition]] must be a list of tables")
    conditions, cseen = [], set()
    for n, c in enumerate(nested if nested is not None else [r]):
        cw = rw if nested is None else f"{rw}, condition #{n + 1}"
        ckey = None if nested is None else c.get("key")
        if nested is not None and (not ckey or ckey in cseen or "." in str(ckey)):
            raise ConfigError(f"{cw}: 'key' is required, must be unique in the rule and cannot contain a dot")
        cseen.add(ckey)
        conditions.append(_condition(c, cw, key if nested is None else f"{key}.{ckey}", str(c.get("label", key if nested is None else ckey)), rollover))
    if not isinstance(r.get("always", False), bool):
        raise ConfigError(f"{rw}: 'always' must be true or false")
    return Rule(key=key, label=str(r.get("label", key)), conditions=tuple(conditions), always=r.get("always", False) if always is None else always)


def _plain(node):
    """A JSON-LD strategy document as the plain table the TOML form gives: "@" keywords dropped, camelCase names
    (stopPct, exitGrid) turned into the TOML names (stop_pct, exit_grid)."""
    if isinstance(node, dict):
        return {re.sub(r"(?<=[a-z0-9])([A-Z])", lambda m: "_" + m.group(1).lower(), k): _plain(v) for k, v in node.items() if not k.startswith("@")}
    if isinstance(node, list):
        return [_plain(v) for v in node]
    return node


def strategy_tables(path):
    """The strategies one file declares. TOML: the file is one strategy, or holds [[strategy]] tables. JSON-LD
    (.jsonld / .json): one strategy object, a list of them, or an "@graph" whose members of type Strategy are read."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read strategy file {path}: {exc.strerror}") from None
    if path.suffix.lower() == ".toml":
        try:
            raw = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{path} is not valid TOML: {exc}") from None
        return list(raw["strategy"]) if isinstance(raw.get("strategy"), list) else [raw]
    if path.suffix.lower() in (".jsonld", ".json"):
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise ConfigError(f"{path} is not valid JSON: {exc}") from None
        if isinstance(doc, dict) and isinstance(doc.get("@graph"), list):
            doc = [n for n in doc["@graph"] if isinstance(n, dict) and "Strategy" in str(n.get("@type", ""))]
        nodes = doc if isinstance(doc, list) else [doc]
        if not all(isinstance(n, dict) for n in nodes):
            raise ConfigError(f"{path}: expected a strategy object, a list of them, or an \"@graph\"")
        # a document of "@" keywords only (a JSON-LD context kept beside the strategies) declares no strategy
        return [_plain(n) for n in nodes if any(not k.startswith("@") for k in n)]
    raise ConfigError(f"strategy file {path}: only .toml, .jsonld and .json are read")


def apply_approved(strategies, ledger: Path):
    """Thresholds and exits a person approved (proposals.py writes the ledger), laid over the strategies in the order
    they were approved. Returns (strategies, notes). An entry that no longer fits is skipped and says why."""
    try:
        entries = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return strategies, (f"approved changes NOT applied: cannot read {ledger}: {exc}",)
    return apply_entries(strategies, entries)


def apply_entries(strategies, entries):
    """The entries of an approved.json, in order, laid over the strategies. Returns (strategies, notes)."""
    strategies, notes = list(strategies), []
    for e in entries if isinstance(entries, list) else ():
        i = next((n for n, s in enumerate(strategies) if s.name == e.get("strategy")), None)
        if i is None:
            notes.append(f"approved {e.get('id')} skipped: no strategy named {e.get('strategy')!r}")
            continue
        st, done = strategies[i], []
        for key, value in (e.get("changes") or {}).items():
            hit = [(r, c) for r in st.rules for c in r.conditions if c.id == key]
            if not hit or isinstance(value, bool) or not isinstance(value, (int, float)) or not hit[0][1].min <= value <= hit[0][1].max:
                notes.append(f"approved {e.get('id')}: {key} = {value!r} skipped (no such threshold now, or outside its range)")
                continue
            st = replace(st, rules=tuple(replace(r, conditions=tuple(replace(c, value=float(value)) if c.id == key else c for c in r.conditions)) for r in st.rules))
            done.append(f"{key} = {value:g}")
        if isinstance(e.get("rule"), dict):                    # a rule a proposal added: tested on every signal, since no log applied it
            try:
                rule = parse_rule(e["rule"], "rule", {r.key for r in st.rules}, st.rollover, always=True)
                st = replace(st, rules=st.rules + (rule,))
                done.append(f"new rule {rule.key!r}: {rule.conditions[0].column} {rule.conditions[0].op} {rule.conditions[0].value:g}")
            except ConfigError as exc:
                notes.append(f"approved {e.get('id')}: new rule skipped ({exc})")
        ex = e.get("exit")
        if isinstance(ex, dict):
            try:
                new = st.exit_from({"stop_pct": None, "target_pct": None, **ex})
                if new.stop_pct not in st.stops or new.target_pct not in st.targets or new.time not in st.times:
                    raise ConfigError("not in the exit grid")
                st = replace(st, exit=new)
                done.append(f"exit stop {new.stop_pct}, target {new.target_pct}, " + ("hold" if st.time_kind == "hold" else "time") + f" {st.time_text(new.time)}")
            except ConfigError:
                notes.append(f"approved {e.get('id')}: exit skipped (it is no longer in the strategy's exit grid)")
        strategies[i] = st
        if done:
            notes.append(f"approved {e.get('id')} applied to {st.name!r}: {', '.join(done)}")
    return tuple(strategies), tuple(notes)


def load(path, approved=True) -> Config:
    """`approved=False` reads the configuration as written, without the changes in approved.json."""
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from None
    return parse(raw, path.resolve().parent, approved)


def parse(raw: dict, base_dir=None, approved=True) -> Config:
    wb = raw.get("workbench") or {}
    try:
        tz = ZoneInfo(str(wb.get("timezone", "UTC")))
    except Exception:                                                     # noqa: BLE001  zoneinfo raises several types
        raise ConfigError(f"[workbench] timezone {wb.get('timezone')!r} is not a known time zone name." + zone_data_hint()) from None
    notional = _number(wb, "notional", "[workbench]", default=1000.0)
    tax = _number(wb, "tax_rate", "[workbench]", default=0.0)
    if notional <= 0 or not 0 <= tax < 1:
        raise ConfigError("[workbench] notional must be above 0 and tax_rate between 0 and 1")
    costs = raw.get("costs") or {}
    rollover = wb.get("session_rollover")
    rollover = None if rollover is None else parse_clock(rollover, "[workbench] session_rollover")
    defaults = dict(notional=notional, fee=_number(costs, "default_fee_pct", "[costs]", default=0.0),
                    spread=_number(costs, "default_spread_pct", "[costs]", default=0.0), rollover=rollover)
    sources = raw.get("sources") or {}
    tables = list(raw.get("strategy") or ())
    patterns = wb.get("strategies") or ()
    if isinstance(patterns, str):
        patterns = [patterns]
    root = Path(base_dir) if base_dir else Path.cwd()
    for pattern in patterns:                                             # each strategy can live in a file of its own
        files = sorted(p for p in root.glob(str(pattern)) if p.is_file())
        if not files:
            raise ConfigError(f"[workbench] strategies: no file matches {pattern!r} (looked in {root})")
        for file in files:
            tables.extend(strategy_tables(file))
    strategies = tuple(_strategy(s, i, defaults) for i, s in enumerate(tables))
    if not strategies:
        raise ConfigError("at least one [[strategy]] is required, in the configuration or in a file named by [workbench] strategies")
    if len({s.name for s in strategies}) != len(strategies):
        raise ConfigError("strategy names must be unique")
    agents = raw.get("agents") or {}
    proposals_dir = str(agents.get("proposals", "proposals"))
    applied = ()
    ledger = (root / proposals_dir if not Path(proposals_dir).is_absolute() else Path(proposals_dir)) / "approved.json"
    if approved and agents.get("apply_approved", True) and base_dir and ledger.exists():
        strategies, applied = apply_approved(strategies, ledger)
    model = raw.get("model") or {}
    price_check = _number(model, "price_check", "[model]", default=2.0)
    if price_check != 0 and price_check <= 1:
        raise ConfigError("[model] price_check must be above 1 (2 means: not modelled when the signal price is under half or over double what traded), or 0 to switch it off")
    replay_step = _number(model, "replay_step", "[model]", default=5.0)
    if replay_step != int(replay_step) or not 1 <= replay_step <= 60:
        raise ConfigError("[model] replay_step must be a whole number of minutes from 1 to 60")
    cache = model.get("cache", ".workbench-cache")
    if cache is True:
        cache = ".workbench-cache"
    if cache is not False and not isinstance(cache, str):
        raise ConfigError("[model] cache must be a folder name, or false to keep nothing between runs")
    acct = raw.get("account") or {}
    unknown = set(acct) - {"daily_loss", "max_positions", "max_gross"}
    if unknown:
        raise ConfigError(f"[account]: unknown key(s) {', '.join(sorted(unknown))}; it takes daily_loss, max_positions, max_gross")
    limits = {k: _number(acct, k, "[account]", optional=True) for k in ("daily_loss", "max_positions", "max_gross")}
    if any(v is not None and v <= 0 for v in limits.values()) or (limits["max_positions"] is not None and limits["max_positions"] != int(limits["max_positions"])):
        raise ConfigError("[account] limits must be above 0, and max_positions a whole number; leave a limit out to switch it off")
    account = Account(limits["daily_loss"], None if limits["max_positions"] is None else int(limits["max_positions"]), limits["max_gross"]) if acct else None
    chart = model.get("chart", "all")
    if chart not in ("all", "taken", "none"):
        raise ConfigError("[model] chart must be \"all\", \"taken\" or \"none\": which signals keep their minute bars on the page for the trade chart")
    chart_max = _number(model, "chart_max_bars", "[model]", default=400_000.0)
    if chart_max != int(chart_max) or chart_max < 0:
        raise ConfigError("[model] chart_max_bars must be a whole number, 0 or more")
    hold_back = _number(model, "hold_back", "[model]", default=0.0)
    if hold_back != int(hold_back) or hold_back < 0:
        raise ConfigError("[model] hold_back must be a whole number of sessions, 0 or more")
    return Config(title=str(wb.get("title", "Signal workbench")), timezone=tz, hold_back=int(hold_back), account=account, chart=chart, chart_max_bars=int(chart_max),
                  rollover=rollover,
                  notional=notional, tax_rate=tax, fee_column=str(costs.get("fee_column", "fee_pct")),
                  spread_column=str(costs.get("spread_column", "spread_pct")), price_check=price_check, replay_step=int(replay_step),
                  signals=_source(sources, "signals", True),
                  bars=_source(sources, "bars", False), trades=_source(sources, "trades", False), strategies=strategies,
                  base_dir=Path(base_dir) if base_dir else Path.cwd(), proposals=proposals_dir, applied=applied, cache=cache or None)
