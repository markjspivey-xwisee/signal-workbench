"""Command line: `signal-workbench sample DIR`, `signal-workbench validate CONFIG`, `signal-workbench build CONFIG`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, config as config_mod, dataset, sample
from .config import ConfigError
from .sources import DataError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="signal-workbench", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("sample", help="write a synthetic example project (configuration and CSV files) into a folder")
    p.add_argument("folder")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--sessions", type=int, default=20)
    p = sub.add_parser("validate", help="read the configuration and every source, and report what was found")
    p.add_argument("config")
    p = sub.add_parser("build", help="write the page")
    p.add_argument("config")
    p.add_argument("-o", "--output", help="the page to write (default: workbench.html beside the configuration)")
    args = parser.parse_args(argv)
    say = lambda message: print(message, file=sys.stderr)
    try:
        if args.command == "sample":
            folder = Path(args.folder)
            if folder.exists() and any(folder.iterdir()):
                say(f"{folder} is not empty; choose a new or empty folder")
                return 2
            sample.write(folder, seed=args.seed, sessions=args.sessions)
            print(f"wrote a synthetic example to {folder}\nnext: signal-workbench build {folder / 'workbench.toml'}")
            return 0
        cfg = config_mod.load(args.config)
        if args.command == "validate":
            data = dataset.collect(cfg, say)
            for st in data["strategies"]:
                n = sum(1 for r in data["rows"] if data["strategies"][r["s"]] is st)
                print(f"{st['name']}: {n} signals, {len(st['rules'])} rule(s), measures: {', '.join(st['columns']) or 'none'}")
            return 0
        out = Path(args.output) if args.output else Path(args.config).resolve().parent / "workbench.html"
        dataset.build(cfg, out, say)
        print(out)
        return 0
    except (ConfigError, DataError, ValueError) as exc:
        say(f"error: {exc}")
        return 2
