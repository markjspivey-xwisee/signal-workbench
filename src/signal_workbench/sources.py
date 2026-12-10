"""Where the data comes from. Three small interfaces and a CSV implementation of each.

To read your own logs, broker export or data vendor, write a class with the same methods and name it in the
configuration as "your_module:YourClass". See docs/adapters.md.

    signals   -> signals()          an iterable of Signal
    bars      -> bars(date, symbols) {symbol: [(minute, open, high, low, close, volume), ...]} in time order
    trades    -> trades()           an iterable of Trade
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import importlib
import io
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config, ConfigError, Source

SIGNAL_COLUMNS = ("id", "time", "strategy", "symbol", "side", "price", "outcome", "detail", "weight", "unmodelled", "locked", "if_cleared", "position")
TRUE = ("1", "true", "yes", "y")


class DataError(ValueError):
    """A problem in a data file, with the file and row where it was found."""


@dataclass
class Signal:
    id: str
    time: dt.datetime                 # timezone-aware
    strategy: str
    symbol: str
    outcome: str                      # "taken", a rule key from the configuration, or any other label
    price: float | None = None
    side: str | None = None           # None = the strategy's side
    detail: str = ""
    measures: dict = field(default_factory=dict)    # numeric columns: what was known when the signal fired
    weight: float = 1.0               # share of the strategy's notional this signal stands for (a ladder leg: 0.25)
    unmodelled: str = ""              # a reason this signal could not have been traded at its price; it is not modelled
    locked: bool = False              # stopped for something no rule measures: no slider may let it through
    if_cleared: str = "taken"         # the outcome a what-if gives it once it passes every rule (e.g. "paused")
    position: str = ""                # signals that share this are legs of one position: a scaled entry, or the two sides of a pair


@dataclass
class Trade:
    """What really happened to a taken signal. Give `pnl`, or the prices and quantity to compute it from."""
    signal_id: str
    pnl: float | None = None
    quantity: float | None = None
    entry_price: float | None = None
    exit_price: float | None = None
    fees: float = 0.0
    entry_time: dt.datetime | None = None     # when it was filled and when it was closed, timezone-aware. Optional: with
    exit_time: dt.datetime | None = None      # them the gap to the model can be split further, and the fills are charted
    outside: bool = False                     # closed outside the strategy's own orders (by hand, or by another tool): its
                                              # exit gap is counted apart, as "closed outside". Give such shares a row of their own


def open_text(path):
    path = Path(path)
    if path.suffix == ".gz":
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8-sig", newline="")
    return open(path, encoding="utf-8-sig", newline="")


def parse_time(text, tz, where):
    """ISO 8601, or an epoch in seconds / milliseconds / microseconds / nanoseconds. A time without a zone is read in
    the configured time zone."""
    text = text.strip()
    try:
        if text.lstrip("-").isdigit():
            n = int(text)
            for scale in (1, 1_000, 1_000_000, 1_000_000_000):
                if abs(n) < 100_000_000_000 * scale:
                    return dt.datetime.fromtimestamp(n / scale, dt.timezone.utc)
        stamp = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        raise DataError(f"{where}: cannot read the time {text!r}; use ISO 8601 like 2026-01-05T09:31:00-05:00") from None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=tz)


def _float(text):
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


class CsvSignals:
    """One row per signal. Required columns: time, strategy, symbol, outcome. Optional: id, side, price, detail,
    weight, unmodelled, locked, if_cleared, position. Every other column that holds numbers becomes a measure a rule can test."""

    def __init__(self, path, config: Config, **_options):
        self.path, self.config = Path(path), config

    def signals(self):
        with open_text(self.path) as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in ("time", "strategy", "symbol", "outcome") if c not in (reader.fieldnames or ())]
            if missing:
                raise DataError(f"{self.path}: missing column(s) {', '.join(missing)}")
            extra = [c for c in reader.fieldnames if c not in SIGNAL_COLUMNS]
            for n, row in enumerate(reader, start=2):
                where = f"{self.path} row {n}"
                if not (row.get("symbol") or "").strip() or not (row.get("strategy") or "").strip():
                    raise DataError(f"{where}: symbol and strategy cannot be empty")
                side = (row.get("side") or "").strip().lower() or None
                if side not in (None, "short", "long"):
                    raise DataError(f"{where}: side must be short or long, got {side!r}")
                measures = {c: v for c in extra if (v := _float(row.get(c))) is not None}
                weight = _float(row.get("weight"))
                if weight is not None and weight <= 0:
                    raise DataError(f"{where}: weight must be above 0, got {weight}")
                yield Signal(id=(row.get("id") or "").strip() or f"row{n}", time=parse_time(row["time"], self.config.timezone, where),
                             strategy=row["strategy"].strip(), symbol=row["symbol"].strip(), outcome=(row.get("outcome") or "").strip() or "unclassified",
                             price=_float(row.get("price")), side=side, detail=(row.get("detail") or "").strip(), measures=measures,
                             weight=1.0 if weight is None else weight, unmodelled=(row.get("unmodelled") or "").strip(),
                             locked=(row.get("locked") or "").strip().lower() in TRUE, if_cleared=(row.get("if_cleared") or "").strip() or "taken",
                             position=(row.get("position") or "").strip())


class CsvBars:
    """Minute bars. Columns: symbol, time (the START of the minute), open, high, low, close, volume.
    `path` is one file, or a folder holding one file per session date named YYYY-MM-DD.csv or .csv.gz."""

    def __init__(self, path, config: Config, **_options):
        self.path, self.config = Path(path), config
        self._single = None

    def _read(self, path, want_date=None, symbols=None):
        out = {}
        with open_text(path) as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in ("symbol", "time", "high", "low", "close") if c not in (reader.fieldnames or ())]
            if missing:
                raise DataError(f"{path}: missing column(s) {', '.join(missing)}")
            for n, row in enumerate(reader, start=2):
                sym = row["symbol"].strip()
                if symbols is not None and sym not in symbols:
                    continue
                day, minute = self.config.session(parse_time(row["time"], self.config.timezone, f"{path} row {n}"))
                if want_date is not None and day != want_date:
                    continue
                h, l, c = _float(row["high"]), _float(row["low"]), _float(row["close"])
                if h is None or l is None or c is None:
                    raise DataError(f"{path} row {n}: high, low and close must be numbers")
                o = _float(row.get("open"))
                out.setdefault((day, sym), []).append((minute, c if o is None else o, h, l, c, _float(row.get("volume")) or 0.0))
        for rows in out.values():
            rows.sort()
        return out

    def fingerprint(self, date):
        """What the bars of this date were read from. While it stays the same, bars already read are reused."""
        if self.path.is_dir():
            files = [f for f in (self.path / f"{date}.csv", self.path / f"{date}.csv.gz") if f.exists()][:1]
        else:
            files = [self.path]
        return [[f.name, f.stat().st_mtime_ns, f.stat().st_size] for f in files]

    def bars(self, date, symbols):
        symbols = set(symbols)
        if self.path.is_dir():
            for name in (f"{date}.csv", f"{date}.csv.gz"):
                if (self.path / name).exists():
                    found = self._read(self.path / name, date, symbols)
                    return {s: found.get((date, s), []) for s in symbols}
            return {s: [] for s in symbols}
        if self._single is None:
            self._single = self._read(self.path)
        return {s: self._single.get((date, s), []) for s in symbols}


class CsvTrades:
    """Real results, one row per taken signal. Columns: signal_id and either pnl, or quantity + entry_price +
    exit_price. Optional: fees, entry_time, exit_time, outside (1/true/yes: closed outside the strategy's own orders)."""

    def __init__(self, path, config: Config, **_options):
        self.path, self.config = Path(path), config

    def trades(self):
        with open_text(self.path) as fh:
            reader = csv.DictReader(fh)
            if "signal_id" not in (reader.fieldnames or ()):
                raise DataError(f"{self.path}: missing column signal_id")
            for n, row in enumerate(reader, start=2):
                when = lambda column: parse_time(row[column], self.config.timezone, f"{self.path} row {n}") if (row.get(column) or "").strip() else None
                yield Trade(signal_id=(row["signal_id"] or "").strip(), pnl=_float(row.get("pnl")), quantity=_float(row.get("quantity")),
                            entry_price=_float(row.get("entry_price")), exit_price=_float(row.get("exit_price")), fees=_float(row.get("fees")) or 0.0,
                            entry_time=when("entry_time"), exit_time=when("exit_time"),
                            outside=(row.get("outside") or "").strip().lower() in ("1", "true", "yes", "y"))


class CachedBars:
    """Keeps the bars an adapter returned, one file per session date, and reuses them while the adapter's
    `fingerprint(date)` is unchanged. Reading whole-market minute files is the slow part of a build; this makes the
    second build, and every start of the agent server, quick. An adapter without `fingerprint` is never cached."""

    VERSION = 1

    def __init__(self, inner, folder):
        self.inner, self.folder = inner, Path(folder)

    def bars(self, date, symbols):
        symbols = set(symbols)
        try:
            mark = json.loads(json.dumps(self.inner.fingerprint(date)))
        except Exception:                                    # noqa: BLE001  an adapter that cannot say: read it afresh
            return self.inner.bars(date, symbols)
        file = self.folder / f"bars_{date}.json"
        have = {}
        try:
            doc = json.loads(file.read_text(encoding="utf-8"))
            if doc.get("version") == self.VERSION and doc.get("fingerprint") == mark:
                have = doc["bars"]
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        need = symbols - set(have)
        if need:
            got = self.inner.bars(date, need)
            have.update({s: [list(row) for row in got.get(s, ())] for s in need})
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                tmp = file.with_suffix(".tmp")
                tmp.write_text(json.dumps(dict(version=self.VERSION, fingerprint=mark, bars=have), separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, file)
            except OSError:
                pass                                         # a cache that cannot be written is only a slower build
        return {s: [tuple(row) for row in have.get(s, ())] for s in symbols}


def cached(bars_source, source: Source | None, config: Config):
    """Wrap a bars adapter in the cache when the configuration keeps one and the adapter can fingerprint its data."""
    if bars_source is None or not config.cache or not hasattr(bars_source, "fingerprint"):
        return bars_source
    key = hashlib.sha256(json.dumps([source.adapter, str(source.path), sorted(source.options.items()), str(config.timezone), config.rollover],
                                    default=str).encode()).hexdigest()[:12]
    return CachedBars(bars_source, config.resolve(config.cache) / key)


BUILTIN = {"signals": {"csv": CsvSignals}, "bars": {"csv": CsvBars}, "trades": {"csv": CsvTrades}}


def make(kind, source: Source | None, config: Config):
    """Build the adapter a [sources.<kind>] table names: "csv", or "package.module:ClassName" for your own."""
    if source is None:
        return None
    cls = BUILTIN[kind].get(source.adapter)
    if cls is None:
        if ":" not in source.adapter:
            raise ConfigError(f"[sources.{kind}] adapter {source.adapter!r} is not built in; name your own as \"module:Class\"")
        module, _, name = source.adapter.partition(":")
        try:
            cls = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError) as exc:
            raise ConfigError(f"[sources.{kind}] cannot load adapter {source.adapter!r}: {exc}") from None
    path = None if source.path is None else config.resolve(source.path)
    if cls in (CsvSignals, CsvBars, CsvTrades) and (path is None or not path.exists()):
        raise ConfigError(f"[sources.{kind}] path {source.path!r} does not exist (looked in {config.base_dir})")
    return cls(path, config, **source.options)
