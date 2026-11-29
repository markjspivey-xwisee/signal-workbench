"""Run with:  python -m unittest discover -s tests   (from the project folder, with src on PYTHONPATH or the package installed)"""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from signal_workbench import cli, config, dataset, sample
from signal_workbench.model import after_tax, grid_returns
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
        self.assertTrue(rule.passes(1.0) and not rule.passes(1.01) and rule.passes(None) and rule.passes(3.0, 4.0))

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
            self.assertTrue(all("gx" in r for r in rows if r.get("px")), "every signal in the sample has bars after it")
            taken = [r for r in rows if r["o"] == "taken"]
            self.assertTrue(taken and all("real" in r for r in taken))
            for st in data["strategies"]:
                self.assertEqual(len(next(r for r in rows if data["strategies"][r["s"]] is st)["gx"]), len(st["stops"]) * len(st["targets"]) * len(st["times"]))
            # every logged outcome of the sample is consistent with its own rules at their configured values
            for r in rows:
                st = cfg.strategies[r["s"]]
                fails = [x.key for x in st.rules if not x.passes(r.get("px") if x.column == "price" else r.get("v", {}).get(x.column))]
                self.assertEqual(r["o"] in st.governed, bool(fails), r)
            self.assertEqual(cli.main(["validate", str(folder / "workbench.toml")]), 0)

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


if __name__ == "__main__":
    unittest.main()
