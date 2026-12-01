"""Command line: `signal-workbench sample DIR`, then `validate`, `build` or `graph` with a CONFIG; `ontology DIR` writes the vocabulary."""
from __future__ import annotations

import argparse
import getpass
import json
import sys
import tomllib
from pathlib import Path

from . import __version__, agent, config as config_mod, dataset, graph, llm, proposals, sample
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
    p = sub.add_parser("graph", help="write the configuration and every signal as RDF: Turtle (.ttl) or JSON-LD (.jsonld)")
    p.add_argument("config")
    p.add_argument("-o", "--output", help="the file to write (default: workbench.ttl beside the configuration)")
    p.add_argument("--base", default=graph.DEFAULT_BASE, help=f"what every IRI minted for your data starts with (default: {graph.DEFAULT_BASE})")
    p = sub.add_parser("serve", help="let an AI chat session connect (MCP): it can read, run what-ifs and propose; it cannot approve or change anything")
    p.add_argument("config")
    p.add_argument("--http", type=int, metavar="PORT", help="serve over HTTP on this port instead of stdin/stdout")
    p.add_argument("--host", default="127.0.0.1", help="address to listen on with --http (default: this computer only)")
    p.add_argument("--read-only", action="store_true", help="no proposing: the session can only look and run what-ifs")
    p.add_argument("--new-key", action="store_true", help="with --http: throw the old key away and make a new one; old addresses stop working")
    p.add_argument("--per-minute", type=int, default=240, help="with --http: refuse more requests than this in any minute (0 = no limit)")
    p.add_argument("--log", metavar="FILE", help="with --http: append one line per request (time, caller, what was asked, status; never the key)")
    p = sub.add_parser("connect", help="print what to paste into Claude Desktop or Claude Code so it starts the server itself")
    p.add_argument("config")
    p.add_argument("--read-only", action="store_true")
    p = sub.add_parser("ask", help="optional: put one question to a model with your own API key (off until [agents.api] enabled = true). "
                                   "The usual way, a connected chat session, needs no key: see 'connect'")
    p.add_argument("config")
    p.add_argument("question")
    p.add_argument("--propose", action="store_true", help="also let the model record proposals; a person still approves or rejects each one")
    p = sub.add_parser("proposals", help="list what agents proposed, look at one, and approve or reject it")
    p.add_argument("config")
    p.add_argument("action", nargs="?", default="list", choices=("list", "show", "approve", "reject", "forward"),
                   help="forward: how each approved change has done on the sessions since it was chosen")
    p.add_argument("id", nargs="?")
    p.add_argument("--note", default="", help="a note kept with the decision")
    p.add_argument("--by", default=None, help="who decides (default: your login name)")
    p = sub.add_parser("ontology", help="write the vocabulary (Turtle) and the JSON-LD context for strategy files into a folder")
    p.add_argument("folder")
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
        if args.command == "ontology":
            for path in sample.write_ontology(args.folder):
                print(path)
            return 0
        cfg = config_mod.load(args.config)
        if args.command == "connect":
            print(agent.connect_text(args.config, args.read_only))
            return 0
        if args.command == "ask":
            api = llm.settings(tomllib.loads(Path(args.config).read_text(encoding="utf-8")))
            key = llm.key_from_environment(api)                  # from the environment variable only; never stored, never printed
            wb = agent.Workbench(args.config, read_only=not args.propose)
            tools = [t for t in agent.TOOLS if args.propose or t["name"] != "propose"]
            say(f"asking {api.model} at {api.base_url} with the key in ${api.key_env}. Your question is sent there, and so is whatever the model reads "
                "through the tools (signals, totals). It can " + ("propose; it cannot approve." if args.propose else "only look."))
            text = agent.INSTRUCTIONS if args.propose else agent.INSTRUCTIONS.split(" To suggest a change")[0] + " You cannot propose a change in this run."
            print(llm.ask(wb, api, args.question, key, tools, text, post=llm.http_post, note=lambda line: say("  tool: " + line)))
            return 0
        if args.command == "serve":
            if args.http is None:
                return agent.serve_stdio(args.config, read_only=args.read_only)
            token = agent.token_for(args.config, new=args.new_key)
            server = agent.make_http_server(args.config, args.http, token, args.host, args.read_only, args.per_minute, args.log)
            say(f"listening on http://{args.host}:{args.http}/mcp/{token}\nThe last part of that address is the key: anyone who has it can read this workbench"
                + ("" if args.read_only else " and write proposals") + ". Ctrl-C stops.")
            if args.host not in ("127.0.0.1", "localhost", "::1"):
                say("WARNING: listening beyond this computer. Plain HTTP is not encrypted; put HTTPS in front before using it over a network.")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
            return 0
        if args.command == "proposals":
            if args.action == "list":
                found = proposals.read_all(cfg)
                for d in found:
                    s = proposals.summary(d, private=True)
                    rule = f" new rule {s['rule']['key']}: {s['rule'].get('formula') or s['rule'].get('column')} {s['rule']['op']} {s['rule']['value']:g}" if s.get("rule") else ""
                    print(f"{s['id']}  {s['status']:9}  {s['strategy']}: {s['changes'] or ''} {s['exit'] or ''}{rule}  after-tax {s['after_tax_as_logged']} -> {s['after_tax_proposed']}  by {s['by']}")
                    if s.get("real_or_noise"):
                        print(f"    real or noise: {s['real_or_noise']['sentence']}")
                    for w in s.get("warnings", ()):
                        print(f"    warning: {w}")
                    if s.get("trials"):
                        print(f"    settings tried: {s['trials']['reading']}")
                    h = s.get("held_back")
                    if h:
                        print(f"    held-back sessions ({h['sessions']}, {h['first']} to {h['last']}): after-tax {h['as_logged_after_tax']} -> {h['with_change_after_tax']}, "
                              f"difference {h['difference']:+,.2f}; better {h['sessions_better']}, worse {h['sessions_worse']} [{h['verdict'].replace('_', ' ')}]; "
                              f"look number {h['look']} at these sessions")
                if not found:
                    print("no proposals")
                return 0
            if args.action == "forward":
                found = proposals.forward(config_mod.load(args.config, approved=False), dataset.collect(cfg, reveal=True))["approved"]
                usd = lambda v: "n/a" if v is None else f"{v:+,.2f}"
                for e in found:
                    what = ", ".join([f"{k} = {v:g}" for k, v in e["changes"].items()] + (["exit " + json.dumps(e["exit"])] if e["exit"] else [])
                                     + ([f"new rule {e['rule']['key']}"] if e.get("rule") else []))
                    print(f"{e['id']}  {e['strategy']}: {what}")
                    if "cannot_score" in e:
                        print(f"    cannot be scored now: {e['cannot_score']}")
                        continue
                    for name, title in (("seen", f"chosen from, to {e['seen_to']}"), ("since", "sessions since")):
                        p = e[name]
                        print(f"    {title:26} {p['sessions']:3} session(s)  after-tax difference {usd(p['difference'])}  per session {usd(p['difference_per_session'])}"
                              f"  better {p['sessions_better']}, worse {p['sessions_worse']}  [{p['verdict'].replace('_', ' ')}]")
                        for w in p.get("warnings", ()):
                            print(f"        warning: {w}")
                print("Difference = the change against the log, after tax. It falls to zero once your own system adopts the change." if found else "no approved changes")
                return 0
            if not args.id:
                say(f"error: 'proposals {args.action}' needs a proposal id (see 'proposals list')")
                return 2
            if args.action == "show":
                print(json.dumps(proposals.get(cfg, args.id), indent=1, ensure_ascii=False))
                return 0
            doc = proposals.decide(cfg, args.id, args.action == "approve", args.by or getpass.getuser(), args.note)
            print(f"{doc['id']} {doc['status']}" + (". The next build uses it." if doc["status"] == "approved" else ""))
            return 0
        if args.command == "graph":
            out = Path(args.output) if args.output else Path(args.config).resolve().parent / "workbench.ttl"
            n = graph.write(cfg, dataset.collect(cfg, say), out, args.base)
            say(f"{n} triples")
            print(out)
            return 0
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
