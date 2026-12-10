"""Turn the sources into the one JSON document the page reads, and write the page."""
from __future__ import annotations

import collections
import datetime as dt
import json
from importlib import resources
from pathlib import Path

from . import __version__, formula, gaps
from .config import Config, clock
from .model import exit_model, trail
from .sources import cached, make

MARKER = "/*__WORKBENCH_DATA__*/null"
HELD = "held back: this session is kept out of every what-if (see [model] hold_back)"


def hide(data):
    """The same build with the held-back sessions closed to what-ifs. A signal taken there keeps its result under the
    configured exit and nothing else; a signal not taken there keeps no modelled result at all. So neither the page
    nor a connected session can score a change on those sessions, however it asks."""
    held = set(data["meta"].get("held_back") or ())
    if not held:
        return data                                           # nothing is held back: nothing to close
    rows = []
    for r in data["rows"]:
        if r["d"] in held:
            r = dict(r)
            live = data["strategies"][r["s"]]["live"]
            if r["o"] == "taken":
                if "gx" in r:
                    r["gx"] = [v if i == live else None for i, v in enumerate(r["gx"])]
                    r["xm"] = [v if i == live else None for i, v in enumerate(r["xm"])]
            elif "gx" in r:
                del r["gx"], r["xm"]
                r.pop("p", None)
                r["mn"] = HELD
        rows.append(r)
    return dict(data, meta=dict(data["meta"], revealed=False), rows=rows)


def collect(config: Config, log=lambda message: None, reveal=False):
    """Everything the page and the tools read. With a hold-back configured, `reveal=True` returns the held-back
    sessions in full: only the one-time scoring of a proposal and the forward ledger ask for that."""
    data = _collect(config, log)
    return data if reveal else hide(data)


def _collect(config: Config, log):
    for note in config.applied:
        log(note)
    signals = list(make("signals", config.signals, config).signals())
    bars_source = cached(make("bars", config.bars, config), config.bars, config)
    trades_source = make("trades", config.trades, config)
    index = {s.name: i for i, s in enumerate(config.strategies)}
    unknown = collections.Counter(s.strategy for s in signals if s.strategy not in index)
    for name, n in sorted(unknown.items()):
        log(f"skipped {n} signal(s) for strategy {name!r}: it has no [[strategy]] in the configuration")
    signals = [s for s in signals if s.strategy in index]
    ids = collections.Counter(s.id for s in signals)
    duplicate = [i for i, n in ids.items() if n > 1]
    if duplicate:
        raise ValueError(f"signal ids must be unique; repeated: {', '.join(sorted(duplicate)[:5])}")

    by_day = collections.defaultdict(list)
    for s in signals:
        day, minute = config.session(s.time)
        by_day[day].append((minute, s))
    real, fills = {}, {}
    side_of = {s.id: (s.side or config.strategies[index[s.strategy]].side) for s in signals}
    if trades_source is not None:
        for t in trades_source.trades():
            if t.signal_id not in side_of:
                continue
            pnl = t.pnl
            fill = fills.setdefault(t.signal_id, dict(q=0.0, entry=0.0, exit=0.0, fees=0.0, other=0.0, t_in=None, t_out=None, qo=0.0, exit_o=0.0))
            if pnl is not None:
                fill["other"] += pnl                              # a result given outright: there are no prices to split
            elif None not in (t.quantity, t.entry_price, t.exit_price):
                move = t.exit_price - t.entry_price
                q = abs(t.quantity)
                pnl = (-move if side_of[t.signal_id] == "short" else move) * q - t.fees
                fill.update(q=fill["q"] + q, entry=fill["entry"] + q * t.entry_price, exit=fill["exit"] + q * t.exit_price, fees=fill["fees"] + t.fees,
                            t_in=min(filter(None, (fill["t_in"], t.entry_time)), default=None), t_out=max(filter(None, (fill["t_out"], t.exit_time)), default=None))
                if t.outside:                                     # shares closed outside the strategy's own orders
                    fill.update(qo=fill["qo"] + q, exit_o=fill["exit_o"] + q * t.exit_price)
            if pnl is not None:
                real[t.signal_id] = round(real.get(t.signal_id, 0.0) + pnl, 2)
        for fill in fills.values():                               # several rows for one signal: the average prices of the whole fill
            if fill["q"]:
                fill["entry"], fill["exit"] = fill["entry"] / fill["q"], fill["exit"] / fill["q"]
            if fill["qo"]:
                fill["exit_o"] /= fill["qo"]

    held = sorted(by_day)[-config.hold_back:] if config.hold_back else []
    if held:
        log(f"held back: the last {len(held)} session(s), {held[0]} to {held[-1]}, are kept out of every what-if" if len(held) < len(by_day)
            else f"held back: [model] hold_back = {config.hold_back} covers every session, so no what-if can be scored")
    exits = {st.name: exit_model(st.exit_model) for st in config.strategies}
    charts = {}                                               # (day, symbol) -> (a taken signal is on it, the bars of the trade chart)
    rows, columns, modelled_days = [], collections.defaultdict(set), set()
    for day in sorted(by_day):
        items = sorted(by_day[day], key=lambda x: (x[0], x[1].id))
        bars = bars_source.bars(day, {s.symbol for _m, s in items}) if bars_source is not None else {}
        for minute, s in items:
            st = config.strategies[index[s.strategy]]
            side = s.side or st.side
            row = dict(id=s.id, d=day, t=clock(minute), m=minute, s=index[s.strategy], sym=s.symbol, o=s.outcome, side=side)
            if s.price is not None:
                row["px"] = s.price
            if s.detail:
                row["det"] = s.detail
            if s.measures:
                row["v"] = s.measures
                columns[st.name].update(s.measures)
            if s.weight != 1:
                row["w"] = s.weight
            if s.locked:
                row["lk"] = 1
            if s.if_cleared != "taken":
                row["ic"] = s.if_cleared
            if getattr(s, "position", ""):
                row["pos"] = s.position
            mine = bars.get(s.symbol, ())
            after = [(b[0], b[2], b[3], b[4]) for b in mine if b[0] > minute]
            if mine and config.chart != "none" and (config.chart == "all" or s.outcome == "taken"):
                # for the trade chart: from half an hour before the signal to a little past the latest it could be held
                first, last = minute - 30, max(st.ends(minute)) + 5
                was = charts.get((day, s.symbol))
                charts[(day, s.symbol)] = (bool(was and was[0]) or s.outcome == "taken", min(first, was[1]) if was else first, max(last, was[2]) if was else last, mine)
            if bars_source is None:
                pass
            elif s.unmodelled:
                row["mn"] = s.unmodelled
            elif not s.price:
                row["mn"] = "no signal price"
            elif not after:
                row["mn"] = "no minute bars after the signal"
            else:
                # PRICE CHECK. The signal price must be near what traded in the signal's minute and the next one with
                # a bar. A bad feed price would otherwise be modelled as an enormous gain or loss.
                near = [b for b in mine if minute <= b[0] <= after[0][0]]
                low, high = min(b[3] for b in near), max(b[2] for b in near)
                if config.price_check and (s.price < low / config.price_check or s.price > high * config.price_check):
                    row["mn"] = f"signal price {s.price:g} is far from what traded then ({low:g} to {high:g})"
                else:
                    gx, xm = exits[st.name](side, s.price, after, st.stops, st.targets, st.ends(minute))
                    if len(gx) != len(st.stops) * len(st.targets) * len(st.times) or len(xm) != len(gx):
                        raise ValueError(f"strategy {st.name!r}: the exit model {st.exit_model!r} must return two lists of one value per stop x target x time")
                    if any(v is not None for v in gx):
                        row["gx"], row["xm"] = list(gx), list(xm)
                        modelled_days.add(day)
                        marks = trail(side, s.price, after, xm[st.live_index], gx[st.live_index], config.replay_step)
                        if marks:
                            row["p"] = marks
                    else:
                        row["mn"] = "no minute bars between the signal and the time exit"
            if s.id in real:
                row["real"] = real[s.id]
            fill = fills.get(s.id) if s.id in real else None
            if fill and fill["q"]:                                # the real fill, for the chart: [minute in, price in, minute out, price out]
                at = [config.session(t) if t else (None, None) for t in (fill["t_in"], fill["t_out"])]
                row["rt"] = [at[0][1] if at[0][0] == day else None, round(fill["entry"], 6), at[1][1] if at[1][0] == day else None, round(fill["exit"], 6)]
            if trades_source is not None and s.outcome == "taken" and "gx" in row and row["gx"][st.live_index] is not None:
                size = st.notional * s.weight
                costs = ((s.measures.get(config.spread_column, st.default_spread_pct) + s.measures.get(config.fee_column, st.default_fee_pct)) / 100 * size)
                market = None
                if "rt" in row and row["rt"][0] is not None:     # what the market was at in the minute of the fill
                    market = next((b[1] for b in mine if b[0] == row["rt"][0]), None) or next((b[4] for b in reversed(mine) if b[0] < row["rt"][0]), None)
                row["gap"] = gaps.split(side, s.price, row["gx"][st.live_index], size, costs, fill, market)
            if day in held:
                row["hb"] = 1
            rows.append(row)
    log(f"{len(rows)} signals over {len(by_day)} session(s); {sum(1 for r in rows if 'gx' in r)} with a modelled result; {len(real)} with a real result")

    strategies = []
    for st in config.strategies:
        mine = [r for r in rows if config.strategies[r["s"]] is st]
        for rule in st.rules:
            for c in rule.conditions:
                for name in sorted(formula.names(c.formula) if c.formula else {c.column}):
                    if mine and name not in ("price", "time") and name not in columns[st.name]:
                        log(f"strategy {st.name!r}: rule {rule.key!r} tests column {name!r}, which no signal carries")
        strategies.append(dict(
            name=st.name, side=st.side, notional=st.notional, live=st.live_index, stops=list(st.stops), targets=list(st.targets),
            times=[st.time_text(t) for t in st.times], time_kind=st.time_kind, exit_model=st.exit_model, latest=None if st.latest is None else clock(st.latest),
            tv=list(st.times), latest_m=st.latest,            # the time axis and the clock cap as numbers, for the trade chart
            fee=st.default_fee_pct, spread=st.default_spread_pct,
            rules=[dict(key=r.key, label=r.label, **({"always": True} if r.always else {}),
                        conds=[dict(id=c.id, label=c.label, col=c.column, op=c.op, value=c.value, min=c.min, max=c.max, step=c.step, missing=c.missing, unit=c.unit,
                                    group=c.group, **({"f": formula.thaw(c.formula)} if c.formula else {})) for c in r.conditions]) for r in st.rules],
            columns=sorted(columns[st.name])))
    chart, kept = {}, 0
    for (day, symbol), (taken, first, last, mine) in sorted(charts.items(), key=lambda kv: (not kv[1][0], [-ord(c) for c in kv[0][0]], kv[0][1])):
        window = [b for b in mine if first <= b[0] <= last]
        if not window or kept + len(window) > config.chart_max_bars:     # no bar inside the signal's window: nothing to draw
            continue
        kept += len(window)
        minutes = [b[0] for b in window]
        tidy = lambda i: [float(f"{b[i]:.6g}") for b in window]
        # [first minute, highs, lows, closes] when no minute is missing, else [minutes, highs, lows, closes]
        chart[f"{day}|{symbol}"] = [minutes[0] if minutes == list(range(minutes[0], minutes[0] + len(minutes))) else minutes, tidy(2), tidy(3), tidy(4)]
    if len(chart) < len(charts):
        log(f"trade chart: minute bars kept for {len(chart)} of {len(charts)} symbol-sessions ([model] chart_max_bars = {config.chart_max_bars}); "
            "taken signals and the latest sessions come first")
    off_tape = sum(1 for r in rows if r.get("mn", "").startswith("signal price"))
    if off_tape:
        log(f"{off_tape} signal(s) not modelled: the signal price is far from what traded (see [model] price_check)")
    meta = dict(title=config.title, generated=dt.datetime.now(config.timezone).isoformat(timespec="seconds"), timezone=str(config.timezone),
                replay_step=config.replay_step, price_check=config.price_check,
                account=None if config.account is None else dict(daily_loss=config.account.daily_loss, max_positions=config.account.max_positions,
                                                                 max_gross=config.account.max_gross),
                tax_rate=config.tax_rate, fee_column=config.fee_column, spread_column=config.spread_column, sessions=sorted(by_day),
                modelled_sessions=sorted(modelled_days), has_bars=bars_source is not None, has_trades=trades_source is not None, version=__version__,
                held_back=held, revealed=True)
    return dict(meta=meta, strategies=strategies, rows=rows, bars=chart)


def render(data) -> str:
    template = resources.files("signal_workbench").joinpath("template.html").read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise RuntimeError("the page template is damaged: the data marker must appear exactly once")
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    title = str(data["meta"]["title"]).replace("&", "&amp;").replace("<", "&lt;")
    return template.replace(MARKER, payload).replace("{{TITLE}}", title)


def build(config: Config, out, log=lambda message: None):
    data = collect(config, log)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(data), encoding="utf-8")
    return data
