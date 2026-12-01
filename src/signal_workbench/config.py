"""The workbench configuration: one TOML file that declares the sources, the strategies, their rules and exits.

Nothing here knows about any broker, data vendor or trading framework.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from zoneinfo import ZoneInfo

OPS = ("<=", ">=", "<", ">")
SIDES = ("short", "long")


class ConfigError(ValueError):
    """A problem in the configuration file, worded for the person who wrote it."""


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
    minute %= 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


@dataclass(frozen=True)
class Condition:
    """One threshold: `column` (a numeric column of the signal table, "price", or "time" for the signal's time of day
    in minutes after midnight of its session) compared with `value`.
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

    def passes(self, measure, value=None):
        value = self.value if value is None else value
        if measure is None:
            return self.missing == "pass"
        return {"<=": measure <= value, ">=": measure >= value, "<": measure < value, ">": measure > value}[self.op]


@dataclass(frozen=True)
class Rule:
    """What a signal must pass to be taken. A rule holds one condition or several. Conditions that share a `group`
    must all pass; the rule passes when any one group passes. So "A and B" is two conditions in one group, and
    "(A and B) or C" puts C in a group of its own."""
    key: str
    label: str
    conditions: tuple

    def passes(self, measure_of, values=None):
        """`measure_of(column)` gives the signal's number or None. `values` may override thresholds by condition id."""
        values = values or {}
        groups = {}
        for c in self.conditions:
            groups[c.group] = groups.get(c.group, True) and c.passes(measure_of(c.column), values.get(c.id))
        return any(groups.values())


@dataclass(frozen=True)
class Exit:
    """Percentages are distances from the entry price: `stop_pct` against the position, `target_pct` in its favour.
    None means no stop / no target. `time` is the minute of the session day at which an open position is closed."""
    stop_pct: float | None
    target_pct: float | None
    time: int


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


def _condition(c, where, ident, label):
    if not c.get("column"):
        raise ConfigError(f"{where}: 'column' is required (a numeric column of the signal table, \"price\", or \"time\")")
    op = c.get("op", "<=")
    if op not in OPS:
        raise ConfigError(f"{where}: 'op' must be one of {', '.join(OPS)}")
    timed = c["column"] == "time"
    if timed:                                 # the signal's own time of day: thresholds are clock times, kept as minutes
        c = {**c, **{k: parse_clock(c[k], f"{where} '{k}'") for k in ("value", "min", "max") if isinstance(c.get(k), str)}}
    value = _number(c, "value", where)
    if timed:
        lo, hi = _number(c, "min", where, default=max(0.0, value - 120)), _number(c, "max", where, default=min(1439.0, value + 120))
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
                     missing=missing, unit=str(c.get("unit", "clock" if timed else "")), group=group)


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
    stop, target = _number(ex, "stop_pct", where, optional=True), _number(ex, "target_pct", where, optional=True)
    for label, v in (("stop_pct", stop), ("target_pct", target)):
        if v is not None and v <= 0:
            raise ConfigError(f"{where}: exit {label} must be above 0 (leave it out for none)")
    if "time" not in ex:
        raise ConfigError(f"{where}: [strategy.exit] needs a 'time', the latest a position is held, like \"15:55\"")
    time_exit = parse_clock(ex["time"], f"{where} exit time")
    grid = raw.get("exit_grid") or {}
    stops = tuple(_grid(grid.get("stops"), stop, where) + [None])
    targets = tuple([None] + _grid(grid.get("targets"), target, where))
    times = tuple(sorted({time_exit, *(parse_clock(t, f"{where} exit_grid times") for t in grid.get("times") or ())}))
    rules, seen = [], set()
    for j, r in enumerate(raw.get("rule") or ()):
        rw = f"{where}, rule #{j + 1}"
        key = r.get("key")
        if not key or key in seen or key == "taken" or "." in str(key):
            raise ConfigError(f"{rw}: 'key' is required, must be unique in the strategy, cannot be \"taken\" and cannot contain a dot")
        seen.add(key)
        nested = r.get("condition")
        if nested is not None and "column" in r:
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
            conditions.append(_condition(c, cw, str(key) if nested is None else f"{key}.{ckey}", str(c.get("label", key if nested is None else ckey))))
        rules.append(Rule(key=str(key), label=str(r.get("label", key)), conditions=tuple(conditions)))
    notional = _number(raw, "notional", where, default=defaults["notional"])
    if notional <= 0:
        raise ConfigError(f"{where}: 'notional' must be above 0")
    costs = raw.get("costs") or {}
    return Strategy(name=name, side=side, notional=notional, exit=Exit(stop, target, time_exit), stops=stops, targets=targets,
                    times=times, rules=tuple(rules), default_fee_pct=_number(costs, "default_fee_pct", where, default=defaults["fee"]),
                    default_spread_pct=_number(costs, "default_spread_pct", where, default=defaults["spread"]))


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
        ex = e.get("exit")
        if isinstance(ex, dict):
            try:
                new = Exit(ex.get("stop_pct"), ex.get("target_pct"), parse_clock(ex.get("time"), "exit time"))
                if new.stop_pct not in st.stops or new.target_pct not in st.targets or new.time not in st.times:
                    raise ConfigError("not in the exit grid")
                st = replace(st, exit=new)
                done.append(f"exit stop {new.stop_pct}, target {new.target_pct}, time {clock(new.time)}")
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
        raise ConfigError(f"[workbench] timezone {wb.get('timezone')!r} is not a known time zone name") from None
    notional = _number(wb, "notional", "[workbench]", default=1000.0)
    tax = _number(wb, "tax_rate", "[workbench]", default=0.0)
    if notional <= 0 or not 0 <= tax < 1:
        raise ConfigError("[workbench] notional must be above 0 and tax_rate between 0 and 1")
    costs = raw.get("costs") or {}
    defaults = dict(notional=notional, fee=_number(costs, "default_fee_pct", "[costs]", default=0.0),
                    spread=_number(costs, "default_spread_pct", "[costs]", default=0.0))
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
    rollover = wb.get("session_rollover")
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
    hold_back = _number(model, "hold_back", "[model]", default=0.0)
    if hold_back != int(hold_back) or hold_back < 0:
        raise ConfigError("[model] hold_back must be a whole number of sessions, 0 or more")
    return Config(title=str(wb.get("title", "Signal workbench")), timezone=tz, hold_back=int(hold_back), account=account,
                  rollover=None if rollover is None else parse_clock(rollover, "[workbench] session_rollover"),
                  notional=notional, tax_rate=tax, fee_column=str(costs.get("fee_column", "fee_pct")),
                  spread_column=str(costs.get("spread_column", "spread_pct")), price_check=price_check, replay_step=int(replay_step),
                  signals=_source(sources, "signals", True),
                  bars=_source(sources, "bars", False), trades=_source(sources, "trades", False), strategies=strategies,
                  base_dir=Path(base_dir) if base_dir else Path.cwd(), proposals=proposals_dir, applied=applied, cache=cache or None)
