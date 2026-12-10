"""A synthetic example project. Every price, symbol and result is made up by a seeded random walk."""
from __future__ import annotations

import csv
import datetime as dt
import json
import random
from importlib import resources
from pathlib import Path

from .config import load

CONFIG = '''# Synthetic example. Every number in the CSV files beside this one is made up.
[workbench]
title = "Sample workbench (synthetic data)"
strategies = ["strategies/*.jsonld", "strategies/*.toml"]   # each file there holds one more strategy
timezone = "America/New_York"
session_rollover = "17:00"   # the evening belongs to the next session date: "Evening ladder" trades then
notional = 1000          # modelled position per signal, in dollars
tax_rate = 0.30          # share of a gain set aside in the after-tax test

[costs]
fee_column = "fee_pct"          # per-signal cost as a percentage of the position (borrow, commission...)
spread_column = "spread_pct"    # quoted spread as a percentage of the price, charged once per signal
default_fee_pct = 0.2           # used where a signal carries no figure
default_spread_pct = 0.3

[account]                       # limits of the whole account, replayed in time order; leave the table out for none
daily_loss = 150                # once a session is this far down, no new position that session
max_positions = 4               # at most this many positions open at once
# max_gross = 5000              # at most this much notional open at once

[sources.signals]
path = "signals.csv"
[sources.bars]
path = "bars"                   # one file per session: bars/YYYY-MM-DD.csv
[sources.trades]
path = "trades.csv"

[[strategy]]
name = "Gap fade"
side = "short"
  [strategy.exit]
  stop_pct = 20
  time = "15:55"
  [strategy.exit_grid]
  stops = [10, 20, 40]
  targets = [10, 20, 30]
  times = ["11:00", "13:00", "15:55"]
  [[strategy.rule]]
  key = "price_floor"
  label = "Minimum price"
  column = "price"
  op = ">="
  value = 2.0
  min = 0.5
  max = 10
  step = 0.25
  unit = "$"
  [[strategy.rule]]
  key = "spread"
  label = "Maximum spread"
  column = "spread_pct"
  op = "<="
  value = 1.0
  min = 0.1
  max = 4
  step = 0.1
  unit = "%"
  [[strategy.rule]]
  key = "fee_cap"
  label = "Maximum borrow fee"
  column = "fee_pct"
  op = "<="
  value = 1.5
  min = 0
  max = 6
  step = 0.1
  unit = "%"
'''

# A strategy as a data file of its own: JSON-LD, so it is at once plain JSON and RDF. Written to strategies/breakout.jsonld.
BREAKOUT = {
    "@context": "context.jsonld",
    "@id": "urn:signal-workbench:strategy/Breakout",
    "@type": "Strategy",
    "name": "Breakout",
    "side": "long",
    "exit": {"@type": "Exit", "stopPct": 5, "targetPct": 10, "time": "15:55"},
    "exitGrid": {"stops": [3, 5, 8], "targets": [5, 10, 20], "times": ["12:00", "15:55"]},
    "rule": [
        # Conditions in the same group must all pass; the rule passes when any group passes.
        # This one reads: (relative volume AND gap) OR a small float.
        {"@type": "Rule", "key": "momentum", "label": "Momentum screen", "condition": [
            {"key": "rvol", "label": "Relative volume at least", "column": "rvol", "op": ">=", "value": 3.0, "min": 1, "max": 10, "step": 0.5, "unit": "x"},
            {"key": "gap", "label": "and gap at least", "column": "gap_pct", "op": ">=", "value": 20, "min": 0, "max": 120, "step": 5, "unit": "%"},
            {"key": "float", "label": "or float under", "column": "float_m", "op": "<", "value": 10, "min": 1, "max": 100, "step": 1, "unit": "M",
             "group": 2, "missing": "fail"}]},
        {"@type": "Rule", "key": "spread", "label": "Maximum spread", "column": "spread_pct", "op": "<=", "value": 0.8, "min": 0.1, "max": 4, "step": 0.1, "unit": "%"},
    ],
}


# A strategy of another shape, as a TOML file of its own. Written to strategies/evening-ladder.toml.
LADDER = '''# Synthetic example of a strategy shaped differently from the other two:
#   - long, and entered in three legs that share a position (the signals' "position" and "weight" columns);
#   - protected by a stop that follows the price, not one fixed at the entry;
#   - closed after a hold, not at a clock time;
#   - traded in the evening, which belongs to the next session date ([workbench] session_rollover).
name = "Evening ladder"
side = "long"
notional = 1500              # the whole position; each leg carries its share in the weight column

[exit]
model = "trailing"           # the stop is measured from the best price since entry
stop_pct = 3
hold_minutes = 90            # each leg is closed 90 minutes after it was entered,
time = "23:30"               # and none is held past this

[exit_grid]
stops = [1.5, 3, 5]
holds = [30, 90, 180]

[[rule]]
key = "range"
label = "Minimum range so far"
column = "range_pct"
op = ">="
value = 2.0
min = 0
max = 8
step = 0.25
unit = "%"

[[rule]]
key = "late"
label = "No new legs after"
column = "time"              # the signal's own time of day
op = "<="
value = "21:30"
min = "19:00"
max = "23:00"
'''


def write_ontology(folder):
    """Copy the vocabulary and the JSON-LD context for strategy files into a folder. Returns the paths written."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name in ("signal-workbench.ttl", "context.jsonld"):
        (folder / name).write_text(resources.files("signal_workbench").joinpath("ontology", name).read_text(encoding="utf-8"), encoding="utf-8")
        out.append(folder / name)
    return out

OTHER = ("no_shares", "unfilled", "risk_hold")


def _symbols(rnd, n, first="Z"):
    out = set()
    while len(out) < n:
        out.add(first + "".join(rnd.choice("ABCDEFGHJKLMNPQRSTUVWXY") for _ in range(3)))     # made-up tickers
    return sorted(out)


def _when(day, minute):
    """A session date and a minute of it as a timestamp. A negative minute is the evening before."""
    return (dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=minute)).isoformat(timespec="seconds")


def _walk(rnd, start, drift, vol, first=9 * 60 + 30, last=16 * 60):
    price, bars = start, []
    for minute in range(first, last):
        o = price
        price = max(0.05, price * (1 + drift + rnd.gauss(0, vol)))
        h, l = max(o, price) * (1 + abs(rnd.gauss(0, vol / 2))), min(o, price) * (1 - abs(rnd.gauss(0, vol / 2)))
        bars.append((minute, round(o, 4), round(h, 4), round(l, 4), round(price, 4), int(rnd.lognormvariate(9, 1))))
    return bars


def write(folder, seed=7, sessions=20):
    folder = Path(folder)
    (folder / "bars").mkdir(parents=True, exist_ok=True)
    rnd = random.Random(seed)
    fills = random.Random(seed + 1000)                     # streams of their own, so the signals of a seed stay what they were
    evening = random.Random(seed + 2000)
    hand = random.Random(seed + 3000)                       # which fills were partly closed by hand
    (folder / "workbench.toml").write_text(CONFIG, encoding="utf-8")
    (folder / "strategies").mkdir(exist_ok=True)
    (folder / "strategies" / "breakout.jsonld").write_text(json.dumps(BREAKOUT, indent=2) + "\n", encoding="utf-8")
    (folder / "strategies" / "evening-ladder.toml").write_text(LADDER, encoding="utf-8")
    write_ontology(folder / "strategies")[0].unlink()      # the context sits beside the strategy file; the vocabulary is not needed there
    rules = {s.name: s.rules for s in load(folder / "workbench.toml").strategies}     # the sample obeys its own configuration
    day, days = dt.date(2030, 1, 7), []
    while len(days) < sessions:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    signals, trades, n = [], [], 0
    blank = dict(spread_pct="", fee_pct="", rvol="", gap_pct="", float_m="", range_pct="", weight="", position="")
    for day in days:
        book = {}
        # "Evening ladder": 18:00 to midnight of the evening before, three legs a position, each leg a signal of its own
        for sym in _symbols(evening, evening.randint(2, 3), "Y"):
            book[sym] = _walk(evening, round(evening.lognormvariate(2.5, 0.5), 2), 0.00012 + evening.gauss(0, 0.0003), evening.uniform(0.002, 0.006), -360, 0)
            i, measured = evening.randrange(20, 150), round(evening.lognormvariate(1.0, 0.5), 2)
            position = f"L{day.strftime('%m%d')}-{sym}"
            for step, weight in ((0, 0.5), (evening.randint(8, 20), 0.3), (evening.randint(25, 60), 0.2)):
                minute, price = book[sym][i + step][0], book[sym][i + step][4]
                v = dict(price=price, time=minute, range_pct=round(measured + step / 30, 2), spread_pct=round(evening.lognormvariate(-1.6, 0.5), 2),
                         fee_pct=round(evening.uniform(0.02, 0.08), 2))
                outcome = next((r.key for r in rules["Evening ladder"] if not r.passes(v.get)), None) or ("taken" if evening.random() < 0.85 else "unfilled")
                n += 1
                sid = f"s{n:04d}"
                signals.append(dict(blank, id=sid, time=_when(day, minute), strategy="Evening ladder", symbol=sym, price=price, outcome=outcome,
                                    detail="" if outcome != "unfilled" else "synthetic reason outside the rules", spread_pct=v["spread_pct"], fee_pct=v["fee_pct"],
                                    range_pct=v["range_pct"], weight=weight, position=position))
                if outcome == "taken" and evening.random() >= 0.05:
                    qty = max(1, int(1500 * weight / price))
                    out = min(len(book[sym]) - 1, i + step + evening.randint(25, 95))
                    trades.append(dict(signal_id=sid, quantity=qty, entry_price=round(price * (1 + evening.gauss(0, 0.001)), 4), exit_price=book[sym][out][4],
                                       fees=round(qty * 0.005 + 1, 2), entry_time=_when(day, minute + evening.choice((0, 0, 1))), exit_time=_when(day, book[sym][out][0]),
                                       outside=""))
        for sym in _symbols(rnd, rnd.randint(8, 14)):
            strategy = "Gap fade" if rnd.random() < 0.6 else "Breakout"
            start = round(rnd.lognormvariate(1.2, 0.8) + 0.4, 2)
            drift = (-0.00035 if strategy == "Gap fade" else 0.0002) + rnd.gauss(0, 0.0004)
            book[sym] = _walk(rnd, start, drift, rnd.uniform(0.003, 0.012))
            for _ in range(rnd.randint(1, 2)):
                i = rnd.randrange(0, 300)
                minute, price = book[sym][i][0], book[sym][i][4]
                v = dict(price=price, spread_pct=round(rnd.lognormvariate(-0.5, 0.7), 2), fee_pct=round(rnd.lognormvariate(-0.6, 1.0), 2),
                         rvol=round(rnd.lognormvariate(1.2, 0.5), 1), gap_pct=round(rnd.uniform(5, 120), 1), float_m=round(rnd.lognormvariate(3.2, 1.0), 1))
                if rnd.random() < 0.08:
                    del v["fee_pct"]
                logged = price
                if rnd.random() < 0.02:                     # a bad feed price: the page's price check leaves it unmodelled
                    logged = v["price"] = round(price * 10, 4)
                outcome = next((r.key for r in rules[strategy] if not r.passes(v.get)), None)
                detail = "" if logged == price else "synthetic bad feed price"
                if outcome is None:
                    outcome = "taken" if rnd.random() < 0.75 else rnd.choice(OTHER)
                    detail = detail or ("" if outcome == "taken" else "synthetic reason outside the rules")
                n += 1
                sid = f"s{n:04d}"
                signals.append(dict(blank, id=sid, time=_when(day, minute), strategy=strategy, symbol=sym, price=logged, outcome=outcome, detail=detail,
                                    spread_pct=v["spread_pct"], fee_pct=v.get("fee_pct", ""), rvol=v["rvol"], gap_pct=v["gap_pct"], float_m=v["float_m"]))
                if outcome == "taken":
                    qty = max(1, int(1000 / price))
                    entry = round(price * (1 + rnd.gauss(0, 0.002)), 4)
                    out = min(len(book[sym]) - 1, i + rnd.randint(30, 200))
                    exit_px = round(book[sym][out][4], 4)
                    late = fills.choice((0, 0, 0, 1, 1, 2))            # minutes between the signal and the fill
                    if fills.random() >= 0.06:                         # a few taken signals were never filled: they have no trade row
                        row = dict(signal_id=sid, quantity=qty, entry_price=entry, exit_price=exit_px, fees=round(qty * 0.005 + 1, 2),
                                   entry_time=_when(day, min(959, minute + late)), exit_time=_when(day, book[sym][out][0]), outside="")
                        if qty >= 2 and hand.random() < 0.12:          # half of it closed by hand, earlier, outside the strategy's orders
                            early = min(len(book[sym]) - 1, i + hand.randint(5, 40))
                            part = qty // 2
                            trades.append(dict(row, quantity=qty - part, fees=round((qty - part) * 0.005 + 1, 2)))
                            row = dict(row, quantity=part, exit_price=round(book[sym][early][4], 4), fees=round(part * 0.005, 2),
                                       exit_time=_when(day, book[sym][early][0]), outside="1")
                        trades.append(row)
        with open(folder / "bars" / f"{day.isoformat()}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(("symbol", "time", "open", "high", "low", "close", "volume"))
            for sym, bars in book.items():
                for minute, o, h, l, c, vol in bars:
                    w.writerow((sym, _when(day, minute), o, h, l, c, vol))
    for name, rows in (("signals.csv", signals), ("trades.csv", trades)):
        with open(folder / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["id", "time", "strategy", "symbol", "price", "outcome", "detail", "position", "weight", "spread_pct", "fee_pct", "rvol",
                                               "gap_pct", "float_m", "range_pct"] if name == "signals.csv" else list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return folder
