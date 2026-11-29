"""Run with:  python -m unittest discover -s tests   (from the project folder, with src on PYTHONPATH or the package installed)"""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from signal_workbench import cli, config, dataset, graph, sample
from signal_workbench.model import after_tax, grid_returns, path
from signal_workbench.sources import DataError, parse_time

NY = ZoneInfo("America/New_York")
BASE = {"sources": {"signals": "signals.csv"},
        "strategy": [{"name": "S", "side": "short", "exit": {"stop_pct": 20, "time": "15:55"},
                      "rule": [{"key": "spread", "column": "spread_pct", "op": "<=", "value": 1.0, "min": 0, "max": 5}]}]}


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
            self.assertTrue(taken and all("real" in r for r in taken))
            for st in data["strategies"]:
                self.assertEqual(len(next(r for r in rows if data["strategies"][r["s"]] is st)["gx"]), len(st["stops"]) * len(st["targets"]) * len(st["times"]))
            # every logged outcome of the sample is consistent with its own rules at their configured values
            for r in rows:
                st = cfg.strategies[r["s"]]
                fails = [x.key for x in st.rules if not x.passes(lambda col: r.get("px") if col == "price" else r.get("v", {}).get(col))]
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
            self.assertEqual([s.name for s in cfg.strategies], ["Gap fade", "Breakout"])
            data = dataset.collect(cfg)
            g = graph.triples(cfg, data, "urn:t:")
            typed = lambda cls: {s for s, p, o in g if p == graph.TYPE and o == graph.SW + cls}
            self.assertEqual(len(typed("Signal")), len(data["rows"]))
            self.assertEqual(len(typed("Strategy")), 2)
            self.assertEqual(len(typed("Condition")), 3 + 3 + 1)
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

    def test_turtle_terms(self):
        g = [("urn:a", graph.TYPE, graph.IRI(graph.SW + "Signal")), ("urn:a", graph.SW + "detail", 'say "hi"\nnow'), ("urn:a", graph.SW + "price", 2.0),
             ("urn:a", graph.SW + "order", 3), ("urn:a", graph.SW + "locked", True), ("urn:a", graph.SW + "measure", graph.IRI("_:m1")),
             ("_:m1", graph.SW + "value", 1e-7), ("urn:a", graph.SW + "date", graph.Lit("2030-01-07", graph.XSD + "date"))]
        text = graph.to_turtle(g)
        for part in ('<urn:a>\n    a sw:Signal', 'sw:detail "say \\"hi\\"\\nnow"', "sw:price 2.0", "sw:order 3", "sw:locked true", "sw:measure _:m1",
                     "_:m1\n    sw:value 1e-07", 'sw:date "2030-01-07"^^xsd:date'):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
