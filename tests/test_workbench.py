"""Run with:  python -m unittest discover -s tests   (from the project folder, with src on PYTHONPATH or the package installed)"""
import collections
import contextlib
import datetime as dt
import importlib.util
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

import io
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

import signal_workbench
from signal_workbench import account, agent, cli, config, dataset, formula, gaps, graph, llm, proposals, sample, stats, trials, whatif
from signal_workbench import model
from signal_workbench.model import after_tax, grid_returns, path
from signal_workbench.sources import CachedBars, DataError, parse_time

NY = ZoneInfo("America/New_York")
BASE = {"sources": {"signals": "signals.csv"},
        "strategy": [{"name": "S", "side": "short", "exit": {"stop_pct": 20, "time": "15:55"},
                      "rule": [{"key": "spread", "column": "spread_pct", "op": "<=", "value": 1.0, "min": 0, "max": 5}]}]}


NODE = os.environ.get("SIGNAL_WORKBENCH_NODE") or shutil.which("node")


def run_js(expression, payload):
    """Evaluate `expression` under Node with the page's shared block loaded and `payload` as INPUT. The page and
    Python must agree to the last digit, so the page's own code is what runs here, cut out of the template."""
    page = (Path(dataset.__file__).parent / "template.html").read_text(encoding="utf-8")
    shared = page.split("/*SHARED-BEGIN", 1)[1].split("*/", 1)[1].split("/*SHARED-END*/")[0]
    script = shared + "\nconst INPUT = JSON.parse(require('fs').readFileSync(0, 'utf8'));\nprocess.stdout.write(JSON.stringify(" + expression + "));\n"
    done = subprocess.run([NODE, "-e", script], input=json.dumps(payload), capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


PAGE_STUB = r"""
// A stand-in for the browser: every element remembers what is written to it and accepts every call.
const ELEMENTS = {};
const blank = () => new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => "" : k in t ? t[k] : (t[k] = blank()), set: (t, k, v) => (t[k] = v, true), apply: () => blank()});
const document = {getElementById: id => ELEMENTS[id] || (ELEMENTS[id] = blank()), addEventListener() {}, createElement: () => blank(), querySelectorAll: () => []};
const location = {hash: HASH, href: ""}, history = {replaceState() {}}, navigator = {};
"""


def run_page(page, expression, view=None):
    """Run a built page's own script under Node against a stand-in for the browser, then evaluate `expression` in the
    page's scope. `view` is what the page keeps after "#" in its address: strategy, sessions, sliders, exit."""
    script = page.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    address = "" if view is None else "#" + urllib.parse.quote(json.dumps(view))
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "page.js"
        file.write_text(f"const HASH = {json.dumps(address)};\n{PAGE_STUB}\n{script}\nprocess.stdout.write(JSON.stringify({expression}));\n", encoding="utf-8")
        done = subprocess.run([NODE, str(file)], capture_output=True, text=True, encoding="utf-8", timeout=180)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout)


needs_node = unittest.skipUnless(NODE, "Node.js is not installed: the page's arithmetic is not compared with Python's (set SIGNAL_WORKBENCH_NODE)")


class RealOrNoise(unittest.TestCase):
    @staticmethod
    def sessions(differences, base=100.0):
        return [(base, 10.0, base + d, 10.0) for d in differences]

    def test_the_four_verdicts(self):
        rnd = random.Random(1)
        steady = stats.verdict(self.sessions([50 + rnd.gauss(0, 20) for _ in range(30)]), 0.3)[0]
        self.assertEqual(steady["verdict"], "better")
        self.assertTrue(0 < steady["interval_95"][0] < steady["difference_after_tax"] < steady["interval_95"][1])
        self.assertGreater(steady["effective_breadth"], 20)
        self.assertEqual(stats.verdict(self.sessions([-50 + rnd.gauss(0, 20) for _ in range(30)]), 0.3)[0]["verdict"], "worse")
        mixed = stats.verdict(self.sessions([rnd.gauss(2, 80) for _ in range(30)]), 0.3)[0]
        self.assertEqual(mixed["verdict"], "noise")
        self.assertTrue(mixed["interval_95"][0] < 0 < mixed["interval_95"][1])
        # one session carries it: a large total, and still not a finding
        lucky = stats.verdict(self.sessions([0.0] * 12 + [5000.0] + [1.0, 2.0, 1.0, 3.0, 2.0, 1.0, 2.0]), 0.3)[0]
        self.assertEqual(lucky["verdict"], "insufficient_data")
        self.assertLess(lucky["effective_breadth"], 2)
        self.assertGreater(lucky["top_session_share"], 0.9)
        self.assertIn("Insufficient data", lucky["sentence"])
        few = stats.verdict(self.sessions([40.0, 50.0, 45.0] + [0.0] * 20), 0.3)[0]
        self.assertEqual((few["verdict"], few["sessions_changed"]), ("insufficient_data", 3))
        same = stats.verdict(self.sessions([0.0] * 10), 0.3)[0]
        self.assertEqual((same["verdict"], same["interval_95"]), ("no_change", None))
        self.assertEqual(stats.verdict([], 0.3)[0]["verdict"], "no_change")

    def test_it_is_the_same_answer_every_time(self):
        s = self.sessions([random.Random(2).gauss(10, 50) for _ in range(25)])
        self.assertEqual(stats.verdict(s, 0.3), stats.verdict(s, 0.3))
        self.assertEqual(len(stats.bootstrap(s, 0.3, resamples=100)), 100)
        self.assertEqual([stats.block_length(n) for n in (1, 8, 27, 64)], [1, 2, 3, 4])
        self.assertEqual(stats.breadth([1.0] * 20), (20.0, 0.05))

    def test_the_tax_is_on_the_total_not_on_each_session(self):
        # a gain in one session and the same loss in the next: nothing to tax, so the difference is the plain one
        v = stats.numbers([(0.0, 0.0, 100.0, 0.0), (0.0, 0.0, -100.0, 0.0)] * 5, 0.3)
        self.assertEqual(v["difference"], 0.0)

    def test_drawdown_and_the_tail(self):
        # running total: 100, 50, -50, 150, 120: the deepest fall is from 100 to -50
        self.assertEqual(stats.risk([100.0, -50.0, -100.0, 200.0, -30.0]), dict(max_drawdown=150.0, worst_session=-100.0, cvar_95=-100.0, tail_sessions=1))
        self.assertEqual(stats.risk([10.0, 20.0, 30.0])["max_drawdown"], 0.0)
        self.assertEqual(stats.risk([-10.0, -20.0])["max_drawdown"], 30.0, "a fall from the start counts")
        many = stats.risk([float(i) for i in range(-30, 30)])        # 60 sessions: the tail is the worst three
        self.assertEqual((many["tail_sessions"], many["cvar_95"], many["worst_session"]), (3, -29.0, -30.0))
        self.assertEqual([stats.risk([1.0] * n)["tail_sessions"] for n in (1, 20, 21, 40, 41)], [1, 1, 2, 2, 3])
        self.assertEqual(stats.risk([]), dict(max_drawdown=0.0, worst_session=None, cvar_95=None, tail_sessions=0))

    def test_the_luck_of_choosing(self):
        for p in (0.001, 0.02, 0.3, 0.5, 0.9, 0.975, 0.9999):
            self.assertAlmostEqual(stats.inv_normal(p), statistics.NormalDist().inv_cdf(p), places=7)
        self.assertEqual((stats.expected_max(0), stats.expected_max(1)), (0.0, 0.0))
        rnd = random.Random(4)                                    # against a simulation: the best of n draws, on average
        for n in (2, 10, 100):
            seen = statistics.fmean(max(rnd.gauss(0, 1) for _ in range(n)) for _ in range(4000))
            self.assertAlmostEqual(stats.expected_max(n), seen, delta=0.05)
        self.assertEqual(stats.deflate(500.0, 100.0, 1), dict(tried=1, difference_after_tax=500.0, luck_allowance=0.0, deflated_difference=500.0))
        d = stats.deflate(500.0, 100.0, 50)
        self.assertTrue(200 < d["luck_allowance"] < 240 and d["deflated_difference"] == round(500.0 - d["luck_allowance"], 2))
        self.assertEqual(stats.deflate(500.0, None, 50)["luck_allowance"], 0.0)

    @needs_node
    def test_the_page_computes_the_same_numbers(self):
        for got, want in zip(run_js("[0.001, 0.3, 0.9999].map(invNormal).concat([1, 2, 10, 500].map(expectedMax))", None),
                             [stats.inv_normal(p) for p in (0.001, 0.3, 0.9999)] + [stats.expected_max(n) for n in (1, 2, 10, 500)]):
            self.assertAlmostEqual(got, want, places=12)
        draw = stats.rng(20300107)
        self.assertEqual(run_js("(() => { const r = rng(INPUT); return [r(), r(), r(), r(), r()]; })()", 20300107), [draw() for _ in range(5)])
        rnd = random.Random(3)
        for n in (1, 2, 7, 20, 41):
            s = [(rnd.gauss(100, 300), abs(rnd.gauss(20, 10)), rnd.gauss(120, 300), abs(rnd.gauss(25, 10))) for _ in range(n)]
            if n == 7:
                s = [(a, b, a, b) for a, b, _c, _d in s]                       # nothing changes
            self.assertEqual(run_js("verdictNumbers(INPUT, 0.3)", s), stats.numbers(s, 0.3), n)


class ModelAgainstReal(unittest.TestCase):
    FILL = dict(q=120.0, entry=10.1, exit=10.4, fees=3.0, other=0.0)

    def test_the_buckets_add_up_to_the_gap(self):
        # long from 10, modelled +5% on 1000 less 5 of costs = 45. Really: 120 shares from 10.10 to 10.40 less 3 = 33.
        got = gaps.split("long", 10.0, 500, 1000.0, 5.0, self.FILL, market=10.05)
        self.assertEqual(got, {"t": -6.0, "e": -6.0, "x": -12.0, "c": 2.0, "z": 10.0})
        self.assertAlmostEqual(sum(got.values()), 33 - 45)
        # with no fill time the market is taken to be at the signal price, and the timing shows as slippage
        self.assertEqual(gaps.split("long", 10.0, 500, 1000.0, 5.0, self.FILL), {"e": -12.0, "x": -12.0, "c": 2.0, "z": 10.0})
        # short: sold 100 at 9.90 after the market had fallen to 9.95, bought back at 9.60; modelled +5% on 1000
        short = gaps.split("short", 10.0, 500, 1000.0, 5.0, dict(q=100.0, entry=9.9, exit=9.6, fees=5.0, other=0.0), market=9.95)
        self.assertEqual(short, {"t": -5.0, "e": -5.0, "x": -10.0})
        self.assertAlmostEqual(sum(short.values()), (9.9 - 9.6) * 100 - 5 - 45)
        self.assertEqual(gaps.split("long", 10.0, 500, 1000.0, 5.0, None), {"n": -45.0}, "never filled: the model counted 45 that did not happen")
        self.assertEqual(gaps.split("long", 10.0, 500, 1000.0, 5.0, dict(q=0.0, entry=0.0, exit=0.0, fees=0.0, other=30.0)), {"u": -15.0})
        self.assertEqual(gaps.split("long", 10.0, 0, 1000.0, 0.0, dict(q=100.0, entry=10.0, exit=10.0, fees=0.0, other=0.0)), {})

    def test_closed_outside_is_counted_apart(self):
        # the FILL above, but 40 of its 120 shares closed by hand at 10.20 (the other 80 at 10.50: 10.40 on average).
        # Modelled exit 10.50. The 80: no exit gap. The 40: (10.20 - 10.50) x 40 = -12, all of it "closed outside".
        fill = dict(self.FILL, qo=40.0, exit_o=10.2)
        got = gaps.split("long", 10.0, 500, 1000.0, 5.0, fill, market=10.05)
        self.assertEqual(got, {"t": -6.0, "e": -6.0, "o": -12.0, "c": 2.0, "z": 10.0})
        self.assertAlmostEqual(sum(got.values()), 33 - 45, msg="the buckets still add up to the gap")
        # short, all of it bought back by hand: the whole exit gap moves to "closed outside"
        short = gaps.split("short", 10.0, 500, 1000.0, 5.0, dict(q=100.0, entry=9.9, exit=9.6, fees=5.0, other=0.0, qo=100.0, exit_o=9.6), market=9.95)
        self.assertEqual(short, {"t": -5.0, "e": -5.0, "o": -10.0})
        self.assertEqual([k for _n, k, _w in gaps.BUCKETS].index("o"), [k for _n, k, _w in gaps.BUCKETS].index("x") + 1)

    def test_on_the_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=5, sessions=6)
            cfg = config.load(folder / "workbench.toml")
            data = dataset.collect(cfg)
            taken = [r for r in data["rows"] if r["o"] == "taken"]
            for r in taken:
                self.assertEqual("gap" in r, "gx" in r, "every taken signal with a modelled result is compared")
                if "gap" in r:
                    st = cfg.strategies[r["s"]]
                    self.assertAlmostEqual(sum(r["gap"].values()), r.get("real", 0.0) - whatif.total(cfg, st, [r])["net"], delta=0.04)
            self.assertTrue(all("gap" not in r for r in data["rows"] if r["o"] != "taken"))
            out = gaps.buckets(cfg, data, "Gap fade")
            by = {b["bucket"]: b for b in out["buckets"]}
            self.assertTrue(by["no_fill"]["signals"] and by["entry_timing"]["signals"] and by["exit_mismatch"]["signals"] and not by["unexplained"]["signals"])
            self.assertTrue(by["closed_outside"]["signals"], "the sample closes a few fills partly by hand")
            self.assertIn("outside", (folder / "trades.csv").read_text(encoding="utf-8").splitlines()[0].split(","))
            mine = [r for r in taken if cfg.strategies[r["s"]].name == "Gap fade"]
            self.assertEqual((out["signals_taken"], out["compared"]), (len(mine), sum(1 for r in mine if "gap" in r)))
            self.assertAlmostEqual(out["modelled_net"], whatif.total(cfg, cfg.strategy("Gap fade"), [r for r in mine if "gap" in r])["net"], delta=0.5)
            both = gaps.buckets(cfg, data)
            self.assertAlmostEqual(both["gap"], sum(gaps.buckets(cfg, data, st.name)["gap"] for st in cfg.strategies), places=2)
            self.assertEqual(gaps.buckets(cfg, data, "Gap fade", first="2031-01-01")["compared"], 0)
            with self.assertRaisesRegex(config.ConfigError, "no strategy named"):
                gaps.buckets(cfg, data, "Nope")
            # the fill times are optional: without them the timing bucket is empty and nothing else changes
            lines = (folder / "trades.csv").read_text(encoding="utf-8").splitlines()
            keep = [i for i, name in enumerate(lines[0].split(",")) if name not in ("entry_time", "exit_time")]
            (folder / "trades.csv").write_text("\n".join(",".join(line.split(",")[i] for i in keep) for line in lines) + "\n", encoding="utf-8")
            plain = gaps.buckets(cfg, dataset.collect(cfg), "Gap fade")
            self.assertEqual(plain["buckets"][1]["signals"], 0)
            self.assertAlmostEqual(plain["gap"], out["gap"], delta=0.2)       # each signal's parts are rounded to the cent
            if NODE:
                days = data["meta"]["sessions"]
                got = run_page(dataset.render(data), "state.gap", dict(s="Gap fade", **{"from": days[0], "to": days[-1]}))
                self.assertEqual((got["compared"], round(got["gap"], 2), round(got["real"], 2)), (out["compared"], out["gap"], out["real"]))
                self.assertEqual({k: (n, round(usd, 2)) for k, (n, usd) in got["parts"].items()}, {key: (by[name]["signals"], by[name]["dollars"]) for name, key, _ in gaps.BUCKETS})
            no_trades = config.parse({**BASE, "sources": {"signals": str(folder / "signals.csv")}}, folder)
            with self.assertRaisesRegex(config.ConfigError, "no real results"):
                gaps.buckets(no_trades, {"meta": {"has_trades": False}, "rows": []})


class AccountLimits(unittest.TestCase):
    @staticmethod
    def row(ident, day, enter, leave, bps, **more):
        return {"id": ident, "s": 0, "d": day, "m": enter, "o": "taken", "gx": [bps, bps], "xm": [leave, leave], **more}

    def kept(self, limits, rows):
        cfg = config.parse({**BASE, "account": limits})
        kept, skipped, halts = account.replay(cfg, rows)
        return [r["id"] for r in kept], {k: [r["id"] for r in v] for k, v in skipped.items() if v}, halts

    def test_daily_loss_stops_new_positions_for_the_session(self):
        rows = [self.row("a", "2030-01-07", 600, 610, -1500), self.row("b", "2030-01-07", 605, 700, 500), self.row("c", "2030-01-07", 610, 640, 900),
                self.row("d", "2030-01-07", 620, 630, 900), self.row("e", "2030-01-08", 600, 610, 100)]
        # a loses 150 at 610. b was already open and runs on; c enters in that same minute, before the exit; d comes after
        self.assertEqual(self.kept({"daily_loss": 100}, rows), (["a", "b", "c", "e"], {"daily_loss": ["d"]}, [("2030-01-07", 610)]))
        self.assertEqual(self.kept({"daily_loss": 200}, rows)[1], {})
        cfg = config.parse({**BASE, "account": {"daily_loss": 100}})
        got = account.compare(cfg, rows)
        self.assertEqual((got["signals"], got["kept"], got["turned_away"], got["sessions_stopped_by_daily_loss"]), (5, 4, {"daily_loss": {"signals": 1, "net": 90.0}}, 1))
        self.assertEqual((got["after_tax_without_limits"], got["after_tax_with_limits"], got["difference"]), (90.0, 0.0, -90.0))
        self.assertIn("forgone 90.00", got["reading"])

    def test_position_and_gross_caps(self):
        rows = [self.row("a", "2030-01-07", 600, 610, 100, pos="P"), self.row("b", "2030-01-07", 605, 620, 100), self.row("a2", "2030-01-07", 606, 610, 100, pos="P"),
                self.row("c", "2030-01-07", 610, 630, 100), self.row("d", "2030-01-07", 611, 630, 100)]
        # one position at a time: b is turned away, a2 is a second leg of the open position, c arrives in the minute a leaves (entries first)
        self.assertEqual(self.kept({"max_positions": 1}, rows), (["a", "a2", "d"], {"max_positions": ["b", "c"]}, []))
        heavy = [self.row("a", "2030-01-07", 600, 610, 100), self.row("b", "2030-01-07", 601, 610, 100, w=0.6), self.row("c", "2030-01-07", 602, 610, 100, w=0.5),
                 self.row("d", "2030-01-07", 612, 620, 100, w=1.5)]
        self.assertEqual(self.kept({"max_gross": 1500}, heavy), (["a", "c", "d"], {"max_gross": ["b"]}, []))
        unmodelled = [{"id": "x", "s": 0, "d": "2030-01-07", "m": 600, "o": "taken", "mn": "no bars"}]
        self.assertEqual(self.kept({"max_positions": 1}, unmodelled), ([], {}, []))
        for bad in ({"daily_loss": -5}, {"max_positions": 1.5}, {"max_lots": 3}):
            with self.assertRaisesRegex(config.ConfigError, "account"):
                config.parse({**BASE, "account": bad})
        self.assertIsNone(config.parse(BASE).account)


class Model(unittest.TestCase):
    def test_short_stop_target_and_time(self):
        bars = [(600, 10.5, 9.9, 10.2), (601, 12.1, 10.0, 11.0), (602, 11.0, 7.9, 8.0)]
        out = grid_returns("short", 10.0, bars, [20, None], [None, 20], [600, 602])
        # nesting: stop, then target, then time
        self.assertEqual(out, [-200, -2000, -200, -2000, -200, 2000, -200, 2000])

    def test_stop_wins_inside_one_minute(self):
        self.assertEqual(grid_returns("short", 10.0, [(600, 12.5, 7.0, 9.0)], [20], [20], [600]), [-2000])
        self.assertEqual(grid_returns("long", 10.0, [(600, 12.5, 7.0, 9.0)], [20], [20], [600]), [-2000])

    def test_long_is_the_mirror(self):
        bars = [(600, 10.4, 10.0, 10.3), (601, 11.2, 10.2, 11.1)]
        self.assertEqual(grid_returns("long", 10.0, bars, [5, None], [None, 10], [601]), [1100, 1000, 1100, 1000])

    def test_no_bars_before_the_exit_and_bad_entry(self):
        self.assertEqual(grid_returns("short", 10.0, [(700, 11, 9, 10)], [None], [None], [650]), [None])
        self.assertEqual(grid_returns("short", 0, [(700, 11, 9, 10)], [None], [None], [800]), [None])
        with self.assertRaises(ValueError):
            grid_returns("flat", 10.0, [], [None], [None], [800])

    def test_path_marks_the_open_position_then_the_final_result(self):
        bars = [(601, 10.2, 9.9, 10.1), (604, 10.1, 9.4, 9.5), (606, 9.6, 9.0, 9.2), (612, 12.5, 9.1, 12.0)]
        # short from 10, stop 20%: marks at 605 (close 9.5), 610 (close 9.2), then the stop inside minute 612
        self.assertEqual(path("short", 10.0, bars, 20, None, 700, 5), [121, [500, 800, -2000]])
        # no stop: held to the last bar before the end, and that close is the final value
        self.assertEqual(path("short", 10.0, bars, None, None, 606, 5), [121, [500, 800]])
        self.assertEqual(path("long", 10.0, bars, None, 20, 700, 5), [121, [-500, -800, 2000]])
        self.assertIsNone(path("short", 10.0, bars, None, None, 600, 5))
        # the last value always equals the grid's return for the same exit
        self.assertEqual(path("short", 10.0, bars, 20, None, 700, 5)[1][-1], grid_returns("short", 10.0, bars, [20], [None], [700])[0])

    def test_after_tax(self):
        self.assertAlmostEqual(after_tax(1000, 100, 0.3), 600)
        self.assertAlmostEqual(after_tax(-1000, 100, 0.3), -1100)


def flat_exit(side, entry, bars_after, stops, targets, ends):
    """An exit model of the test's own: every position closes flat in the first minute after the signal."""
    size = len(stops) * len(targets) * len(ends)
    return ([0] * size, [bars_after[0][0]] * size) if bars_after else ([None] * size, [None] * size)


class AnyStrategyShape(unittest.TestCase):
    """The contract of docs/strategies.md: sides, legs, exit styles and session clocks are data, not code."""

    def test_a_trailing_stop_follows_the_price(self):
        bars = [(601, 10.5, 10.0, 10.4), (602, 11.0, 10.8, 10.9), (603, 10.9, 10.3, 10.4), (604, 10.6, 10.2, 10.5)]
        # long from 10, trailing 5%: the stop stands at 9.50, then 9.975, then 10.45, and the third minute trades through it
        self.assertEqual(model.trailing_levels("long", 10.0, bars, 5), [9.5, 9.975, 10.45, 10.45])
        self.assertEqual(model.trailing_exits("long", 10.0, bars, [5, None], [None], [604]), ([450, 500], [603, 604]))
        self.assertEqual(model.grid_exits("long", 10.0, bars, [5, None], [None], [604]), ([500, 500], [604, 604]), "a fixed stop at 9.50 is never touched")
        # the target still comes first when it is touched earlier; inside one minute the stop wins
        self.assertEqual(model.trailing_exits("long", 10.0, bars, [5], [8], [604]), ([800], [602]))
        short = [(601, 10.0, 9.5, 9.6), (602, 9.9, 9.0, 9.1), (603, 9.6, 9.1, 9.5)]
        self.assertEqual(model.trailing_exits("short", 10.0, short, [5], [None], [603]), ([550], [603]), "short: 5% above the low of 9.00 is 9.45")
        self.assertEqual(model.trailing_exits("long", 0, bars, [5], [None], [604]), ([None], [None]))
        self.assertEqual(model.path("long", 10.0, bars, 5, None, 604, 1, model="trailing")[1][-1], 450)

    def test_an_exit_after_a_hold_and_one_of_your_own(self):
        raw = json.loads(json.dumps(BASE))
        raw["strategy"][0]["exit"] = {"model": "trailing", "stop_pct": 3, "hold_minutes": 30, "time": "15:00"}
        raw["strategy"][0]["exit_grid"] = {"holds": [10, 60]}
        st = config.parse(raw).strategies[0]
        self.assertEqual((st.exit_model, st.time_kind, st.times, st.exit.time, st.latest), ("trailing", "hold", (10.0, 30.0, 60.0), 30.0, 900))
        self.assertEqual(st.ends(600), [609, 629, 659])
        self.assertEqual(st.ends(880), [889, 899, 899], "never held past the clock time")
        self.assertEqual(st.exit_dict(), {"stop_pct": 3.0, "target_pct": None, "hold_minutes": 30.0})
        self.assertEqual(whatif.exit_index(st, {"hold_minutes": 60}), st.live_index + 1)
        for exit, text in (({"time": "14:00"}, "give hold_minutes, not time"), ({"hold_minutes": 45}, "not in the strategy's exit grid"), ({"hold_minutes": "soon"}, "whole number of minutes")):
            with self.assertRaisesRegex(config.ConfigError, text):
                whatif.exit_index(st, exit)
        clocked = config.parse(BASE).strategies[0]
        with self.assertRaisesRegex(config.ConfigError, "give time, not hold_minutes"):
            whatif.exit_index(clocked, {"hold_minutes": 30})
        for change, text in (({"exit": {"hold_minutes": 30}, "exit_grid": {"times": ["11:00"]}}, "use 'holds'"), ({"exit": {"time": "15:55"}, "exit_grid": {"holds": [30]}}, "use 'times'"),
                             ({"exit": {"hold_minutes": 2.5}}, "whole numbers of minutes"), ({"exit": {"time": "15:55", "model": "magic"}}, "exit model")):
            bad = json.loads(json.dumps(BASE)); bad["strategy"][0].update(change)
            with self.assertRaisesRegex(config.ConfigError, text):
                config.parse(bad)
        # an approved exit of a hold strategy is read back from approved.json
        (after,), notes = config.apply_entries((st,), [{"id": "p-1", "strategy": "S", "exit": {"stop_pct": None, "target_pct": None, "hold_minutes": 60}}])
        self.assertEqual(after.exit, config.Exit(None, None, 60.0))
        self.assertTrue(notes[0].endswith("exit stop None, target None, hold 60.0"), notes)
        # your own exit model, named in the configuration
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "signals.csv").write_text("id,time,strategy,symbol,price,outcome\na,2030-01-07T09:31:00,S,AAA,10,taken\n", encoding="utf-8")
            (tmp / "bars.csv").write_text("symbol,time,high,low,close\nAAA,2030-01-07T09:32:00,12,9,11\nAAA,2030-01-07T09:33:00,12,9,11\n", encoding="utf-8")
            own = json.loads(json.dumps(BASE)); own["strategy"][0]["exit"]["model"] = "test_workbench:flat_exit"
            own.update(workbench={"timezone": "America/New_York"}, sources={"signals": "signals.csv", "bars": "bars.csv"})
            (row,) = dataset.collect(config.parse(own, tmp))["rows"]
            self.assertEqual((row["gx"], row["xm"], row["p"]), ([0, 0], [572, 572], [115, [0]]))
            own["strategy"][0]["exit"]["model"] = "test_workbench:no_such"
            with self.assertRaisesRegex(ValueError, "cannot load the exit model"):
                dataset.collect(config.parse(own, tmp))

    def test_clock_times_follow_the_session(self):
        raw = json.loads(json.dumps(BASE))
        raw["workbench"] = {"timezone": "America/New_York", "session_rollover": "17:00"}
        raw["strategy"][0]["exit"] = {"time": "23:30"}
        raw["strategy"][0]["exit_grid"] = {"times": ["20:00", "09:00"]}
        raw["strategy"][0]["rule"].append({"key": "late", "column": "time", "op": "<=", "value": "21:30"})
        cfg = config.parse(raw)
        st = cfg.strategies[0]
        self.assertEqual((st.exit.time, st.times), (-30.0, (-240.0, -30.0, 540.0)), "the evening comes before the morning of its session")
        self.assertEqual(st.exit_dict(), {"stop_pct": None, "target_pct": None, "time": "23:30"})
        self.assertEqual(whatif.exit_index(st, {"time": "20:00"}), 0)
        late = st.rules[1].conditions[0]
        self.assertEqual((late.value, late.min, late.max), (-150.0, -270.0, -30.0))
        self.assertEqual(whatif.check_values(st, {"late": "22:00"}), {"late": -120.0})
        self.assertEqual(config.session_minute(1290, None), 1290)
        row = {"s": 0, "px": 5.0, "m": cfg.session(dt.datetime(2030, 1, 6, 21, 45, tzinfo=NY))[1], "v": {"spread_pct": 0.5}, "o": "late"}
        self.assertEqual((row["m"], whatif.outcome(st, row), whatif.outcome(st, row, {"late": -120.0})), (-135, "late", "taken"))

    def test_the_sample_proves_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=5, sessions=6)
            cfg = config.load(folder / "workbench.toml")
            st = cfg.strategy("Evening ladder")
            self.assertEqual((st.side, st.exit_model, st.time_kind, st.latest, cfg.rollover, st.rollover), ("long", "trailing", "hold", -30, 1020, 1020))
            data = dataset.collect(cfg)
            mine = [r for r in data["rows"] if cfg.strategies[r["s"]] is st]
            legs = collections.Counter(r["pos"] for r in mine)
            self.assertTrue(legs and set(legs.values()) == {3}, "three legs a position")
            for pos in legs:
                self.assertEqual(sorted(r.get("w", 1) for r in mine if r["pos"] == pos), [0.2, 0.3, 0.5])
                self.assertEqual(len({(r["d"], r["sym"]) for r in mine if r["pos"] == pos}), 1)
            self.assertTrue(all(-360 <= r["m"] < 0 for r in mine), "the evening before, in its own session")
            self.assertTrue(all("pos" not in r and r["m"] > 0 for r in data["rows"] if cfg.strategies[r["s"]] is not st))
            modelled = [r for r in mine if "gx" in r]
            self.assertTrue(modelled and {r["o"] for r in mine} >= {"taken", "range"})
            for r in modelled:
                for i, m in enumerate(r["xm"]):
                    self.assertTrue(r["m"] < m <= min(r["m"] + st.times[i % 3] - 1, -31), (r["m"], m))
                self.assertEqual(r["p"][1][-1], r["gx"][st.live_index])
            self.assertTrue(any(r["gx"][whatif.exit_index(st, {"stop_pct": 1.5})] != r["gx"][whatif.exit_index(st, {"stop_pct": None})] for r in modelled), "the trailing stop bites")
            e = whatif.evaluate(cfg, data, "Evening ladder", {"range": 1.0, "late": "22:30"}, {"hold_minutes": 180, "stop_pct": 5})
            self.assertEqual(e["exit"], {"stop_pct": 5.0, "target_pct": None, "hold_minutes": 180.0})
            self.assertGreater(e["newly_taken"], 0)
            names = {x["setting"] for x in whatif.sensitivity(cfg, data, "Evening ladder")["ranking"]}
            self.assertEqual(names, {"range", "late", "exit.stop_pct", "exit.hold_minutes"})
            # legs of one position count once against the cap on open positions
            taken = [r for r in mine if r["o"] == "taken" and "gx" in r]
            one = config.parse({**BASE, "account": {"max_positions": 1}})
            kept, skipped, _ = account.replay(cfg.__class__(**{**cfg.__dict__, "account": one.account}), taken)
            self.assertTrue(any(sum(1 for r in kept if r["pos"] == pos) > 1 for pos in legs), "a second leg joins its open position")
            doc = proposals.submit(cfg, data, "Evening ladder", None, {"hold_minutes": 30}, "shorter hold")
            proposals.decide(cfg, doc["id"], True, "me")
            self.assertEqual(config.load(folder / "workbench.toml").strategy("Evening ladder").exit.time, 30.0)
            if NODE:
                days = data["meta"]["sessions"]
                view = dict(s="Evening ladder", vals={"range": 1.0, "late": -90}, exit=whatif.exit_index(st, {"hold_minutes": 180, "stop_pct": 5}), **{"from": days[0], "to": days[-1]})
                got = run_page(dataset.render(data), "(() => { const st = S[state.s], rows = inRange(); return {v: state.verdict, now: total(st, rows.filter(r => r._w === 'taken')), kind: st.time_kind, "
                               "exits: ELEMENTS.exits.innerHTML, sens: state.sens.map(e => e.setting).sort()}; })()", view)
                self.assertEqual((round(got["now"]["after"], 2), got["now"]["priced"], round(got["v"]["difference"], 2)),
                                 (e["proposed"]["after_tax"], e["proposed"]["modelled"], e["real_or_noise"]["difference_after_tax"]))
                self.assertEqual((got["kind"], got["sens"]), ("hold", sorted(names)))
                self.assertTrue("Hold for" in got["exits"] and "Trailing stop" in got["exits"] and "180 minutes" in got["exits"])

    def test_the_trade_chart(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=5, sessions=4)
            toml = folder / "workbench.toml"
            cfg = config.load(toml)
            data = dataset.collect(cfg)
            rows = data["rows"]
            self.assertEqual(set(data["bars"]), {f"{r['d']}|{r['sym']}" for r in rows}, "every symbol-session with a signal keeps its bars")
            for r in rows:
                first, highs, lows, closes = data["bars"][f"{r['d']}|{r['sym']}"]
                minutes = first if isinstance(first, list) else list(range(first, first + len(highs)))
                self.assertTrue(len(minutes) == len(highs) == len(lows) == len(closes) and all(h >= c >= l for h, l, c in zip(highs, lows, closes)))
                self.assertTrue(minutes[0] <= r["m"] and ("xm" not in r or max(m for m in r["xm"] if m is not None) <= minutes[-1]), "from before the signal to past its last exit")
            self.assertIsInstance(data["bars"][f"{rows[0]['d']}|{rows[0]['sym']}"][0], int, "no minute missing: only the first is kept")
            base = toml.read_text(encoding="utf-8")
            for setting, want in (('chart = "taken"', {f"{r['d']}|{r['sym']}" for r in rows if r["o"] == "taken"}), ('chart = "none"', set())):
                toml.write_text(base + f"\n[model]\n{setting}\n", encoding="utf-8")
                self.assertEqual(set(dataset.collect(config.load(toml))["bars"]), want)
            notes = []
            toml.write_text(base + "\n[model]\nchart_max_bars = 2000\n", encoding="utf-8")
            few = dataset.collect(config.load(toml), notes.append)["bars"]
            self.assertTrue(0 < len(few) < len(data["bars"]) and sum(len(b[1]) for b in few.values()) <= 2000)
            self.assertTrue(all(any(r["o"] == "taken" for r in rows if f"{r['d']}|{r['sym']}" == k) for k in few), "taken signals come first")
            self.assertTrue(any("trade chart: minute bars kept for" in n for n in notes))
            with self.assertRaisesRegex(config.ConfigError, "chart"):
                config.parse({**BASE, "model": {"chart": "some"}})
            if not NODE:
                return
            page, days = dataset.render(data), data["meta"]["sessions"]
            look = "({trade: state.trade, head: ELEMENTS.tradehead.textContent, legs: ELEMENTS.tradelegs.innerHTML, note: ELEMENTS.tradenote.textContent, hidden: ELEMENTS.tradebox.hidden, day: state.rday})"
            gap, ladder = cfg.strategy("Gap fade"), cfg.strategy("Evening ladder")
            one = next(r for r in rows if cfg.strategies[r["s"]] is gap and r["o"] == "taken" and "gx" in r and "rt" in r and r["d"] == days[1])
            moved = whatif.exit_index(gap, {"stop_pct": 10})
            got = run_page(page, look, dict(s="Gap fade", exit=moved, open=one["id"], **{"from": days[0], "to": days[-1]}))
            self.assertEqual((got["hidden"], got["day"], len(got["trade"])), (False, one["d"], 1))
            leg = got["trade"][0]
            self.assertEqual((leg["id"], leg["m"], leg["live"][0], leg["live"][2], leg["now"][0], leg["now"][2], leg["real"]),
                             (one["id"], one["m"], one["xm"][gap.live_index], one["gx"][gap.live_index], one["xm"][moved], one["gx"][moved], one["rt"]))
            self.assertIn(leg["live"][1], ("stop", "time"))
            self.assertEqual(leg["live"][1] == "stop", one["gx"][gap.live_index] == -2000, "a fixed 20% stop is a loss of exactly 20%")
            self.assertTrue(one["sym"] in got["head"] and "What-if exit" in got["legs"] and "Real fill" in got["legs"])
            # a position entered in legs: all of them on one chart, the trailing stop named as such
            third = next(r for r in rows if cfg.strategies[r["s"]] is ladder and r.get("w") == 0.2)
            got = run_page(page, look, dict(s="Evening ladder", open=third["id"], **{"from": days[0], "to": days[-1]}))
            legs = sorted((r for r in rows if r.get("pos") == third["pos"]), key=lambda r: r["m"])
            self.assertEqual([t["id"] for t in got["trade"]], [r["id"] for r in legs])
            self.assertTrue(f"position {third['pos']} (3 legs)" in got["head"] and "◂" in got["legs"] and "What-if exit" not in got["legs"])
            whys = {t["live"][1] for r in rows if cfg.strategies[r["s"]] is ladder and "gx" in r
                    for t in run_page(page, "state.trade", dict(s="Evening ladder", open=r["id"], **{"from": days[0], "to": days[-1]})) if t["id"] == r["id"]}
            self.assertTrue(whys <= {"trailing stop", "time"} and "trailing stop" in whys, whys)
            self.assertEqual(run_page(page, "[ELEMENTS.tradebox.hidden, state.trade ?? null]", dict(s="Gap fade", open="no-such-signal")), [True, None])
            toml.write_text(base + '\n[model]\nchart = "none"\n', encoding="utf-8")
            bare = run_page(dataset.render(dataset.collect(config.load(toml))), look, dict(s="Gap fade", open=one["id"], **{"from": days[0], "to": days[-1]}))
            self.assertTrue(not bare["hidden"] and "No minute bars are kept" in bare["note"] and len(bare["trade"]) == 1)

    def test_a_jsonld_strategy_of_that_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "s.jsonld").write_text(json.dumps({"@type": "Strategy", "name": "J", "side": "long", "exit": {"model": "trailing", "stopPct": 3, "holdMinutes": 45},
                                                            "exitGrid": {"holds": [15]}}), encoding="utf-8")
            st = config.parse({"workbench": {"strategies": "s.jsonld"}, "sources": {"signals": "signals.csv"}}, tmp).strategies[0]
            self.assertEqual((st.exit_model, st.time_kind, st.times, st.latest), ("trailing", "hold", (15.0, 45.0), None))
            self.assertEqual(st.ends(600), [614, 644])


class Configuration(unittest.TestCase):
    def test_grid_always_holds_the_configured_exit(self):
        st = config.parse(BASE).strategies[0]
        self.assertEqual(st.stops, (20.0, None))
        self.assertEqual(st.targets, (None,))
        self.assertEqual(st.times, (955,))
        self.assertEqual(st.live_index, 0)
        self.assertEqual(st.governed, frozenset({"spread"}))

    def test_rule_passing_and_missing(self):
        rule = config.parse(BASE).strategies[0].rules[0]
        one = rule.conditions[0]
        self.assertEqual(one.id, "spread")
        self.assertTrue(one.passes(1.0) and not one.passes(1.01) and one.passes(None) and one.passes(3.0, 4.0))
        self.assertTrue(rule.passes({"spread_pct": 1.0}.get) and not rule.passes({"spread_pct": 2.0}.get))
        self.assertTrue(rule.passes({"spread_pct": 2.0}.get, {"spread": 2.5}))

    def test_a_rule_with_several_conditions(self):
        # (rvol >= 3 and gap >= 20) or float < 10
        raw = json.loads(json.dumps(BASE))
        raw["strategy"][0]["rule"] = [{"key": "screen", "label": "Screen", "condition": [
            {"key": "rvol", "column": "rvol", "op": ">=", "value": 3, "min": 0, "max": 10},
            {"key": "gap", "column": "gap", "op": ">=", "value": 20, "min": 0, "max": 100},
            {"key": "float", "column": "float", "op": "<", "value": 10, "min": 0, "max": 100, "group": 2, "missing": "fail"}]}]
        rule = config.parse(raw).strategies[0].rules[0]
        self.assertEqual([c.id for c in rule.conditions], ["screen.rvol", "screen.gap", "screen.float"])
        self.assertTrue(rule.passes({"rvol": 4, "gap": 30, "float": 50}.get))
        self.assertFalse(rule.passes({"rvol": 4, "gap": 10, "float": 50}.get))
        self.assertTrue(rule.passes({"rvol": 1, "gap": 10, "float": 5}.get))
        self.assertFalse(rule.passes({"rvol": 1, "gap": 10}.get), "no float figure fails its group")
        self.assertTrue(rule.passes({"rvol": 4, "gap": 10, "float": 50}.get, {"screen.gap": 5}))
        both = json.loads(json.dumps(raw)); both["strategy"][0]["rule"][0]["column"] = "x"
        with self.assertRaisesRegex(config.ConfigError, "not both"):
            config.parse(both)
        dotted = json.loads(json.dumps(BASE)); dotted["strategy"][0]["rule"][0]["key"] = "a.b"
        with self.assertRaisesRegex(config.ConfigError, "dot"):
            config.parse(dotted)

    def test_model_settings(self):
        cfg = config.parse(BASE)
        self.assertEqual((cfg.price_check, cfg.replay_step), (2.0, 5))
        self.assertEqual(config.parse({**BASE, "model": {"price_check": 0, "replay_step": 15}}).price_check, 0)
        for bad, text in (({"price_check": 1}, "price_check"), ({"replay_step": 2.5}, "replay_step")):
            with self.assertRaisesRegex(config.ConfigError, text):
                config.parse({**BASE, "model": bad})

    def test_errors_are_worded(self):
        for change, text in (({"strategy": []}, "at least one"), ({"workbench": {"timezone": "Mars/Base"}}, "time zone"),
                             ({"sources": {}}, "sources.signals")):
            with self.assertRaisesRegex(config.ConfigError, text):
                config.parse({**BASE, **change})
        bad = json.loads(json.dumps(BASE)); bad["strategy"][0]["rule"][0]["value"] = 9
        with self.assertRaisesRegex(config.ConfigError, "between min"):
            config.parse(bad)
        bad = json.loads(json.dumps(BASE)); del bad["strategy"][0]["exit"]["time"]
        with self.assertRaisesRegex(config.ConfigError, "needs a 'time'"):
            config.parse(bad)

    def test_session_rollover_puts_the_evening_in_the_next_day(self):
        cfg = config.parse({**BASE, "workbench": {"timezone": "America/New_York", "session_rollover": "21:00"}})
        self.assertEqual(cfg.session(dt.datetime(2030, 1, 6, 21, 30, tzinfo=NY)), ("2030-01-07", -150))
        self.assertEqual(cfg.session(dt.datetime(2030, 1, 7, 4, 0, tzinfo=NY)), ("2030-01-07", 240))
        plain = config.parse(BASE)
        self.assertEqual(plain.session(dt.datetime(2030, 1, 6, 21, 30, tzinfo=dt.timezone.utc)), ("2030-01-06", 1290))


class Packaging(unittest.TestCase):
    ROOT = Path(config.__file__).parent.parent.parent

    def test_a_python_with_no_time_zone_data_is_told_what_to_install(self):
        # what a Windows machine without the tzdata package does: every zone name is unknown
        real = config.ZoneInfo, config.zoneinfo.available_timezones

        def missing(name):
            raise config.zoneinfo.ZoneInfoNotFoundError(name)
        try:
            config.ZoneInfo, config.zoneinfo.available_timezones = missing, lambda: set()
            with self.assertRaisesRegex(config.ConfigError, r"not a known time zone name\. This Python has no time-zone data at all.*pip install tzdata"):
                config.parse({**BASE, "workbench": {"timezone": "America/New_York"}})
        finally:
            config.ZoneInfo, config.zoneinfo.available_timezones = real
        with self.assertRaises(config.ConfigError) as caught:        # with zone data present, a wrong name is only a wrong name
            config.parse({**BASE, "workbench": {"timezone": "Mars/Base"}})
        self.assertNotIn("tzdata", str(caught.exception))
        self.assertEqual(config.parse({**BASE, "workbench": {"timezone": "America/New_York"}}).timezone.key, "America/New_York")

    def test_what_the_package_declares(self):
        meta = tomllib.loads((self.ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(meta["dependencies"], ['tzdata; sys_platform == "win32"'], "the standard library, and Python's time-zone data where the system has none")
        self.assertEqual((meta["version"], meta["license"], meta["authors"]), (signal_workbench.__version__, "MIT", [{"name": "Signal Workbench contributors"}]))
        self.assertEqual(meta["readme"]["file"], "README.pypi.md")
        self.assertTrue(all(url.startswith("https://") for url in meta["urls"].values()) and {"Homepage", "Repository", "Demo", "Documentation", "Changelog", "Issues"} <= set(meta["urls"]))
        # nothing in the package imports anything but the standard library and itself
        allowed = set(sys.stdlib_module_names) | {"signal_workbench"}
        for file in (self.ROOT / "src" / "signal_workbench").glob("*.py"):
            for line in file.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*(?:from|import)\s+([A-Za-z_]\w*)", line)
                if m and not line.lstrip().startswith(("from .", "from . ")):
                    self.assertIn(m.group(1), allowed, f"{file.name}: {line.strip()}")
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"version-{signal_workbench.__version__}-", readme, "the README's version badge")
        self.assertNotRegex(readme, r"(?i)zero dependenc|no dependenc|dependencies-none")

    def test_the_description_shown_away_from_the_repository(self):
        spec = importlib.util.spec_from_file_location("pypi_readme", self.ROOT / "tools" / "pypi_readme.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        readme = (self.ROOT / "README.md").read_text(encoding="utf-8")
        shown = (self.ROOT / "README.pypi.md").read_text(encoding="utf-8")
        self.assertEqual(shown, tool.convert(readme), "README.pypi.md is out of date: run  python tools/pypi_readme.py")
        targets = re.findall(r'(?:src|href)="([^"]+)"', shown) + re.findall(r"\]\(([^)\s]+)\)", shown)
        self.assertGreater(len(targets), 25)
        for target in targets:
            self.assertRegex(target, r"^(https://|#)", "a path that leads nowhere away from the repository")
        self.assertNotIn("<picture>", shown)
        for name in re.findall(r"signal-workbench/images/([\w.-]+)", shown):
            self.assertTrue((self.ROOT / "docs" / "images" / name).exists(), name)
        for path in re.findall(r"signal-workbench/blob/main/([\w./-]+)", shown):
            self.assertTrue((self.ROOT / path).exists(), path)
        # and on GitHub every relative path of the README itself exists
        for path in re.findall(r'(?:src|srcset|href)="((?!https?:|#)[^"]+)"', readme) + re.findall(r"\]\(((?!https?:|#)[^)\s]+)\)", readme):
            self.assertTrue((self.ROOT / path).exists(), path)


class Times(unittest.TestCase):
    def test_formats(self):
        want = dt.datetime(2030, 1, 7, 14, 31, tzinfo=dt.timezone.utc)
        for text in ("2030-01-07T09:31:00-05:00", "2030-01-07T14:31:00Z", "2030-01-07 09:31:00", str(int(want.timestamp())),
                     str(int(want.timestamp()) * 1000), str(int(want.timestamp()) * 10**9)):
            self.assertEqual(parse_time(text, NY, "t"), want, text)
        with self.assertRaises(DataError):
            parse_time("yesterday", NY, "t")


class EndToEnd(unittest.TestCase):
    def test_sample_builds_a_page_that_agrees_with_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=3, sessions=4)
            cfg = config.load(folder / "workbench.toml")
            notes = []
            data = dataset.build(cfg, folder / "out.html", notes.append)
            page = (folder / "out.html").read_text(encoding="utf-8")
            self.assertNotIn(dataset.MARKER, page)
            self.assertIn('"rows":[', page)
            self.assertEqual(len(data["meta"]["sessions"]), 4)
            rows = data["rows"]
            self.assertTrue(all(("gx" in r) != ("mn" in r) for r in rows), "every signal is modelled or says why not")
            self.assertTrue(all("p" in r and r["p"][1][-1] == r["gx"][data["strategies"][r["s"]]["live"]] for r in rows if "gx" in r),
                            "the replay path ends on the configured exit's result")
            taken = [r for r in rows if r["o"] == "taken"]
            self.assertTrue(taken and all("real" in r or r["gap"] == {"n": r["gap"]["n"]} for r in taken if "gx" in r), "a real result, or counted as not filled")
            self.assertTrue(any("real" not in r for r in taken) and any("rt" in r and r["rt"][0] is not None for r in taken))
            for st in data["strategies"]:
                self.assertEqual(len(next(r for r in rows if data["strategies"][r["s"]] is st)["gx"]), len(st["stops"]) * len(st["targets"]) * len(st["times"]))
            # every logged outcome of the sample is consistent with its own rules at their configured values
            for r in rows:
                st = cfg.strategies[r["s"]]
                fails = [x.key for x in st.rules if not x.passes(lambda col: whatif.measure(r, col))]
                self.assertEqual(r["o"] in st.governed, bool(fails), r)
            self.assertEqual(cli.main(["validate", str(folder / "workbench.toml")]), 0)

    def test_price_check_weight_and_the_what_if_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "signals.csv").write_text(
                "id,time,strategy,symbol,price,outcome,weight,unmodelled,locked,if_cleared,spread_pct\n"
                "a,2030-01-07T09:31:00,S,AAA,10,taken,0.25,,,,0.5\n"
                "b,2030-01-07T09:31:00,S,AAA,100,taken,,,,,0.5\n"                   # ten times what traded: a bad feed price
                "c,2030-01-07T09:31:00,S,AAA,10,spread,,the level was never reached,yes,paused,3\n"
                "d,2030-01-07T09:31:00,S,BBB,10,taken,,,,,0.5\n", encoding="utf-8")   # no bars for BBB
            (tmp / "bars.csv").write_text("symbol,time,open,high,low,close,volume\nAAA,2030-01-07T09:31:00,10,10.2,9.9,10,100\n"
                                          "AAA,2030-01-07T09:32:00,10,10.1,9.0,9.5,100\n", encoding="utf-8")
            raw = {**BASE, "workbench": {"timezone": "America/New_York"}, "sources": {"signals": "signals.csv", "bars": "bars.csv"}}
            rows = {r["id"]: r for r in dataset.collect(config.parse(raw, tmp))["rows"]}
            self.assertEqual(rows["a"]["w"], 0.25)
            self.assertIn("gx", rows["a"])
            self.assertTrue("gx" not in rows["b"] and rows["b"]["mn"].startswith("signal price 100 is far"))
            self.assertEqual((rows["c"]["mn"], rows["c"]["lk"], rows["c"]["ic"]), ("the level was never reached", 1, "paused"))
            self.assertEqual(rows["d"]["mn"], "no minute bars after the signal")
            off = dataset.collect(config.parse({**raw, "model": {"price_check": 0}}, tmp))["rows"]
            self.assertIn("gx", next(r for r in off if r["id"] == "b"))

    def test_cli_reports_a_bad_config_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "w.toml"
            p.write_text("[workbench]\ntitle = 'x'\n", encoding="utf-8")
            self.assertEqual(cli.main(["build", str(p)]), 2)
            self.assertEqual(cli.main(["sample", tmp]), 2)          # the folder is not empty

    def test_an_adapter_can_be_named_by_module_and_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=1, sessions=2)
            text = (folder / "workbench.toml").read_text(encoding="utf-8").replace('[sources.signals]\npath = "signals.csv"',
                                                                                   '[sources.signals]\nadapter = "signal_workbench.sources:CsvSignals"\npath = "signals.csv"')
            (folder / "workbench.toml").write_text(text, encoding="utf-8")
            self.assertTrue(dataset.collect(config.load(folder / "workbench.toml"))["rows"])


class StrategyFiles(unittest.TestCase):
    RULE = {"key": "spread", "column": "spread_pct", "op": "<=", "value": 1.0, "min": 0, "max": 5}

    def test_toml_and_jsonld_files_give_the_same_strategy(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "s").mkdir()
            (tmp / "s" / "a.toml").write_text('name = "A"\nside = "short"\n[exit]\nstop_pct = 20\ntime = "15:55"\n[exit_grid]\nstops = [10]\n'
                                              '[[rule]]\nkey = "spread"\ncolumn = "spread_pct"\nop = "<="\nvalue = 1.0\nmin = 0\nmax = 5\n', encoding="utf-8")
            (tmp / "s" / "b.jsonld").write_text(json.dumps({"@context": "context.jsonld", "@type": "Strategy", "@id": "urn:x:b", "name": "B", "side": "short",
                                                            "exit": {"stopPct": 20, "time": "15:55"}, "exitGrid": {"stops": [10]}, "rule": [self.RULE]}), encoding="utf-8")
            cfg = config.parse({"workbench": {"strategies": ["s/*"]}, "sources": {"signals": "signals.csv"}}, tmp)
            a, b = cfg.strategies
            self.assertEqual((a.name, b.name), ("A", "B"))
            for field in ("side", "exit", "stops", "targets", "times", "rules", "notional"):
                self.assertEqual(getattr(a, field), getattr(b, field), field)
            self.assertEqual(a.stops, (10.0, 20.0, None))
            # inline strategies and files add up; a graph document holds several
            (tmp / "s" / "c.json").write_text(json.dumps({"@graph": [{"@type": "Strategy", "name": "C", "exit": {"time": "10:00"}},
                                                                     {"@type": "Exit", "time": "11:00"}]}), encoding="utf-8")
            both = config.parse({**BASE, "workbench": {"strategies": "s/*"}}, tmp)
            self.assertEqual([s.name for s in both.strategies], ["S", "A", "B", "C"])

    def test_problems_are_worded(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with self.assertRaisesRegex(config.ConfigError, "no file matches"):
                config.parse({**BASE, "workbench": {"strategies": ["nothing/*.toml"]}}, tmp)
            (tmp / "x.yaml").write_text("name: X", encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, "only .toml"):
                config.parse({**BASE, "workbench": {"strategies": ["x.yaml"]}}, tmp)
            (tmp / "bad.jsonld").write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(config.ConfigError, "not valid JSON"):
                config.parse({**BASE, "workbench": {"strategies": ["bad.jsonld"]}}, tmp)


class Graph(unittest.TestCase):
    def test_the_sample_as_a_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=3, sessions=2)
            self.assertTrue((folder / "strategies" / "breakout.jsonld").exists() and (folder / "strategies" / "context.jsonld").exists())
            cfg = config.load(folder / "workbench.toml")
            self.assertEqual([s.name for s in cfg.strategies], ["Gap fade", "Breakout", "Evening ladder"])
            data = dataset.collect(cfg)
            g = graph.triples(cfg, data, "urn:t:")
            typed = lambda cls: {s for s, p, o in g if p == graph.TYPE and o == graph.SW + cls}
            self.assertEqual(len(typed("Signal")), len(data["rows"]))
            self.assertEqual(len(typed("Strategy")), 3)
            self.assertEqual(len(typed("Condition")), 3 + 3 + 1 + 2)
            self.assertIn(("urn:t:strategy/Evening-ladder/exit", graph.SW + "holdMinutes", 90.0), g)
            self.assertTrue(any(p == graph.SW + "position" for s, p, o in g))
            # a signal stopped by a rule points at that rule's node
            stopped = next(r for r in data["rows"] if r["o"] == "momentum")
            self.assertIn(("urn:t:signal/" + stopped["id"], graph.SW + "outcome", "urn:t:strategy/Breakout/rule/momentum"), g)
            self.assertTrue(all(isinstance(o, graph.IRI) for s, p, o in g if p == graph.SW + "outcome"))
            # every property and class used is declared in the vocabulary
            vocabulary = (Path(graph.__file__).parent / "ontology" / "signal-workbench.ttl").read_text(encoding="utf-8")
            used = {p for s, p, o in g if p.startswith(graph.SW)} | {str(o) for s, p, o in g if p == graph.TYPE}
            for term in used:
                self.assertRegex(vocabulary, r"(?m)^sw:" + term[len(graph.SW):] + r" a owl:", term)
            # both writers, and the same node count in each
            self.assertEqual(cli.main(["graph", str(folder / "workbench.toml"), "-o", str(folder / "g.ttl"), "--base", "urn:t:"]), 0)
            self.assertEqual(cli.main(["graph", str(folder / "workbench.toml"), "-o", str(folder / "g.jsonld")]), 0)
            turtle = (folder / "g.ttl").read_text(encoding="utf-8")
            self.assertIn("<urn:t:strategy/Breakout/rule/momentum>", turtle)
            self.assertIn('sw:firedAt "2030-01-', turtle)
            doc = json.loads((folder / "g.jsonld").read_text(encoding="utf-8"))
            self.assertEqual(len(doc["@graph"]), len({s for s, p, o in g}))
            self.assertEqual(cli.main(["graph", str(folder / "workbench.toml"), "-o", str(folder / "g.xml")]), 2)
            self.assertEqual(cli.main(["ontology", str(folder / "vocab")]), 0)
            self.assertTrue((folder / "vocab" / "signal-workbench.ttl").exists())

    def test_the_namespace_and_what_is_published(self):
        self.assertEqual(graph.SW, "https://w3id.org/signal-workbench/ns#")
        root = Path(graph.__file__).parent.parent.parent
        for file in [*root.glob("src/**/*.py"), *root.glob("src/**/*.ttl"), *root.glob("src/**/*.jsonld"), *root.glob("docs/*.md"), root / "README.md"]:
            text = file.read_text(encoding="utf-8")
            self.assertTrue("signal-workbench.invalid/ns" not in text or file.name == "graph.md", f"{file.name} still names the placeholder namespace")
        turtle = (root / "src" / "signal_workbench" / "ontology" / "signal-workbench.ttl").read_text(encoding="utf-8")
        for part in ("<https://w3id.org/signal-workbench/ns> a owl:Ontology", 'vann:preferredNamespaceUri "https://w3id.org/signal-workbench/ns#"', 'vann:preferredNamespacePrefix "sw"',
                     "dcterms:license <https://spdx.org/licenses/MIT>", "dcterms:title", f'owl:versionInfo "{signal_workbench.__version__}"'):
            self.assertIn(part, turtle)
        context = json.loads((root / "src" / "signal_workbench" / "ontology" / "context.jsonld").read_text(encoding="utf-8"))
        self.assertEqual(context["@context"]["sw"], graph.SW)
        # what goes on the project's pages: the demo and the vocabulary, built together so neither is dropped
        spec = importlib.util.spec_from_file_location("build_pages", root / "tools" / "build_pages.py")
        pages = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pages)
        found = pages.terms(turtle)
        declared = set(re.findall(r"(?m)^sw:(\w+) a owl:", turtle))
        self.assertEqual({t[0] for t in found}, declared)
        self.assertTrue(len(declared) > 50 and all(t[2] for t in found))
        with tempfile.TemporaryDirectory() as tmp:
            built = pages.build(tmp)
            self.assertEqual([f for f in built if not f.startswith("images/")], [".nojekyll", "index.html", "ns/context.jsonld", "ns/index.html", "ns/signal-workbench.ttl"])
            self.assertEqual({f[7:] for f in built if f.startswith("images/")}, {p.name for p in (root / "docs" / "images").iterdir()})
            page = (Path(tmp) / "ns" / "index.html").read_text(encoding="utf-8")
            for name in declared:
                self.assertIn(f'id="{name}"', page)
            self.assertTrue("https://w3id.org/signal-workbench/ns#" in page and 'href="signal-workbench.ttl"' in page and 'href="context.jsonld"' in page)
            self.assertNotRegex(page, r"<script|<link |src=")
            self.assertEqual((Path(tmp) / "ns" / "signal-workbench.ttl").read_text(encoding="utf-8"), turtle)
            self.assertIn('"rows":[', (Path(tmp) / "index.html").read_text(encoding="utf-8"))

    def test_turtle_terms(self):
        g = [("urn:a", graph.TYPE, graph.IRI(graph.SW + "Signal")), ("urn:a", graph.SW + "detail", 'say "hi"\nnow'), ("urn:a", graph.SW + "price", 2.0),
             ("urn:a", graph.SW + "order", 3), ("urn:a", graph.SW + "locked", True), ("urn:a", graph.SW + "measure", graph.IRI("_:m1")),
             ("_:m1", graph.SW + "value", 1e-7), ("urn:a", graph.SW + "date", graph.Lit("2030-01-07", graph.XSD + "date"))]
        text = graph.to_turtle(g)
        for part in ('<urn:a>\n    a sw:Signal', 'sw:detail "say \\"hi\\"\\nnow"', "sw:price 2.0", "sw:order 3", "sw:locked true", "sw:measure _:m1",
                     "_:m1\n    sw:value 1e-07", 'sw:date "2030-01-07"^^xsd:date'):
            self.assertIn(part, text)


class WhatIf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = sample.write(Path(self.tmp.name) / "p", seed=5, sessions=6)
        self.cfg = config.load(self.folder / "workbench.toml")
        self.data = dataset.collect(self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_change_repeats_the_log(self):
        for row in self.data["rows"]:
            self.assertEqual(whatif.outcome(self.cfg.strategies[row["s"]], row), row["o"])
        e = whatif.evaluate(self.cfg, self.data, "Gap fade")
        self.assertEqual((e["newly_taken"], e["newly_stopped"], e["changed"]), (0, 0, {}))
        self.assertEqual(e["as_logged"], e["proposed"])
        self.assertEqual(e["real_or_noise"]["verdict"], "no_change")

    def test_a_loosened_rule_lets_through_only_what_passes_the_others(self):
        st = self.cfg.strategy("Gap fade")
        e = whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": 4})
        v = e["real_or_noise"]
        self.assertIn(v["verdict"], ("better", "worse", "noise", "insufficient_data"))
        self.assertAlmostEqual(v["difference_after_tax"], e["proposed"]["after_tax"] - e["as_logged"]["after_tax"], places=1)
        self.assertEqual(v["sessions"], e["sessions_scored"])
        self.assertTrue(v["interval_95"][0] <= v["interval_95"][1] and v["sentence"])
        stopped = [r for r in self.data["rows"] if r["o"] == "spread" and self.cfg.strategies[r["s"]] is st]
        self.assertTrue(stopped and 0 < e["newly_taken"] <= len(stopped))
        for row in stopped:                                   # a signal the spread rule stopped never met the fee rule: it is tested now
            fee_ok = row.get("v", {}).get("fee_pct", 0) <= 1.5
            self.assertEqual(whatif.outcome(st, row, {"spread": 4}), ("taken" if fee_ok else "fee_cap") if row["v"]["spread_pct"] <= 4 else "spread")
        tight = whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": 0.1})
        self.assertTrue(tight["newly_stopped"] > 0 and tight["newly_taken"] == 0)
        self.assertEqual(sum(tight["changed"].values()), tight["newly_stopped"] + sum(n for k, n in tight["changed"].items() if not k.startswith("taken")))

    @needs_node
    def test_the_page_agrees_with_python(self):
        """The page's own script, run on the sample: totals and the verdict of a what-if equal Python's."""
        page = dataset.render(self.data)
        days = self.data["meta"]["sessions"]
        for name, values, exit in (("Gap fade", {"spread": 4.0}, None), ("Gap fade", {"fee_cap": 0.5}, {"stop_pct": 40}), ("Breakout", {"momentum.gap": 10.0}, None)):
            st = self.cfg.strategy(name)
            view = dict(s=name, vals=values, **{"from": days[0], "to": days[-1]}, **({"exit": whatif.exit_index(st, exit)} if exit else {}))
            got = run_page(page, "(() => { const st = S[state.s], rows = inRange(); return {v: state.verdict, "
                           "logged: total(st, rows.filter(r => r.o === 'taken'), st.live), now: total(st, rows.filter(r => r._w === 'taken'))}; })()", view)
            want = whatif.evaluate(self.cfg, self.data, name, values, exit)
            for side, key in (("logged", "as_logged"), ("now", "proposed")):
                self.assertEqual((got[side]["priced"], round(got[side]["after"], 2)), (want[key]["modelled"], want[key]["after_tax"]), (name, side))
            rows = [r for r in self.data["rows"] if r["s"] == self.cfg.strategies.index(st)]
            was, now = [r for r in rows if r["o"] == "taken"], [r for r in rows if whatif.outcome(st, r, values) == "taken"]
            pairs = whatif.paired(self.cfg, st, was, now, whatif.exit_index(st, exit), sorted({r["d"] for r in rows}))
            self.assertEqual(got["v"], stats.numbers(pairs, self.cfg.tax_rate), name)
            nets = [[p[0] - p[1] for p in pairs], [p[2] - p[3] for p in pairs]]
            self.assertEqual(run_page(page, "[state.risk.a, state.risk.b]", view), [stats.risk(n) for n in nets], name)
            for key, n in zip(("as_logged", "proposed"), nets):
                self.assertEqual((want[key]["max_drawdown"], want[key]["cvar_95"], want[key]["tail_sessions"]),
                                 (round(stats.risk(n)["max_drawdown"], 2), round(stats.risk(n)["cvar_95"], 2), 1))
        self.assertEqual(run_page(page, "state.tried.size", view), 1)
        self.assertEqual(run_page(page, "state.tried.size"), 0, "the configured setting is not counted")

    @needs_node
    def test_every_session_on_one_clock(self):
        """One line per session against the time of day: each ends on its session's total, and the ends add up."""
        page, days = dataset.render(self.data), self.data["meta"]["sessions"]
        look = ("(() => { const C = state.clock, n = C.slots.length - 1; return {slots: C.slots, days: C.days, endA: C.days.map(d => C.a[d][n]), endB: C.days.map(d => C.b[d][n]), "
                "sumA: C.sumA[n], sumB: C.sumB[n], startB: C.days.map(d => C.b[d][0]), midSum: C.sumB[Math.floor(n / 2)], midEach: C.days.map(d => C.b[d][Math.floor(n / 2)]), "
                "mode: state.clockMode, show: state.clockShow, pick: state.clockPick, note: ELEMENTS.clocknote.textContent, table: ELEMENTS.clocktable.innerHTML, "
                "pickers: ELEMENTS.clockpickwrap.hidden, step: STEP}; })()")
        for name, values in (("Gap fade", {"spread": 4.0}), ("Breakout", {"momentum.gap": 10.0}), ("Evening ladder", {"range": 1.0})):
            st = self.cfg.strategy(name)
            got = run_page(page, look, dict(s=name, vals=values, lines="each", day=days[1], **{"from": days[0], "to": days[-1]}))
            rows = [r for r in self.data["rows"] if self.cfg.strategies[r["s"]] is st and "gx" in r]
            self.assertEqual(got["slots"], list(range(got["slots"][0], got["slots"][-1] + 1)), "one mark after another")
            for side, pick in (("endA", lambda r: r["o"] == "taken"), ("endB", lambda r: whatif.outcome(st, r, values) == "taken")):
                for day, end in zip(got["days"], got[side]):
                    gross, fees, _ = whatif.sums(self.cfg, st, [r for r in rows if r["d"] == day and pick(r)])
                    self.assertAlmostEqual(end, gross - fees, places=6, msg=(name, side, day))
            self.assertAlmostEqual(sum(got["endA"]), got["sumA"], places=6)
            self.assertAlmostEqual(sum(got["endB"]), got["sumB"], places=6)
            self.assertAlmostEqual(sum(got["midEach"]), got["midSum"], places=6, msg="and at every time of day on the way")
            self.assertAlmostEqual(got["sumB"], whatif.evaluate(self.cfg, self.data, name, values)["proposed"]["net"], places=2)
            self.assertTrue(all(v == 0 for v in got["startB"]), "nothing is open at the first mark")
            self.assertEqual((got["mode"], got["show"], got["pick"], got["pickers"]), ("each", "b", days[1] if days[1] in got["days"] else None, False))
            self.assertTrue("ends add up to" in got["note"] and f"All {len(got['days'])}" in got["table"])
            evening = name == "Evening ladder"                   # its session starts the evening before: the marks run up to midnight
            self.assertEqual((got["slots"][0] < 0, got["slots"][-1] * got["step"] <= 0), (evening, evening))
        both = run_page(page, look, dict(s="Gap fade", show="logged", **{"from": days[2], "to": days[2]}))
        self.assertEqual((both["mode"], both["show"], both["days"], both["pickers"]), ("sum", "a", [days[2]], True))
        self.assertIn("the session", both["note"])

    def test_marks_and_stopped_without_a_figure(self):
        st = self.cfg.strategy("Gap fade")
        base = {"s": 0, "px": 5.0, "v": {"spread_pct": 3.0, "fee_pct": 0.5}}
        self.assertEqual(whatif.outcome(st, {**base, "o": "spread"}, {"spread": 4}), "taken")
        self.assertEqual(whatif.outcome(st, {**base, "o": "spread", "ic": "paused"}, {"spread": 4}), "paused")
        self.assertEqual(whatif.outcome(st, {**base, "o": "spread", "lk": 1}, {"spread": 4}), "spread")
        self.assertEqual(whatif.outcome(st, {**base, "o": "no_shares"}, {"spread": 4}), "no_shares")
        self.assertEqual(whatif.outcome(st, {"s": 0, "px": 5.0, "v": {"fee_pct": 0.5}, "o": "spread"}, {"spread": 4}), "spread")
        self.assertEqual(whatif.outcome(st, {**base, "o": "taken"}, hold=False), "spread", "without holding, today's value decides")

    def test_warns_about_what_a_total_hides(self):
        st = self.cfg.strategy("Gap fade")
        self.assertNotIn("warnings", whatif.evaluate(self.cfg, self.data, "Gap fade"), "nothing changed: nothing to warn about")
        early = whatif.exit_index(st, {"time": "13:00"})
        n = len(st.stops) * len(st.targets) * len(st.times)
        full, cut = [100] * n, [None if i == early else 100 for i in range(n)]
        quoted = {"spread_pct": 0.5, "fee_pct": 0.2}
        logged = [{"s": 0, "o": "taken", "gx": full, "v": quoted}, {"s": 0, "o": "taken", "gx": cut, "v": quoted}]
        new = [{"s": 0, "o": "spread", "gx": full, "v": {"fee_pct": 0.2}}, {"s": 0, "o": "spread", "gx": full, "v": {}},
               {"s": 0, "o": "spread", "gx": full, "v": quoted}, {"s": 0, "o": "spread", "mn": "no bars", "v": {}}]
        self.assertEqual(whatif.warnings(self.cfg, st, logged, logged, st.live_index), [])
        left = whatif.warnings(self.cfg, st, logged, logged, early)
        self.assertEqual(len(left), 1)
        self.assertIn("1 of the 2 signals taken in the what-if have no result under this exit", left[0])
        costs = whatif.warnings(self.cfg, st, logged, logged + new, st.live_index)
        self.assertEqual(len(costs), 2)
        self.assertIn("2 of the 3 newly taken signals carry no spread figure (spread_pct)", costs[0])
        self.assertIn("1 of the 3 newly taken signals carry no fee figure (fee_pct)", costs[1])
        # on the sample: every taken signal that loses its result under the earlier close is counted, and the total leaves it out
        e = whatif.evaluate(self.cfg, self.data, "Gap fade", exit={"time": "13:00"})
        gone = [r for r in self.data["rows"] if r["s"] == self.cfg.strategies.index(st) and r["o"] == "taken" and "gx" in r
                and r["gx"][early] is None and r["gx"][st.live_index] is not None]
        self.assertTrue(gone, "the sample has signals after 13:00")
        self.assertIn(f"{len(gone)} of the", e["warnings"][0])
        self.assertEqual(e["proposed"]["modelled"], e["as_logged"]["modelled"] - len(gone))

    def test_bad_requests_are_worded(self):
        for values, exit, text in (({"nope": 1}, None, "no threshold"), ({"spread": 99}, None, "outside the range"), ({"spread": "1"}, None, "expected a number"),
                                   (None, {"stop_pct": 33}, "not in the strategy's exit grid"), (None, {"stop": 10}, "unknown key")):
            with self.assertRaisesRegex(config.ConfigError, text):
                whatif.evaluate(self.cfg, self.data, "Gap fade", values, exit)
        with self.assertRaisesRegex(config.ConfigError, "no strategy named"):
            whatif.evaluate(self.cfg, self.data, "Nope")
        e = whatif.evaluate(self.cfg, self.data, "Gap fade", exit={"stop_pct": None, "time": "13:00"})
        self.assertEqual(e["exit"], {"stop_pct": None, "target_pct": None, "time": "13:00"})

    def test_propose_decide_and_the_next_build(self):
        toml = str(self.folder / "workbench.toml")
        with self.assertRaisesRegex(config.ConfigError, "reason"):
            proposals.submit(self.cfg, self.data, "Gap fade", {"spread": 2.0})
        with self.assertRaisesRegex(config.ConfigError, "changes nothing"):
            proposals.submit(self.cfg, self.data, "Gap fade", {"spread": 1.0}, reason="same")
        doc = proposals.submit(self.cfg, self.data, "Gap fade", {"spread": 2.0}, {"stop_pct": 40}, "wider spread, wider stop", "test agent")
        self.assertEqual((doc["status"], doc["changes"], doc["configured"], doc["exit"]["stop_pct"]), ("proposed", {"spread": 2.0}, {"spread": 1.0}, 40.0))
        self.assertEqual(doc["evidence"]["sessions_scored"], 6)
        self.assertEqual(config.load(toml).strategy("Gap fade").rules[1].conditions[0].value, 1.0, "a proposal alone changes nothing")
        other = proposals.submit(self.cfg, self.data, "Breakout", {"momentum.gap": 10}, reason="lower gap")
        self.assertEqual(cli.main(["proposals", toml]), 0)
        self.assertEqual(cli.main(["proposals", toml, "approve"]), 2)                         # no id
        self.assertEqual(cli.main(["proposals", toml, "reject", other["id"], "--note", "not convinced"]), 0)
        self.assertEqual(cli.main(["proposals", toml, "approve", doc["id"], "--by", "me"]), 0)
        self.assertEqual(cli.main(["proposals", toml, "approve", doc["id"]]), 2)              # already decided
        self.assertEqual([d["status"] for d in proposals.read_all(self.cfg)].count("approved"), 1)
        after = config.load(toml)
        st = after.strategy("Gap fade")
        self.assertEqual((st.rules[1].conditions[0].value, st.exit.stop_pct), (2.0, 40.0))
        self.assertEqual(after.strategy("Breakout").rules[0].conditions[1].value, 20.0, "the rejected one is not applied")
        self.assertTrue(any("applied to 'Gap fade'" in note for note in after.applied))
        off = (self.folder / "workbench.toml").read_text(encoding="utf-8") + "\n[agents]\napply_approved = false\n"
        (self.folder / "workbench.toml").write_text(off, encoding="utf-8")
        self.assertEqual(config.load(toml).strategy("Gap fade").rules[1].conditions[0].value, 1.0)


    def test_forward_ledger_splits_seen_from_since(self):
        toml = str(self.folder / "workbench.toml")
        days = self.data["meta"]["sessions"]
        early = dict(self.data, rows=[r for r in self.data["rows"] if r["d"] <= days[3]])      # what the proposer could see
        self.assertEqual(proposals.forward(config.load(toml, approved=False), self.data)["approved"], [])
        doc = proposals.submit(self.cfg, early, "Gap fade", {"spread": 2.0}, {"stop_pct": 40}, "wider spread, wider stop")
        proposals.decide(self.cfg, doc["id"], True, "me")
        base = config.load(toml, approved=False)
        self.assertEqual(base.strategy("Gap fade").rules[1].conditions[0].value, 1.0)
        (one,) = proposals.forward(base, self.data)["approved"]
        self.assertEqual((one["id"], one["seen_to"], one["changes"]), (doc["id"], doc["evidence"]["last"], {"spread": 2.0}))
        ev = doc["evidence"]
        self.assertEqual(one["seen"]["sessions"], ev["sessions_scored"])
        self.assertAlmostEqual(one["seen"]["difference"], ev["proposed"]["after_tax"] - ev["as_logged"]["after_tax"], places=2)
        whole = whatif.evaluate(base, self.data, "Gap fade", {"spread": 2.0}, {"stop_pct": 40})
        self.assertEqual(one["seen"]["sessions"] + one["since"]["sessions"], whole["sessions_scored"])
        self.assertTrue(one["since"]["sessions"] > 0)
        self.assertEqual(one["seen"]["newly_taken"] + one["since"]["newly_taken"], whole["newly_taken"])
        # a second change is scored against the first, already in force
        now = config.load(toml)
        two = proposals.submit(now, self.data, "Gap fade", {"spread": 3.0}, reason="wider still")
        proposals.decide(now, two["id"], True, "me")
        second = proposals.forward(base, self.data)["approved"][1]
        self.assertEqual(second["since"]["sessions"], 0)
        self.assertAlmostEqual(second["seen"]["difference"], two["evidence"]["proposed"]["after_tax"] - two["evidence"]["as_logged"]["after_tax"], places=2)
        self.assertEqual(cli.main(["proposals", toml, "forward"]), 0)

    def test_trials_are_counted_once_each(self):
        st = self.cfg.strategy("Gap fade")
        self.assertIsNone(trials.key(st, {"spread": 1.0}, st.live_index), "the configured setting is not a trial")
        self.assertEqual(trials.key(st, {"spread": 2.0, "fee_cap": 1.5}, st.live_index), trials.key(st, {"spread": 2.0}, st.live_index))
        self.assertNotEqual(trials.key(st, {"spread": 2.0}, st.live_index), trials.key(st, {"spread": 2.0}, st.live_index + 1))
        memory = {}
        self.assertEqual(trials.add(self.cfg, st, [({"spread": 2.0}, st.live_index), ({"spread": 2.0}, st.live_index), ({}, st.live_index)], memory), 1)
        self.assertEqual(trials.add(self.cfg, st, [({"spread": 3.0}, st.live_index)], memory), 2)
        self.assertEqual(trials.count(self.cfg, st, memory)[0], 2)
        self.assertFalse((self.folder / "proposals").exists(), "counting in memory writes nothing")
        self.assertEqual(trials.add(self.cfg, st, [({"spread": 2.0}, st.live_index)]), 1)
        self.assertEqual(trials.count(self.cfg, st)[0], 1)
        self.assertEqual(trials.count(self.cfg, self.cfg.strategy("Breakout")), (0, None))
        doc = proposals.submit(self.cfg, self.data, "Gap fade", {"spread": 3.0}, reason="wider")
        self.assertEqual((doc["trials"]["tried"], trials.count(self.cfg, st)[0]), (2, 2))
        self.assertEqual(doc["trials"]["difference_after_tax"], doc["evidence"]["real_or_noise"]["difference_after_tax"])
        self.assertIn("settings have been tried", proposals.summary(doc)["trials"]["reading"])
        self.assertEqual(doc["status"], "proposed", "the count is information: it never refuses a proposal")
        (self.folder / "proposals" / "trials.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(trials.count(self.cfg, st)[0], 0, "a damaged count file is read past")

    def test_the_account_block_of_a_what_if(self):
        self.assertEqual((self.cfg.account.daily_loss, self.cfg.account.max_positions, self.cfg.account.max_gross), (150.0, 4, None))
        same = whatif.evaluate(self.cfg, self.data, "Gap fade")["account"]
        self.assertEqual(same["as_logged"], same["proposed"])
        taken = [r for r in self.data["rows"] if r["o"] == "taken"]
        self.assertEqual(same["as_logged"], account.compare(self.cfg, taken))
        self.assertTrue(same["as_logged"]["turned_away"], "the sample's limits bite somewhere")
        self.assertEqual(same["as_logged"]["signals"], sum(1 for r in taken if "gx" in r), "every strategy is in the one account")
        wide = whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": 4}, {"stop_pct": 40})
        self.assertEqual(wide["account"]["as_logged"], same["as_logged"])
        self.assertGreater(wide["account"]["proposed"]["signals"], same["as_logged"]["signals"])
        a = wide["account"]["proposed"]
        self.assertAlmostEqual(a["difference"], a["after_tax_with_limits"] - a["after_tax_without_limits"], places=2)
        # the sample is consistent: every exit minute comes after its signal and before the time exit
        for r in self.data["rows"]:
            if "gx" in r:
                st = self.cfg.strategies[r["s"]]
                ends = st.ends(r["m"])
                self.assertTrue(all((g is None) == (m is None) and (m is None or r["m"] < m <= ends[i % len(ends)]) for i, (g, m) in enumerate(zip(r["gx"], r["xm"]))))

    @needs_node
    def test_the_page_replays_the_account_the_same_way(self):
        days = self.data["meta"]["sessions"]
        st = self.cfg.strategy("Gap fade")
        view = dict(s="Gap fade", vals={"spread": 4.0}, exit=whatif.exit_index(st, {"stop_pct": 40}), **{"from": days[0], "to": days[-1]})
        got = run_page(dataset.render(self.data), "state.account", view)
        want = whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": 4.0}, {"stop_pct": 40})["account"]
        for side, key in (("a", "as_logged"), ("b", "proposed")):
            g, w = got[side], want[key]
            self.assertEqual((g["signals"], g["kept"], round(g["without"], 2), round(g["within"], 2), g["halts"], {k: (v["signals"], round(v["net"], 2)) for k, v in g["turned"].items()}),
                             (w["signals"], w["kept"], w["after_tax_without_limits"], w["after_tax_with_limits"], w["sessions_stopped_by_daily_loss"],
                              {k: (v["signals"], v["net"]) for k, v in w["turned_away"].items()}), key)

    def test_sensitivity_ranks_the_settings(self):
        out = whatif.sensitivity(self.cfg, self.data, "Gap fade")
        names = [e["setting"] for e in out["ranking"]]
        self.assertEqual(set(names), {"price_floor", "spread", "fee_cap", "exit.stop_pct", "exit.target_pct", "exit.time"})
        self.assertEqual([e["moves"] for e in out["ranking"]], sorted((e["moves"] for e in out["ranking"]), reverse=True))
        spread = next(e for e in out["ranking"] if e["setting"] == "spread")
        self.assertEqual((spread["configured"], spread["current"], spread["kind"]), (1.0, 1.0, "threshold"))
        self.assertIn(1.0, [p["value"] for p in spread["points"]])
        for p in spread["points"]:                              # every point is what evaluate() says for that value
            self.assertEqual(p["after_tax"], whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": p["value"]})["proposed"]["after_tax"])
        best = whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": spread["best"]})
        self.assertEqual((spread["best_after_tax"], spread["verdict"], spread["interval_95"]),
                         (best["proposed"]["after_tax"], best["real_or_noise"]["verdict"], best["real_or_noise"]["interval_95"]))
        self.assertEqual(spread["best_after_tax"], max(p["after_tax"] for p in spread["points"]))
        stop = next(e for e in out["ranking"] if e["setting"] == "exit.stop_pct")
        self.assertEqual(([p["value"] for p in stop["points"]], stop["configured"]), ([10.0, 20.0, 40.0, None], 20.0))
        self.assertEqual(stop["best_after_tax"], whatif.evaluate(self.cfg, self.data, "Gap fade", exit={"stop_pct": stop["best"]})["proposed"]["after_tax"])
        clocks = next(e for e in out["ranking"] if e["setting"] == "exit.time")
        self.assertEqual(clocks["configured"], "15:55")
        # the other settings stand where the caller put them
        moved = whatif.sensitivity(self.cfg, self.data, "Gap fade", {"spread": 3.0}, {"stop_pct": 40})
        fee = next(e for e in moved["ranking"] if e["setting"] == "fee_cap")
        self.assertEqual(fee["points"][0]["after_tax"], whatif.evaluate(self.cfg, self.data, "Gap fade", {"spread": 3.0, "fee_cap": fee["points"][0]["value"]},
                                                                         {"stop_pct": 40})["proposed"]["after_tax"])
        self.assertEqual(whatif.sweep(0.1, 4, 0.1, 1.0), [0.1, 0.6, 1.0, 1.1, 1.6, 2.1, 2.5, 3.0, 3.5, 4.0])
        self.assertEqual(whatif.sweep(0, 10, 5, 7.0, 3), [0.0, 5.0, 7.0, 10.0])

    @needs_node
    def test_the_page_ranks_the_settings_the_same_way(self):
        days = self.data["meta"]["sessions"]
        st = self.cfg.strategy("Gap fade")
        for values, exit in (({}, None), ({"spread": 3.0}, {"stop_pct": 40})):
            view = dict(s="Gap fade", vals=values, **{"from": days[0], "to": days[-1]}, **({"exit": whatif.exit_index(st, exit)} if exit else {}))
            got = run_page(dataset.render(self.data), "state.sens.map(e => ({setting: e.setting, moves: e.moves, best: e.best, after: e.bestAfter, verdict: e.v.verdict, low: e.v.low}))", view)
            want = whatif.sensitivity(self.cfg, self.data, "Gap fade", values, exit)["ranking"]
            self.assertEqual([e["setting"] for e in got], [e["setting"] for e in want])
            for g, w in zip(got, want):
                self.assertEqual((round(g["moves"], 2), g["best"], round(g["after"], 2), g["verdict"], None if g["low"] is None else round(g["low"], 2)),
                                 (w["moves"], w["best"], w["best_after_tax"], w["verdict"], (w["interval_95"] or [None])[0]), w["setting"])
        self.assertEqual(run_js("[sweep(0.1, 4, 0.1, 1.0), sweep(0, 10, 5, 7.0, 3), sweep(510, 750, 5, 630)]", None),
                         [whatif.sweep(0.1, 4, 0.1, 1.0), whatif.sweep(0, 10, 5, 7.0, 3), whatif.sweep(510, 750, 5, 630)])

    def hold(self, n=2):
        toml = self.folder / "workbench.toml"
        toml.write_text(toml.read_text(encoding="utf-8") + f"\n[model]\nhold_back = {n}\n", encoding="utf-8")
        return config.load(toml)

    def test_hold_back_closes_the_last_sessions_to_what_ifs(self):
        cfg = self.hold(2)
        notes = []
        full, data = dataset.collect(cfg, reveal=True), dataset.collect(cfg, notes.append)
        days = data["meta"]["sessions"]
        self.assertEqual((data["meta"]["held_back"], data["meta"]["revealed"], full["meta"]["revealed"]), (days[-2:], False, True))
        self.assertTrue(any("held back: the last 2 session(s)" in n for n in notes))
        st = cfg.strategy("Gap fade")
        for r in data["rows"]:
            if r["d"] in days[-2:]:
                self.assertEqual(r["hb"], 1)
                live = cfg.strategies[r["s"]].live_index
                if r["o"] == "taken":
                    self.assertTrue(all(v is None for i, v in enumerate(r.get("gx", ())) if i != live), "a taken signal keeps the configured exit only")
                else:
                    self.assertTrue("gx" not in r and "p" not in r, "a signal not taken there has nothing to score")
            else:
                self.assertNotIn("hb", r)
        self.assertEqual([r for r in full["rows"] if "hb" not in r], [r for r in data["rows"] if "hb" not in r])
        self.assertTrue(any("gx" in r and r["o"] != "taken" for r in full["rows"] if r.get("hb")), "revealed, they are whole")
        e = whatif.evaluate(cfg, data, "Gap fade", {"spread": 4})
        self.assertEqual((e["sessions_scored"], e["last"], e["held_back"]["sessions"]), (4, days[3], 2))
        self.assertEqual(e, whatif.evaluate(cfg, full, "Gap fade", {"spread": 4}), "what-ifs leave them out whichever data they are given")
        for mode in ("only", "include"):
            with self.assertRaisesRegex(ValueError, "reveal=True"):
                whatif.evaluate(cfg, data, "Gap fade", {"spread": 4}, held_back=mode)
        only, both = (whatif.evaluate(cfg, full, "Gap fade", {"spread": 4}, held_back=m) for m in ("only", "include"))
        self.assertEqual((only["sessions_scored"], only["first"], both["sessions_scored"]), (2, days[4], 6))
        self.assertEqual(both["newly_taken"], e["newly_taken"] + only["newly_taken"])
        with self.assertRaisesRegex(config.ConfigError, "hold_back"):
            config.parse({**BASE, "model": {"hold_back": 1.5}})
        self.assertEqual(st.name, "Gap fade")

    def test_a_proposal_is_scored_once_on_the_held_back_sessions(self):
        cfg = self.hold(2)
        full = dataset.collect(cfg, reveal=True)
        data = dataset.hide(full)
        blind = proposals.submit(cfg, data, "Gap fade", {"spread": 2.0}, reason="no revealed data to hand")
        self.assertNotIn("held_back", blind, "without the revealed data there is nothing to score them with")
        doc = proposals.submit(cfg, data, "Gap fade", {"spread": 4.0}, reason="wider", full=full)
        only = whatif.evaluate(cfg, full, "Gap fade", {"spread": 4.0}, held_back="only")
        h = doc["held_back"]
        self.assertEqual((h["sessions"], h["dates"], h["look"]), (2, data["meta"]["sessions"][-2:], 1))
        self.assertAlmostEqual(h["difference"], only["proposed"]["after_tax"] - only["as_logged"]["after_tax"], places=2)
        self.assertEqual(doc["evidence"]["sessions_scored"], 4, "the evidence never includes them")
        again = proposals.submit(cfg, full, "Gap fade", {"spread": 3.0}, reason="a second look")
        self.assertEqual(again["held_back"]["look"], 2)
        # a connected session is told that it was scored, never the score
        seen = proposals.public(doc)["held_back"]
        self.assertEqual(set(seen), {"scored", "sessions", "note"})
        self.assertEqual(proposals.summary(doc)["held_back"], seen)
        self.assertEqual(proposals.summary(doc, private=True)["held_back"]["difference"], h["difference"])
        self.assertEqual(cli.main(["proposals", str(self.folder / "workbench.toml")]), 0)

    @needs_node
    def test_the_page_leaves_held_back_sessions_as_logged(self):
        cfg = self.hold(2)
        data = dataset.collect(cfg)
        days = data["meta"]["sessions"]
        view = dict(s="Gap fade", vals={"spread": 4.0}, exit=whatif.exit_index(cfg.strategy("Gap fade"), {"stop_pct": 40}), **{"from": days[0], "to": days[-1]})
        got = run_page(dataset.render(data), "(() => { const st = S[state.s], rows = inRange(), held = rows.filter(r => r.hb); return {v: state.verdict, changed: held.filter(r => r._w !== r.o).length, "
                       "held: held.length, a: total(st, held.filter(r => r.o === 'taken'), st.live).net, b: total(st, held.filter(r => r._w === 'taken')).net, note: ELEMENTS.heldnote.textContent}; })()", view)
        self.assertTrue(got["held"] > 0 and got["changed"] == 0 and got["a"] == got["b"])
        self.assertIn("2 of these sessions", got["note"])
        want = whatif.evaluate(cfg, data, "Gap fade", {"spread": 4.0}, {"stop_pct": 40})["real_or_noise"]
        self.assertEqual((got["v"]["sessions"], round(got["v"]["difference"], 2)), (4, want["difference_after_tax"]))

    def test_time_of_day_rule(self):
        raw = json.loads(json.dumps(BASE))
        raw["strategy"][0]["rule"].append({"key": "late", "label": "Too late", "column": "time", "op": "<=", "value": "10:30"})
        cfg = config.parse(raw)
        st = cfg.strategies[0]
        c = st.rules[1].conditions[0]
        self.assertEqual((c.value, c.min, c.max, c.step, c.unit), (630.0, 510.0, 750.0, 5.0, "clock"))
        row = {"s": 0, "px": 5.0, "m": 640, "v": {"spread_pct": 0.5}, "o": "late"}
        self.assertEqual(whatif.outcome(st, row), "late")
        self.assertEqual(whatif.outcome(st, row, {"late": 645.0}), "taken")
        self.assertEqual(whatif.outcome(st, {**row, "o": "taken", "m": 600}, {"late": 590.0}), "late")
        self.assertEqual(whatif.check_values(st, {"late": "11:00"}), {"late": 660.0})
        with self.assertRaisesRegex(config.ConfigError, "outside the range"):
            whatif.check_values(st, {"late": "15:00"})
        with self.assertRaisesRegex(config.ConfigError, "expected a time"):
            whatif.check_values(st, {"late": "noon"})


class BarCache(unittest.TestCase):
    class Counting:
        """A bars adapter that counts what it is asked for."""
        def __init__(self):
            self.asked, self.mark = [], 1

        def fingerprint(self, date):
            return [date, self.mark]

        def bars(self, date, symbols):
            self.asked.append((date, tuple(sorted(symbols))))
            return {s: [(600, 1.0, 2.0, 0.5, 1.5, 10.0)] for s in symbols if s != "NONE"}

    def test_reads_once_then_only_what_is_new(self):
        with tempfile.TemporaryDirectory() as tmp:
            inner = self.Counting()
            cache = CachedBars(inner, Path(tmp) / "c")
            first = cache.bars("2030-01-07", {"AAA", "NONE"})
            self.assertEqual(first, {"AAA": [(600, 1.0, 2.0, 0.5, 1.5, 10.0)], "NONE": []})
            self.assertEqual(CachedBars(inner, Path(tmp) / "c").bars("2030-01-07", {"AAA", "NONE"}), first, "a later run reads the file, the same values")
            self.assertEqual(len(inner.asked), 1, "a symbol with no bars is remembered too")
            cache.bars("2030-01-07", {"AAA", "BBB"})
            self.assertEqual(inner.asked[-1], ("2030-01-07", ("BBB",)))
            inner.mark = 2                                    # the source changed: everything for that date is read again
            cache.bars("2030-01-07", {"AAA"})
            self.assertEqual(inner.asked[-1], ("2030-01-07", ("AAA",)))
            (Path(tmp) / "c" / "bars_2030-01-07.json").write_text("{not json", encoding="utf-8")
            self.assertEqual(cache.bars("2030-01-07", {"AAA"})["AAA"], first["AAA"], "a damaged cache file is read past")

    def test_a_build_from_the_cache_is_the_same_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=4, sessions=3)
            cfg = config.load(folder / "workbench.toml")
            cold = dataset.collect(cfg)
            files = list((folder / ".workbench-cache").rglob("bars_*.json"))
            self.assertEqual(len(files), 3)
            warm = dataset.collect(cfg)
            self.assertEqual(cold["rows"], warm["rows"])
            off = config.parse({**BASE, "model": {"cache": False}})
            self.assertIsNone(off.cache)
            # a bars file that changes is read again
            bars = folder / "bars" / "2030-01-07.csv"
            sym = next(r["sym"] for r in cold["rows"] if r["d"] == "2030-01-07" and "gx" in r)
            lines = bars.read_text(encoding="utf-8").splitlines()
            bars.write_text("\n".join(l for l in lines if not l.startswith(sym + ",")) + "\n", encoding="utf-8")
            changed = dataset.collect(cfg)
            self.assertTrue(all("gx" not in r for r in changed["rows"] if r["d"] == "2030-01-07" and r["sym"] == sym))


class FormulaRules(unittest.TestCase):
    def test_what_a_formula_may_hold(self):
        self.assertEqual(formula.parse("gap_pct / rvol"), ["/", ["v", "gap_pct"], ["v", "rvol"]])
        self.assertEqual(formula.parse(" 1 + 2*x - -y "), ["-", ["+", ["n", 1.0], ["*", ["n", 2.0], ["v", "x"]]], ["neg", ["v", "y"]]])
        self.assertEqual(formula.parse("abs(price-vwap)/price*100"), ["*", ["/", ["f", "abs", ["-", ["v", "price"], ["v", "vwap"]]], ["v", "price"]], ["n", 100.0]])
        self.assertEqual(formula.parse("min(a, 2.5e1, .5)"), ["f", "min", ["v", "a"], ["n", 25.0], ["n", 0.5]])
        self.assertEqual(formula.parse("(a)"), ["v", "a"])
        self.assertEqual(formula.names(formula.parse("max(a, b) / (a + time) - 3")), {"a", "b", "time"})
        tree = formula.parse("min(a, 2) + b")
        self.assertEqual(formula.thaw(formula.freeze(tree)), tree)
        self.assertIsInstance(hash(formula.freeze(tree)), int)
        # nothing but arithmetic gets through: this is what keeps a proposed rule from being code
        for bad, text in (("a ** 2", "not expected"), ("__import__('os').system('x')", "not allowed"), ("a.b", "not allowed"), ("a[0]", "not allowed"), ('"x"', "not allowed"),
                          ("a > b", "not allowed"), ("a; b", "not allowed"), ("a = 1", "not allowed"), ("lambda: 1", "not allowed"), ("eval(a)", "no function 'eval'"),
                          ("open(a)", "no function"), ("abs(a, b)", "takes 1 argument"), ("min(a)", "takes 2 to 8"), ("(a + b", "expected \\)"), ("a +", "at the end"),
                          ("a b", "not expected"), ("2x", "not expected"), ("", "must be text"), ("   ", "must be text"), ("a" * 301, "longer than 300"),
                          ("(" * 25 + "a" + ")" * 25, "nested more than"), ("+".join(["a"] * 60), "too long"), ("1e999", "too large"), ("a\n@b", "not allowed"), ("a ? b : c", "not allowed"),
                          ("`a`", "not allowed"), ("a % b", "not allowed"), ("a // b", "not expected"), ("f(", "no function")):
            with self.assertRaisesRegex(config.ConfigError, text, msg=bad):
                formula.parse(bad)
        for not_text in (None, 5, ["a"]):
            with self.assertRaisesRegex(config.ConfigError, "must be text"):
                formula.parse(not_text)

    def test_what_a_formula_is_worth(self):
        get = {"a": 6.0, "b": 4, "zero": 0.0, "gone": None, "huge": 1e308, "flag": True}.get
        val = lambda text: formula.value(formula.parse(text), get)
        self.assertEqual([val(t) for t in ("a / b", "a - b * 2", "-(a + b)", "abs(b - a)", "min(a, b, 9)", "max(a, b, -1)", "(a + b) / 2", "2")], [1.5, -2.0, -10.0, 2.0, 4.0, 6.0, 5.0, 2.0])
        self.assertIsInstance(val("b"), float)
        for no_value in ("gone + 1", "a / zero", "a / (b - 4)", "huge * 10", "huge + huge", "min(a, gone)", "unknown * 2", "abs(gone)", "flag + 1", "-gone", "1 / zero - 1 / zero"):
            self.assertIsNone(val(no_value), no_value)

    @staticmethod
    def random_tree(rnd, depth=0):
        roll = rnd.random()
        if depth > 4 or roll < 0.3:
            return ["v", rnd.choice("abcdefg")] if rnd.random() < 0.7 else ["n", rnd.choice([0.0, 1.0, 2.5, 100.0, 1e-9, 3e200, 0.1])]
        sub = lambda: FormulaRules.random_tree(rnd, depth + 1)
        if roll < 0.75:
            return [rnd.choice("+-*/"), sub(), sub()]
        if roll < 0.82:
            return ["neg", sub()]
        name = rnd.choice(("min", "max", "abs"))
        return ["f", name] + [sub() for _ in range(1 if name == "abs" else rnd.randint(2, 4))]

    @staticmethod
    def as_text(tree):
        kind = tree[0]
        if kind == "n":
            return repr(tree[1])
        if kind == "v":
            return tree[1]
        if kind == "neg":
            return "-(" + FormulaRules.as_text(tree[1]) + ")"
        if kind == "f":
            return tree[1] + "(" + ", ".join(FormulaRules.as_text(t) for t in tree[2:]) + ")"
        return "(" + FormulaRules.as_text(tree[1]) + " " + kind + " " + FormulaRules.as_text(tree[2]) + ")"

    def test_python_and_the_page_give_the_same_value(self):
        rnd = random.Random(8)
        cases = []
        for _ in range(400):
            tree = self.random_tree(rnd)
            get = {name: rnd.choice([None, 0.0, -0.0, 1.0, -3.5, 0.1, 0.2, 7.0, 1e-300, 1e300, -1e300, 123456.789, rnd.uniform(-50, 50), rnd.lognormvariate(0, 3)]) for name in "abcdef"}
            cases.append((tree, get))
            self.assertEqual(formula.value(formula.parse(self.as_text(tree)), get.get), formula.value(tree, get.get), "written out and read back, the same value")
        want = [formula.value(tree, get.get) for tree, get in cases]
        self.assertTrue(sum(v is None for v in want) > 40 and sum(v is not None for v in want) > 150, "both kinds of answer are exercised")
        if not NODE:
            self.skipTest("Node.js is not installed: the page's formula evaluation is not compared with Python's (set SIGNAL_WORKBENCH_NODE)")
        got = run_js("INPUT.map(([tree, get]) => formulaValue(tree, name => name in get ? get[name] : null))", cases)
        self.assertEqual(len(got), len(want))
        for g, w, (tree, _get) in zip(got, want, cases):
            self.assertEqual(g, w, self.as_text(tree))                # to the last digit; None is null

    def test_a_rule_on_a_formula_in_the_configuration(self):
        raw = json.loads(json.dumps(BASE))
        raw["strategy"][0]["rule"].append({"key": "stretch", "label": "Gap per volume", "formula": "gap_pct  /  rvol", "op": "<=", "value": 10, "min": 0, "max": 40, "always": True})
        st = config.parse(raw).strategies[0]
        rule = st.rules[1]
        c = rule.conditions[0]
        self.assertEqual((rule.always, c.column, c.formula, c.id), (True, "gap_pct / rvol", (("/", ("v", "gap_pct"), ("v", "rvol"))), "stretch"))
        self.assertTrue(rule.passes({"gap_pct": 30.0, "rvol": 3.0}.get) and not rule.passes({"gap_pct": 30.0, "rvol": 2.0}.get))
        self.assertTrue(rule.passes({"gap_pct": 30.0}.get), "no value: the condition's 'missing' decides, pass by default")
        self.assertTrue(rule.passes({"gap_pct": 30.0, "rvol": 2.0}.get, {"stretch": 20.0}))
        row = {"s": 0, "px": 5.0, "m": 600, "o": "taken", "v": {"spread_pct": 0.5, "gap_pct": 30.0, "rvol": 2.0}}
        self.assertEqual(whatif.outcome(st, row), "stretch", "an always rule is tested even with its slider at the configured value")
        self.assertEqual(whatif.outcome(st, {**row, "v": {**row["v"], "rvol": 5.0}}), "taken")
        for change, text in (({"column": "x", "formula": "a"}, "not both"), ({"op": "<="}, "give 'column'"), ({"formula": "a ** 2"}, "not expected"), ({"formula": "a", "always": "yes"}, "always")):
            bad = json.loads(json.dumps(BASE)); bad["strategy"][0]["rule"].append({"key": "k", "op": "<=", "value": 1, **change})
            with self.assertRaisesRegex(config.ConfigError, text):
                config.parse(bad)

    def test_a_proposed_rule_from_what_if_to_the_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = sample.write(Path(tmp) / "p", seed=5, sessions=6)
            toml = folder / "workbench.toml"
            cfg = config.load(toml)
            data = dataset.collect(cfg)
            st = cfg.strategy("Gap fade")
            new = {"key": "stretch", "label": "Gap per unit of relative volume", "formula": "gap_pct / rvol", "op": "<=", "value": 12, "min": 0, "max": 60}
            e = whatif.evaluate(cfg, data, "Gap fade", new_rule=new)
            mine = [r for r in data["rows"] if cfg.strategies[r["s"]] is st]
            stopped = [r for r in mine if r["o"] == "taken" and r["v"]["gap_pct"] / r["v"]["rvol"] > 12]
            self.assertTrue(stopped and (e["newly_stopped"], e["newly_taken"], e["changed"]["taken -> stretch"]) == (len(stopped), 0, len(stopped)))
            self.assertTrue(all(k.endswith("-> stretch") for k in e["changed"]), "it stops every signal that fails it, whatever the signal was logged as")
            self.assertEqual(e["new_rule"], {**new, "step": 0.6, "unit": "", "missing": "pass"})
            self.assertEqual(cfg.strategy("Gap fade").rules, st.rules, "scoring a rule adds nothing to the configuration")
            loose = whatif.evaluate(cfg, data, "Gap fade", {"spread": 4.0}, new_rule=new)     # a signal the spread rule let through still meets the new rule
            self.assertTrue(0 < loose["changed"].get("spread -> stretch", 0) and loose["newly_taken"] < whatif.evaluate(cfg, data, "Gap fade", {"spread": 4.0})["newly_taken"])
            for bad, text in (({**new, "formula": "gap_pct / nothing"}, "which no signal of 'Gap fade' carries"), ({**new, "key": "spread"}, "must be unique"),
                              ({**new, "colour": "red"}, "unknown key"), ({**new, "formula": "__import__('os')"}, "not allowed"), ({**new, "value": 99}, "between min"),
                              ({"key": "k", "op": "<=", "value": 1}, "give 'column'"), ("gap_pct / rvol <= 12", "must be an object")):
                with self.assertRaisesRegex(config.ConfigError, text):
                    whatif.evaluate(cfg, data, "Gap fade", new_rule=bad)
            # proposing it, approving it at the command line, and the next build
            doc = proposals.submit(cfg, data, "Gap fade", reason="stretched gaps on thin volume fade badly", new_rule=new)
            self.assertEqual((doc["rule"], doc["changes"], doc["exit"], doc["evidence"]["newly_stopped"]), (e["new_rule"], {}, None, len(stopped)))
            self.assertEqual(doc["trials"]["tried"], 1)
            self.assertEqual(cli.main(["proposals", str(toml)]), 0)
            self.assertEqual(len(config.load(toml).strategy("Gap fade").rules), 3, "a proposal alone adds no rule")
            proposals.decide(cfg, doc["id"], True, "me")
            after = config.load(toml)
            added = after.strategy("Gap fade").rules[-1]
            self.assertEqual((added.key, added.always, added.conditions[0].column, added.conditions[0].value), ("stretch", True, "gap_pct / rvol", 12.0))
            self.assertTrue(any("new rule 'stretch': gap_pct / rvol <= 12" in note for note in after.applied))
            built = dataset.collect(after)
            now = whatif.evaluate(after, built, "Gap fade")
            self.assertEqual((now["newly_stopped"], now["proposed"]), (len(stopped), e["proposed"]), "once approved, the configured what-if is the proposal's")
            (one,) = proposals.forward(config.load(toml, approved=False), built)["approved"]
            self.assertEqual((one["rule"]["key"], one["seen"]["newly_stopped"] + one["since"]["newly_stopped"]), ("stretch", len(stopped)))
            self.assertEqual(cli.main(["proposals", str(toml), "forward"]), 0)
            g = graph.triples(after, built, "urn:t:")
            self.assertIn(("urn:t:strategy/Gap-fade/rule/stretch/condition/stretch", graph.SW + "formula", "gap_pct / rvol"), g)
            self.assertIn(("urn:t:strategy/Gap-fade/rule/stretch", graph.SW + "always", True), g)
            # a rule that no longer fits is skipped with a note, never a crash
            ledger = folder / "proposals" / "approved.json"
            entries = json.loads(ledger.read_text(encoding="utf-8"))
            ledger.write_text(json.dumps(entries + [{"id": "p-x", "strategy": "Gap fade", "rule": {**new, "key": "again", "formula": "a +"}}]), encoding="utf-8")
            self.assertTrue(any("new rule skipped" in note for note in config.load(toml).applied))
            ledger.write_text(json.dumps(entries), encoding="utf-8")
            if NODE:
                days = built["meta"]["sessions"]
                page = dataset.render(built)
                look = "(() => { const st = S[state.s], rows = inRange(); return {now: total(st, rows.filter(r => r._w === 'taken')), stopped: rows.filter(r => r.o === 'taken' && r._w === 'stretch').length, live: ELEMENTS.rules.innerHTML}; })()"
                got = run_page(page, look, dict(s="Gap fade", **{"from": days[0], "to": days[-1]}))
                self.assertEqual((got["stopped"], round(got["now"]["after"], 2)), (len(stopped), now["proposed"]["after_tax"]))
                self.assertTrue("formula: gap_pct / rvol" in got["live"] and "tested on every signal" in got["live"])
                moved = run_page(page, look, dict(s="Gap fade", vals={"stretch": 30.0, "spread": 4.0}, **{"from": days[0], "to": days[-1]}))
                want = whatif.evaluate(after, built, "Gap fade", {"stretch": 30.0, "spread": 4.0})
                self.assertEqual(round(moved["now"]["after"], 2), want["proposed"]["after_tax"])


class ApiKeyMode(unittest.TestCase):
    """The optional way to ask a model: a key of the user's own, from an environment variable only. No test here
    touches the network: the transport is a stand-in that plays a scripted model."""
    KEY = "sk-test-not-a-real-key-000000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = sample.write(Path(self.tmp.name) / "p", seed=5, sessions=3)
        self.toml = self.folder / "workbench.toml"
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("SW_TEST_KEY", None)

    def enable(self, extra=""):
        self.toml.write_text(self.toml.read_text(encoding="utf-8") + '\n[agents.api]\nenabled = true\nkey_env = "SW_TEST_KEY"\n' + extra, encoding="utf-8")
        return tomllib.loads(self.toml.read_text(encoding="utf-8"))

    def model(self, *turns):
        """A transport that answers with `turns` in order and remembers what it was sent."""
        replies = iter(turns)

        def post(url, headers, body, **_):
            self.sent.append((url, dict(headers), json.loads(json.dumps(body))))
            return next(replies)
        return post

    @staticmethod
    def use(ident, name, **arguments):
        return {"type": "tool_use", "id": ident, "name": name, "input": arguments}

    def test_it_is_off_until_switched_on_and_takes_no_key_from_the_file(self):
        raw = tomllib.loads(self.toml.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(config.ConfigError, "switched off"):
            llm.settings(raw)
        self.assertEqual(cli.main(["ask", str(self.toml), "anything"]), 2)
        for line in ('api_key = "sk-something"', 'token = "x"', 'key = "y"'):
            with self.assertRaisesRegex(config.ConfigError, "never put a key in the configuration"):
                llm.settings({"agents": {"api": {"enabled": True, **tomllib.loads(line)}}})
        for bad, text in (({"key_env": "the key itself, 123"}, "NAME of an environment variable"), ({"base_url": "http://example.com"}, "https://"), ({"effort": "extreme"}, "effort"),
                          ({"max_turns": 0}, "max_turns"), ({"provider": "other"}, "provider"), ({"colour": "red"}, "unknown key")):
            with self.assertRaisesRegex(config.ConfigError, text):
                llm.settings({"agents": {"api": {"enabled": True, **bad}}})
        api = llm.settings(self.enable())
        self.assertEqual((api.key_env, api.model, api.base_url, api.fallbacks), ("SW_TEST_KEY", "claude-opus-5-5", "https://api.anthropic.com", True))
        with self.assertRaisesRegex(config.ConfigError, "SW_TEST_KEY is not set"):
            llm.key_from_environment(api, {})
        self.assertEqual(llm.key_from_environment(api, {"SW_TEST_KEY": " " + self.KEY + " "}), self.KEY)
        self.assertEqual(llm.settings({"agents": {"api": {"enabled": True, "base_url": "http://127.0.0.1:9000"}}}).base_url, "http://127.0.0.1:9000")
        self.assertEqual(cli.main(["ask", str(self.toml), "anything"]), 2, "no key in the environment: nothing is sent")

    def test_a_question_answered_through_the_tools(self):
        api = llm.settings(self.enable())
        wb = agent.Workbench(self.toml, read_only=True)
        tools = [t for t in agent.TOOLS if t["name"] != "propose"]
        post = self.model(
            {"stop_reason": "tool_use", "content": [{"type": "thinking", "thinking": "", "signature": "abc"}, {"type": "text", "text": "Looking."}, self.use("t1", "summary"),
                                                    self.use("t2", "what_if", strategy="Gap fade", values={"spread": 2.5}), self.use("t3", "what_if", strategy="Nope"),
                                                    self.use("t4", "propose", strategy="Gap fade", changes={"spread": 2.5}, reason="x")]},
            {"stop_reason": "end_turn", "content": [{"type": "text", "text": "A wider spread limit takes more signals; the verdict is insufficient data."}]})
        seen = []
        answer = llm.ask(wb, api, "What does a wider spread limit do?", self.KEY, tools, "INSTRUCTIONS.", post=post, note=seen.append)
        self.assertIn("insufficient data", answer)
        (url, headers, first), (_, _, second) = self.sent
        self.assertEqual((url, headers["x-api-key"], headers["anthropic-version"], headers["anthropic-beta"]),
                         ("https://api.anthropic.com/v1/messages", self.KEY, "2026-10-21", "server-side-fallback-2026-07-01"))
        self.assertEqual((first["model"], first["fallbacks"], first["output_config"], first["messages"]),
                         ("claude-opus-5-5", "default", {"effort": "high"}, [{"role": "user", "content": "What does a wider spread limit do?"}]))
        self.assertTrue("thinking" not in first and "tool_choice" not in first and "temperature" not in first, "nothing this model rejects")
        self.assertEqual([t["name"] for t in first["tools"]], [t["name"] for t in tools])
        self.assertTrue(all(set(t) == {"name", "description", "input_schema"} for t in first["tools"]) and first["system"].startswith("INSTRUCTIONS."))
        self.assertEqual(second["messages"][1]["content"][0], {"type": "thinking", "thinking": "", "signature": "abc"}, "the reply goes back unchanged")
        results = second["messages"][2]["content"]
        self.assertEqual(([r["tool_use_id"] for r in results], [r.get("is_error", False) for r in results]), (["t1", "t2", "t3", "t4"], [False, False, True, True]),
                         "every result in one message; an error is told to the model")
        self.assertEqual(json.loads(results[1]["content"])["strategy"], "Gap fade")
        self.assertIn("no tool 'propose'", results[3]["content"] + " ")
        self.assertEqual(len(seen), 4)
        self.assertFalse((self.folder / "proposals").exists(), "looking writes nothing")
        self.assertNotIn(self.KEY, json.dumps([first, second, answer, seen]), "the key is in the header and nowhere else")

    def test_refusals_cut_offs_and_runaway_loops(self):
        api = llm.settings(self.enable('model = "some-other-model"\nmax_turns = 2\n'))
        wb = agent.Workbench(self.toml, read_only=True)
        with self.assertRaisesRegex(config.ConfigError, "declined to answer: not allowed"):
            llm.ask(wb, api, "q", self.KEY, [], "", post=self.model({"stop_reason": "refusal", "content": [], "stop_details": {"type": "refusal", "explanation": "not allowed"}}))
        self.assertTrue("fallbacks" not in self.sent[0][2] and "anthropic-beta" not in self.sent[0][1], "only for the models that take it")
        cut = llm.ask(wb, api, "q", self.KEY, [], "", post=self.model({"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Half an"}]}))
        self.assertIn("cut off", cut)
        loop = {"stop_reason": "tool_use", "content": [self.use("t", "summary")]}
        with self.assertRaisesRegex(config.ConfigError, "after 2 turns"):
            llm.ask(wb, api, "q", self.KEY, agent.TOOLS, "", post=self.model(loop, loop, loop))
        with self.assertRaisesRegex(config.ConfigError, "needs a question"):
            llm.ask(wb, api, "  ", self.KEY, [], "", post=self.model())

    def test_the_command_and_its_errors(self):
        self.enable()
        os.environ["SW_TEST_KEY"] = self.KEY
        real, out, err = llm.http_post, io.StringIO(), io.StringIO()
        llm.http_post = self.model({"stop_reason": "tool_use", "content": [self.use("t1", "propose", strategy="Gap fade", changes={"spread": 2.5}, reason="more pass")]},
                                   {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Proposed."}]})
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["ask", str(self.toml), "Propose a wider spread.", "--propose"]), 0)
        finally:
            llm.http_post = real
        self.assertEqual(out.getvalue().strip(), "Proposed.")
        self.assertTrue("$SW_TEST_KEY" in err.getvalue() and "cannot approve" in err.getvalue() and self.KEY not in out.getvalue() + err.getvalue())
        self.assertIn("propose", [t["name"] for t in self.sent[0][2]["tools"]])
        (doc,) = proposals.read_all(config.load(self.toml))
        self.assertEqual((doc["status"], doc["by"]), ("proposed", "ask (API key mode)"), "a proposal still waits for a person")
        self.assertNotIn(self.KEY, "".join(p.read_text(encoding="utf-8") for p in self.folder.rglob("*") if p.is_file() and p.suffix in (".json", ".toml", ".csv")))

    def test_http_errors_are_worded_without_the_key(self):
        class Handler(agent.BaseHTTPRequestHandler):
            calls = []

            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                Handler.calls.append(self.headers.get("x-api-key"))
                status, body = (529, {"error": {"message": "overloaded"}}) if len(Handler.calls) == 1 else (200, {"stop_reason": "end_turn", "content": []}) \
                    if len(Handler.calls) == 2 else (401, {"error": {"message": "invalid x-api-key"}}) if len(Handler.calls) == 3 else (400, {"error": {"message": "bad request body"}})
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = agent.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url, headers = f"http://127.0.0.1:{server.server_address[1]}/v1/messages", {"Content-Type": "application/json", "x-api-key": self.KEY}
            self.assertEqual(llm.http_post(url, headers, {}, sleep=lambda s: None)["stop_reason"], "end_turn", "an overloaded server is tried again")
            self.assertEqual(Handler.calls, [self.KEY, self.KEY])
            for text in ("refused the key", "answered 400: bad request body"):
                with self.assertRaises(config.ConfigError) as caught:
                    llm.http_post(url, headers, {}, sleep=lambda s: None)
                self.assertTrue(text in str(caught.exception) and self.KEY not in str(caught.exception))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
        with self.assertRaisesRegex(config.ConfigError, "could not reach"):
            llm.http_post(f"http://127.0.0.1:{server.server_address[1]}/v1/messages", {}, {}, timeout=2, retries=0)


class AgentServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = sample.write(Path(self.tmp.name) / "p", seed=5, sessions=3)
        self.toml = self.folder / "workbench.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def talk(self, *messages):
        out = io.StringIO()
        agent.serve_stdio(self.toml, io.StringIO("".join(json.dumps(m) + "\n" for m in messages)), out, watch_seconds=0)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    @staticmethod
    def call(i, name, **arguments):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": arguments}}

    def test_a_session_over_stdio(self):
        replies = self.talk(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test client", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            self.call(3, "summary"),
            self.call(4, "signals", strategy="Gap fade", outcome="taken", limit=3),
            self.call(5, "what_if", strategy="Gap fade", values={"spread": 2.5}),
            self.call(6, "what_if", strategy="Gap fade", values={"spread": 250}),
            self.call(7, "propose", strategy="Gap fade", changes={"spread": 2.5}, reason="more signals pass"),
            self.call(8, "proposals"),
            self.call(13, "signals", strategy="gap fade", outcome="nonsense"),
            self.call(14, "signals", session="2030-13-45"),
            self.call(15, "what_if", strategy="gap fade", exit={"stop_pct": 33}),
            self.call(16, "what_if", strategy="gap fade", by_session=True),
            self.call(17, "sensitivity", strategy="gap fade"),
            self.call(18, "model_vs_real", strategy="gap fade"),
            self.call(19, "what_if", strategy="gap fade", new_rule={"key": "stretch", "formula": "gap_pct / rvol", "op": "<=", "value": 12, "max": 60}),
            self.call(20, "what_if", strategy="gap fade", new_rule={"key": "bad", "formula": "__import__('os').getcwd()", "op": "<=", "value": 1}),
            self.call(21, "propose", strategy="gap fade", new_rule={"key": "stretch", "formula": "gap_pct / rvol", "op": "<=", "value": 12, "max": 60}, reason="stretched gaps"),
            {"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": "workbench://graph.ttl"}},
            {"jsonrpc": "2.0", "id": 10, "method": "resources/subscribe", "params": {"uri": "workbench://summary"}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "approve", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 12, "method": "no/such"})
        by_id = {r["id"]: r for r in replies}
        self.assertEqual(len(replies), 21, "the notification gets no reply")
        init = by_id[1]["result"]
        self.assertEqual((init["protocolVersion"], init["capabilities"]["resources"]["subscribe"]), ("2025-03-26", True))
        names = [t["name"] for t in by_id[2]["result"]["tools"]]
        self.assertEqual(names, ["summary", "signals", "what_if", "sensitivity", "model_vs_real", "propose", "proposals", "forward"])
        self.assertFalse({"approve", "decide", "apply", "order", "trade"} & set(names), "no tool decides or acts")
        text = lambda i: json.loads(by_id[i]["result"]["content"][0]["text"])
        self.assertEqual([s["name"] for s in text(3)["strategies"]], ["Gap fade", "Breakout", "Evening ladder"])
        ladder = text(3)["strategies"][2]
        self.assertEqual((ladder["exit"], ladder["exit_model"], ladder["exit_grid"]["holds"]), ({"stop_pct": 3.0, "target_pct": None, "hold_minutes": 90.0}, "trailing", [30.0, 90.0, 180.0]))
        self.assertTrue(all({"after_tax", "max_drawdown", "cvar_95", "worst_session"} <= set(s["as_logged"]) for s in text(3)["strategies"]))
        self.assertIn("momentum.gap", [t["name"] for r in text(3)["strategies"][1]["rules"] for t in r["thresholds"]])
        self.assertTrue(0 < text(4)["returned"] <= 3 and all(s["outcome"] == "taken" for s in text(4)["signals"]))
        self.assertGreater(text(5)["newly_taken"], 0)
        self.assertTrue("by_session" not in text(5) and "after_tax_rule" in text(5) and len(text(16)["by_session"]) == 3)
        self.assertNotIn("\n", by_id[5]["result"]["content"][0]["text"], "tool results are compact")
        self.assertEqual(text(5)["real_or_noise"]["sessions"], 3)
        self.assertEqual((text(5)["trials"]["tried"], text(16)["trials"]["tried"]), (1, 1), "the configured setting is not a trial")
        self.assertEqual(text(17)["settings_tried"]["for_this_strategy"], text(17)["settings_tried"]["this_call"] - 6 + 1 - 1, "each sweep includes the configured value; 2.5 was new")
        self.assertEqual(text(7)["recorded"]["trials"]["tried"], 1, "proposing the setting just scored is not a second trial")
        self.assertEqual([b["bucket"] for b in text(18)["buckets"]], [name for name, _key, _why in gaps.BUCKETS])
        self.assertAlmostEqual(text(18)["gap"], text(18)["real"] - text(18)["modelled_net"], places=2)
        self.assertEqual((text(19)["new_rule"]["formula"], text(19)["newly_taken"], text(21)["recorded"]["rule"]["key"]), ("gap_pct / rvol", 0, "stretch"))
        self.assertGreater(text(19)["newly_stopped"], 0)
        self.assertTrue(by_id[20]["result"]["isError"] and "not allowed" in by_id[20]["result"]["content"][0]["text"])
        self.assertIn("fee_pct", text(3)["strategies"][0]["measures"])
        ranked = text(17)["ranking"]
        self.assertTrue(len(ranked) == 6 and all("points" not in e and e["verdict"] for e in ranked) and ranked[0]["moves"] >= ranked[-1]["moves"])
        for i, part in ((13, "outcomes are:"), (14, "no session"), (15, "null means none")):
            self.assertTrue(by_id[i]["result"]["isError"] and part in by_id[i]["result"]["content"][0]["text"], by_id[i])
        self.assertTrue(by_id[6]["result"]["isError"] and "outside the range" in by_id[6]["result"]["content"][0]["text"])
        self.assertEqual(text(7)["recorded"]["by"], "test client")
        self.assertEqual([(p["status"], p["decision"]) for p in text(8)], [("proposed", None)], "one at that point of the conversation")
        self.assertEqual(len(config.load(self.toml).strategy("Gap fade").rules), 3, "proposing a rule added none")
        self.assertIn("a sw:Workbench", by_id[9]["result"]["contents"][0]["text"])
        self.assertEqual(by_id[10]["result"], {})
        self.assertEqual(by_id[11]["error"]["code"], -32602)
        self.assertEqual(by_id[12]["error"]["code"], -32601)
        self.assertEqual(config.load(self.toml).strategy("Gap fade").rules[1].conditions[0].value, 1.0, "proposing changed nothing")

    def test_a_session_never_sees_the_held_back_score(self):
        self.toml.write_text(self.toml.read_text(encoding="utf-8") + "\n[model]\nhold_back = 1\n", encoding="utf-8")
        replies = self.talk(self.call(1, "summary"), self.call(2, "what_if", strategy="Gap fade", values={"spread": 3.0}),
                            self.call(3, "propose", strategy="Gap fade", changes={"spread": 3.0}, reason="wider"), self.call(4, "proposals"),
                            {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "workbench://proposals"}},
                            self.call(6, "signals", strategy="Gap fade", session="2030-01-09", limit=200))
        text = lambda i: json.loads(replies[i - 1]["result"]["content"][0]["text"])
        self.assertEqual((text(1)["held_back"]["sessions"], text(2)["sessions_scored"], text(2)["held_back"]["last"]), (1, 2, "2030-01-09"))
        for seen in (text(3)["recorded"]["held_back"], text(4)[0]["held_back"], json.loads(replies[4]["result"]["contents"][0]["text"])[0]["held_back"]):
            self.assertEqual((seen["scored"], set(seen)), (True, {"scored", "sessions", "note"}))
        self.assertTrue(all(s["modelled_net"] is None for s in text(6)["signals"] if s["outcome"] != "taken"))
        stored = proposals.read_all(config.load(self.toml))[0]["held_back"]
        self.assertEqual((stored["sessions"], stored["look"]), (1, 1))
        self.assertIn("difference", stored)

    def test_read_only_has_no_propose(self):
        out = io.StringIO()
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    self.call(3, "propose", strategy="Gap fade", changes={"spread": 2.5}, reason="x"), self.call(4, "what_if", strategy="Gap fade", values={"spread": 2.5}),
                    self.call(5, "forward")]
        agent.serve_stdio(self.toml, io.StringIO("".join(json.dumps(m) + "\n" for m in messages)), out, watch_seconds=0, read_only=True)
        r = {x["id"]: x for x in map(json.loads, out.getvalue().splitlines())}
        self.assertIn("read-only", r[1]["result"]["instructions"])
        self.assertNotIn("propose", r[1]["result"]["instructions"].split("read-only")[0][-200:])
        self.assertEqual([t["name"] for t in r[2]["result"]["tools"]], ["summary", "signals", "what_if", "sensitivity", "model_vs_real", "proposals", "forward"])
        self.assertEqual(json.loads(r[5]["result"]["content"][0]["text"])["approved"], [])
        self.assertEqual(r[3]["error"]["code"], -32602)
        self.assertFalse(r[4]["result"]["isError"])
        self.assertEqual(json.loads(r[4]["result"]["content"][0]["text"])["trials"]["tried"], 1)
        self.assertFalse((self.folder / "proposals").exists(), "a read-only server writes nothing, the count of settings tried included")

    def test_connect_text_and_a_new_key(self):
        text = agent.connect_text(self.toml, read_only=True)
        self.assertIn(str(self.toml.resolve()).replace("\\", "\\\\"), text)
        self.assertIn('"--read-only"', text)
        self.assertEqual(cli.main(["connect", str(self.toml)]), 0)
        old = agent.token_for(self.toml)
        new = agent.token_for(self.toml, new=True)
        self.assertTrue(old != new and new == agent.token_for(self.toml))

    def test_limiter(self):
        lim = agent.Limiter(3)
        self.assertEqual([lim.allow(now) for now in (0, 1, 2, 3, 59.9, 60.0, 60.5, 61.1)], [True, True, True, False, False, True, False, True])
        self.assertTrue(all(agent.Limiter(0).allow(0) for _ in range(1000)))

    def test_http_limit_and_log_without_the_key(self):
        token = agent.token_for(self.toml)
        log = self.folder / "access.log"
        server = agent.make_http_server(self.toml, 0, token, per_minute=3, access_log=log)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path, body):
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status
                except urllib.error.HTTPError as exc:
                    return exc.code
            statuses = [post(f"/mcp/{token}", {"jsonrpc": "2.0", "id": 1, "method": "ping"}), post("/mcp/guess", {}),
                        post(f"/mcp/{token}", self.call(2, "summary")), post(f"/mcp/{token}", {"jsonrpc": "2.0", "id": 3, "method": "ping"})]
            self.assertEqual(statuses, [200, 404, 200, 429], "wrong keys count against the limit too")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
        text = log.read_text(encoding="utf-8")
        self.assertEqual(len(text.splitlines()), 4)
        self.assertNotIn(token, text)
        self.assertIn("POST 200 tools/call:summary", text)
        self.assertIn("POST 404 no key", text)

    def test_http_needs_the_token(self):
        token = agent.token_for(self.toml)
        self.assertEqual(token, agent.token_for(self.toml))
        server = agent.make_http_server(self.toml, 0, token)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(path, body, headers=None):
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})})
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        raw = resp.read()
                        return resp.status, json.loads(raw) if raw else None
                except urllib.error.HTTPError as exc:
                    return exc.code, None
            ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            self.assertEqual(post("/mcp/wrong", ping)[0], 404)
            self.assertEqual(post("/mcp", ping)[0], 404)
            self.assertEqual(post("/", ping)[0], 404)
            self.assertEqual(post(f"/mcp/{token}", ping), (200, {"jsonrpc": "2.0", "id": 1, "result": {}}))
            self.assertEqual(post("/mcp", ping, {"Authorization": f"Bearer {token}"})[0], 200)
            self.assertEqual(post(f"/mcp/{token}", {"jsonrpc": "2.0", "method": "notifications/initialized"}), (202, None))
            status, body = post(f"/mcp/{token}", self.call(2, "what_if", strategy="Breakout", values={"momentum.gap": 10}))
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body["result"]["content"][0]["text"])["strategy"], "Breakout")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
