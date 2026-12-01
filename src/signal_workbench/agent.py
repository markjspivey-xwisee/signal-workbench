"""Let an AI chat session work with the workbench: read it, run what-ifs, and PROPOSE changes.

This is a Model Context Protocol (MCP) server. A person connects their own Claude or ChatGPT session to it, so the
model runs on that person's subscription: this program holds no API key and never calls a model itself.

    signal-workbench serve workbench.toml                 over stdin/stdout, for a desktop app that starts it
    signal-workbench serve workbench.toml --http 8765     over HTTP, for a client that connects to a URL

What a connected session can do: read the summary, the signals and the graph; score a what-if; write a proposal.
What it cannot do: approve a proposal, change the configuration, or reach a broker. There is no tool for those.
"""
from __future__ import annotations

import collections
import datetime as dt
import hmac
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, account, config as config_mod, dataset, gaps, graph, proposals, trials, whatif
from .config import ConfigError
from .sources import DataError

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "A signal workbench: every signal a trading system produced, the rule that stopped it or that it was taken, and a "
    "modelled result for each. Start with `summary`. Use `signals` to look at rows and `what_if` to score a change of "
    "thresholds or exit against the log. Results are a model on minute bars, not an account, and a change scored on the "
    "sessions it was chosen from looks better than it is: say so when you report. Money figures: gross is after the spread, "
    "net is gross less fees, after_tax is gross less the tax rate times a positive gross, less fees. The first call that "
    "needs data can take up to a minute while minute bars are read; later calls are immediate. You cannot change anything here. To "
    "suggest a change, call `propose` with a plain reason; a person approves or rejects it at the command line.")
NUMBER, TEXT = {"type": "number"}, {"type": "string"}
EXIT = {"type": "object", "description": "Another exit from the strategy's exit grid (see `summary`). A key left out keeps the configured value; null means none. "
                                         "A strategy that closes by the clock takes `time`; one that closes after a hold takes `hold_minutes` instead.",
        "properties": {"stop_pct": {"type": ["number", "null"]}, "target_pct": {"type": ["number", "null"]}, "time": {"type": "string", "description": "HH:MM"},
                       "hold_minutes": {"type": "number", "description": "minutes a position is held"}},
        "additionalProperties": False}
VALUES = {"type": "object", "description": "Thresholds to change, by name as `summary` lists them, e.g. {\"spread\": 1.5, \"momentum.gap\": 10}. A threshold "
                                           "on the column \"time\" (unit \"clock\") is minutes after midnight; you may send it as \"HH:MM\".",
          "additionalProperties": {"type": ["number", "string"]}}
RULE = {"type": "object", "description": "One more rule for the strategy, tested on every signal: a threshold on a measure, or on a formula over measures. A signal "
                                         "passes when `formula op value` (or `column op value`). A formula may hold numbers, measure names as `summary` lists "
                                         "them, `price`, `time`, + - * / ( ) and min(), max(), abs(); nothing else. Example: {\"key\": \"gap_per_rvol\", "
                                         "\"label\": \"Gap per unit of relative volume\", \"formula\": \"gap_pct / rvol\", \"op\": \"<=\", \"value\": 15}.",
        "properties": {"key": TEXT, "label": TEXT, "formula": TEXT, "column": TEXT, "op": {"type": "string", "enum": ["<=", ">=", "<", ">"]}, "value": NUMBER,
                       "min": NUMBER, "max": NUMBER, "step": NUMBER, "unit": TEXT, "missing": {"type": "string", "enum": ["pass", "fail"]}},
        "required": ["key", "op", "value"], "additionalProperties": False}
TOOLS = [
    dict(name="summary", description="The strategies with their rules, thresholds (name, value, allowed range), exit and exit grid; the sessions covered; "
                                     "and for each strategy the count of signals by outcome and the as-logged modelled result. Reading a rule: a signal "
                                     "passes a threshold when `column op value`; thresholds of a rule with the same `group` must all pass, and the rule "
                                     "passes when any one group passes; `missing` says whether a signal with no figure in the column passes or fails. A threshold "
                                     "may test a `formula` over the strategy's `measures` instead of one column. A rule marked `always` was never applied by "
                                     "the system that wrote the log, so every what-if tests every signal against it. "
                                     "`exit_model` says how the stop behaves: `fixed` from the entry price, `trailing` from the best price since entry, or a "
                                     "model of the owner's own. An exit closes by the clock (`time`) or after a hold (`hold_minutes`).",
         inputSchema={"type": "object", "properties": {}, "additionalProperties": False}),
    dict(name="signals", description="Signals as rows: session, time, symbol, price, measures, outcome as logged, modelled net dollars under the configured exit, "
                                     "real result, and why a signal is not modelled. Filter and page; at most 200 rows a call. Optional fields: `position` (signals "
                                     "sharing it are legs of one position: a scaled entry, or the two sides of a pair), `real_result` "
                                     "(what a taken signal really made, in dollars), `weight` (share of the strategy's notional, when not 1), `locked` (stopped "
                                     "for something no rule measures, so no threshold change lets it through), `if_cleared` (the outcome a what-if gives it "
                                     "instead of taken), `not_modelled_because`.",
         inputSchema={"type": "object", "properties": {"strategy": TEXT, "session": {"type": "string", "description": "YYYY-MM-DD"}, "outcome": TEXT, "symbol": TEXT,
                                                       "limit": {"type": "integer", "minimum": 1, "maximum": 200}, "offset": {"type": "integer", "minimum": 0}},
                      "additionalProperties": False}),
    dict(name="what_if", description="Score a change against the log without saving anything: totals as logged and as proposed (after spread, fees and the tax test), "
                                     "and how many signals change outcome. A rule whose thresholds you do not change keeps each signal's logged decision. "
                                     "`real_or_noise` is the verdict on the difference: `better` or `worse` (a 95% interval from resampling the sessions that "
                                     "excludes zero), `noise` (it includes zero), or `insufficient_data` (a few sessions carry the result). Report the verdict "
                                     "with the total, never the total alone.",
         inputSchema={"type": "object", "properties": {"strategy": TEXT, "values": VALUES, "exit": EXIT, "new_rule": RULE,
                                                       "from": {"type": "string", "description": "first session, YYYY-MM-DD"},
                                                       "to": {"type": "string", "description": "last session, YYYY-MM-DD"},
                                                       "by_session": {"type": "boolean", "description": "also return the net result of every session (default false)"}},
                      "required": ["strategy"], "additionalProperties": False}),
    dict(name="sensitivity", description="Which setting matters most: every threshold swept over its range and every part of the exit over the exit grid, one at a "
                                         "time, ranked by how far the after-tax total moves. Each comes with its best value and the real-or-noise verdict of that "
                                         "value against the log. Use it to choose what to look at, not as a result: a best value was picked after the fact. "
                                         "`values` and `exit` set where the other settings stand (default: as configured).",
         inputSchema={"type": "object", "properties": {"strategy": TEXT, "values": VALUES, "exit": EXIT, "from": {"type": "string", "description": "first session, YYYY-MM-DD"},
                                                       "to": {"type": "string", "description": "last session, YYYY-MM-DD"},
                                                       "points": {"type": "boolean", "description": "also return the total at every value tried (default false)"}},
                      "required": ["strategy"], "additionalProperties": False}),
    dict(name="model_vs_real", description="Why the real result differs from the modelled one, over the signals taken as logged: the gap split into not filled, "
                                           "entry timing, entry slippage, exit, costs, size, and whatever cannot be split. Needs real results in the trades "
                                           "table. A what-if is priced by the model, so a large bucket here is a reason to discount every what-if total. "
                                           "Leave `strategy` out for all strategies together.",
         inputSchema={"type": "object", "properties": {"strategy": TEXT, "from": {"type": "string", "description": "first session, YYYY-MM-DD"},
                                                       "to": {"type": "string", "description": "last session, YYYY-MM-DD"}}, "additionalProperties": False}),
    dict(name="propose", description="Record a proposal to change thresholds and/or the exit of one strategy, or to add one rule to it. It changes nothing by itself: a "
                                     "person approves or rejects it later. The evidence stored with it is computed by the workbench, over all sessions. Give an "
                                     "honest reason, including doubts.",
         inputSchema={"type": "object", "properties": {"strategy": TEXT, "changes": VALUES, "exit": EXIT, "new_rule": RULE, "reason": TEXT,
                                                       "by": {"type": "string", "description": "who is proposing, e.g. the assistant's name and the person it works for"}},
                      "required": ["strategy", "reason"], "additionalProperties": False}),
    dict(name="proposals", description="Proposals on file with their status (proposed, approved, rejected), the decision and its note.",
         inputSchema={"type": "object", "properties": {"status": {"type": "string", "enum": list(proposals.STATUSES)}}, "additionalProperties": False}),
    dict(name="forward", description="How each approved change has done on sessions its proposer never saw: the change scored on the sessions it was chosen "
                                     "from (`seen`) and on the sessions since (`since`). The honest test of a change. Few sessions since means little evidence.",
         inputSchema={"type": "object", "properties": {}, "additionalProperties": False}),
]
RESOURCES = [dict(uri="workbench://summary", name="Summary", mimeType="application/json", description="What the `summary` tool returns."),
             dict(uri="workbench://graph.ttl", name="Knowledge graph", mimeType="text/turtle",
                  description="The configuration and every signal as RDF (Turtle), for loading into an RDF tool. Large: about 1,000 characters a signal. Do not read it into a conversation."),
             dict(uri="workbench://proposals", name="Proposals", mimeType="application/json", description="Every proposal on file.")]


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Workbench:
    """The configuration and data behind a server, reloaded when a file it was read from changes."""

    def __init__(self, config_path, read_only=False):
        self.path = Path(config_path).resolve()
        self.read_only = read_only                           # no `propose` tool: a session can look, and nothing else
        self.lock = threading.Lock()
        self.stamp = self.config = self.data = self.full = None   # `full` holds the held-back sessions: no tool returns it
        self.tried = {} if read_only else None               # a read-only server writes nothing: it counts trials in memory

    def _files(self):
        files = [self.path]
        cfg = self.config
        if cfg is not None:
            for source in (cfg.signals, cfg.bars, cfg.trades):
                if source is not None and source.path:
                    files.append(cfg.resolve(source.path))
            files.append(proposals.folder(cfg))
            files += [p for p in self.path.parent.glob("strategies/*") if p.is_file()]
        return files

    def signature(self):
        out = []
        for f in self._files():
            try:
                if f.is_dir():
                    out += [(str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in sorted(f.iterdir()) if p.is_file()]
                else:
                    out.append((str(f), f.stat().st_mtime_ns, f.stat().st_size))
            except OSError:
                out.append((str(f), None, None))
        return out

    def warm(self):
        """Check the configuration now (a worded error if it is wrong), then read the data in the background, so a
        client's first message is answered at once even when the data takes a minute to read."""
        config_mod.load(self.path)

        def read():
            try:
                self.fresh()
            except Exception:                                 # noqa: BLE001  the first tool call will report it
                pass
        threading.Thread(target=read, daemon=True).start()

    def fresh(self):
        """(config, data), read again if something changed on disk."""
        with self.lock:
            stamp = self.signature()
            if self.data is None or stamp != self.stamp:
                self.config = config_mod.load(self.path)
                self.full = dataset.collect(self.config, reveal=True)
                self.data = dataset.hide(self.full)
                self.stamp = self.signature()
            return self.config, self.data

    # ---- what the tools return
    def summary(self):
        cfg, data = self.fresh()
        out = dict(title=cfg.title, generated=data["meta"]["generated"], timezone=str(cfg.timezone), sessions=dict(count=len(data["meta"]["sessions"]),
                   first=(data["meta"]["sessions"] or [None])[0], last=(data["meta"]["sessions"] or [None])[-1]), tax_rate=cfg.tax_rate,
                   money="gross is after the spread; net = gross less fees; after_tax = gross, less tax_rate of a positive gross, less fees; max_drawdown is the "
                         "largest fall of the running net total from an earlier high; cvar_95 is the average net of the worst twentieth of the sessions",
                   approved_changes_in_force=list(cfg.applied), strategies=[])
        if cfg.account is not None:
            out["account"] = account.report(cfg, data)
        held = data["meta"].get("held_back") or []
        if held:
            out["held_back"] = dict(sessions=len(held), first=held[0], last=held[-1], note="Kept out of every what-if: a signal not taken there has no modelled "
                                    "result, and `what_if` leaves these sessions out. A proposal is scored on them once, for the person deciding.")
        for i, st in enumerate(cfg.strategies):
            rows = [r for r in data["rows"] if r["s"] == i]
            counts = {}
            for r in rows:
                counts[r["o"]] = counts.get(r["o"], 0) + 1
            out["strategies"].append(dict(
                name=st.name, side=st.side, notional=st.notional, signals=len(rows), outcomes=dict(sorted(counts.items(), key=lambda kv: -kv[1])),
                not_modelled=sum(1 for r in rows if "mn" in r), as_logged=whatif.evaluate(cfg, self.full, st.name, by_session=False, held_back="include")["as_logged"],
                exit=st.exit_dict(), exit_model=st.exit_model,
                exit_grid={"stops": list(st.stops), "targets": list(st.targets), "holds" if st.time_kind == "hold" else "times": [st.time_text(t) for t in st.times]},
                measures=data["strategies"][i]["columns"],
                rules=[dict(key=r.key, label=r.label, **({"always": True} if r.always else {}),
                            thresholds=[dict(name=c.id, label=c.label, **{"formula" if c.formula else "column": c.column}, op=c.op, value=c.value, min=c.min, max=c.max,
                                             step=c.step, unit=c.unit, group=c.group, missing=c.missing) for c in r.conditions]) for r in st.rules]))
        return out

    def signals(self, strategy=None, session=None, outcome=None, symbol=None, limit=50, offset=0):
        cfg, data = self.fresh()
        if strategy is not None:
            if cfg.strategy(strategy) is None:
                raise ConfigError(f"no strategy named {strategy!r}; there are: {', '.join(s.name for s in cfg.strategies)}")
            strategy = cfg.strategy(strategy).name
        if session is not None and session not in data["meta"]["sessions"]:
            days = data["meta"]["sessions"]
            raise ConfigError(f"no session {session!r}; sessions are dates like {days[-1] if days else 'YYYY-MM-DD'}, from {days[0] if days else '-'} to {days[-1] if days else '-'}")
        known = sorted({r["o"] for r in data["rows"] if strategy is None or cfg.strategies[r["s"]].name == strategy})
        if outcome is not None and outcome not in known:
            raise ConfigError(f"no signal has the outcome {outcome!r}" + (f" in {strategy!r}" if strategy else "") + f"; outcomes are: {', '.join(known)}")
        rows = [r for r in data["rows"] if (strategy is None or cfg.strategies[r["s"]].name == strategy) and (session is None or r["d"] == session)
                and (outcome is None or r["o"] == outcome) and (symbol is None or r["sym"].upper() == str(symbol).upper())]
        limit, offset = max(1, min(200, int(limit))), max(0, int(offset))
        out = []
        for r in rows[offset:offset + limit]:
            st = cfg.strategies[r["s"]]
            one = whatif.total(cfg, st, [r])
            row = dict(id=r["id"], strategy=st.name, session=r["d"], time=r["t"], symbol=r["sym"], side=r["side"], price=r.get("px"), outcome=r["o"],
                       measures=r.get("v") or {}, modelled_net=one["net"] if one["modelled"] else None)
            for key, name in (("real", "real_result"), ("mn", "not_modelled_because"), ("det", "detail"), ("w", "weight"), ("ic", "if_cleared"), ("pos", "position")):
                if key in r:
                    row[name] = r[key]
            if r.get("lk"):
                row["locked"] = True
            out.append(row)
        return dict(matching=len(rows), offset=offset, returned=len(out), signals=out)

    def call(self, name, args, client="an agent"):
        if not isinstance(args, dict):
            raise ConfigError("arguments must be an object")
        if name == "summary":
            return self.summary()
        if name == "signals":
            return self.signals(**{k: args[k] for k in ("strategy", "session", "outcome", "symbol", "limit", "offset") if args.get(k) is not None})
        if name == "what_if":
            cfg, data = self.fresh()
            out = whatif.evaluate(cfg, data, args.get("strategy"), args.get("values"), args.get("exit"), args.get("from"), args.get("to"),
                                  by_session=bool(args.get("by_session")), new_rule=args.get("new_rule"))
            st = cfg.strategy(out["strategy"])
            tried = trials.add(cfg, st, [(out["values"], out["exit_index"], out.get("new_rule"))], self.tried)
            out["trials"] = trials.note(out["real_or_noise"], tried, trials.count(cfg, st, self.tried)[1])
            return out
        if name == "sensitivity":
            cfg, data = self.fresh()
            out = whatif.sensitivity(cfg, data, args.get("strategy"), args.get("values"), args.get("exit"), args.get("from"), args.get("to"))
            st = cfg.strategy(out["strategy"])
            out["settings_tried"] = dict(this_call=len(out["settings"]), for_this_strategy=trials.add(cfg, st, out.pop("settings"), self.tried),
                                         note="Every value a sweep tries counts as a setting tried. The count goes with any proposal, as information.")
            if not args.get("points"):
                for e in out["ranking"]:
                    del e["points"]
            return out
        if name == "model_vs_real":
            cfg, data = self.fresh()
            return gaps.buckets(cfg, data, args.get("strategy"), args.get("from"), args.get("to"))
        if name == "propose" and self.read_only:
            raise RpcError(-32602, "this server is read-only: there is no 'propose' tool")
        if name == "propose":
            cfg, data = self.fresh()
            doc = proposals.submit(cfg, data, args.get("strategy"), args.get("changes"), args.get("exit"), args.get("reason", ""), args.get("by") or client,
                                   full=self.full, memory=self.tried, new_rule=args.get("new_rule"))
            return dict(recorded=proposals.summary(doc), next="Nothing has changed. A person decides with: signal-workbench proposals approve|reject " + doc["id"])
        if name == "proposals":
            cfg, _ = self.fresh()
            return [dict(proposals.summary(d), decision=d.get("decision")) for d in proposals.read_all(cfg, args.get("status"))]
        if name == "forward":
            self.fresh()
            return proposals.forward(config_mod.load(self.path, approved=False), self.full)
        raise RpcError(-32602, f"unknown tool {name!r}")

    def read(self, uri):
        if uri == "workbench://summary":
            return "application/json", json.dumps(self.summary(), indent=1)
        if uri == "workbench://graph.ttl":
            cfg, data = self.fresh()
            return "text/turtle", graph.to_turtle(graph.triples(cfg, data))
        if uri == "workbench://proposals":
            return "application/json", json.dumps([proposals.public(d) for d in proposals.read_all(self.fresh()[0])], indent=1)
        raise RpcError(-32002, f"unknown resource {uri!r}")


class Session:
    """One connected client. `handle` takes one JSON-RPC message and returns the reply, or None for a notification."""

    def __init__(self, workbench: Workbench):
        self.wb, self.client, self.subscribed = workbench, "an agent", set()

    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            if isinstance(msg, dict) and "method" not in msg:
                return None                                   # a response to something we never asked: ignore
            return dict(jsonrpc="2.0", id=msg.get("id") if isinstance(msg, dict) else None, error=dict(code=-32600, message="not a JSON-RPC 2.0 request"))
        if "id" not in msg:
            return None                                       # a notification (e.g. notifications/initialized)
        try:
            return dict(jsonrpc="2.0", id=msg["id"], result=self.result(msg["method"], msg.get("params") or {}))
        except RpcError as exc:
            return dict(jsonrpc="2.0", id=msg["id"], error=dict(code=exc.code, message=str(exc)))
        except Exception as exc:                              # noqa: BLE001  a client must get an answer, not a dead server
            return dict(jsonrpc="2.0", id=msg["id"], error=dict(code=-32603, message=f"{type(exc).__name__}: {exc}"))

    def result(self, method, params):
        if method == "initialize":
            info = params.get("clientInfo") or {}
            self.client = str(info.get("name") or "an agent")[:100]
            asked = params.get("protocolVersion")
            return dict(protocolVersion=asked if asked in PROTOCOLS else PROTOCOLS[0], capabilities=dict(tools={}, resources=dict(subscribe=True)),
                        serverInfo=dict(name="signal-workbench", version=__version__),
                        instructions=INSTRUCTIONS.split(" To suggest a change")[0] + " This server is read-only: there is no way to propose a change through it."
                        if self.wb.read_only else INSTRUCTIONS)
        if method == "ping":
            return {}
        if method == "tools/list":
            return dict(tools=[t for t in TOOLS if not (self.wb.read_only and t["name"] == "propose")])
        if method == "tools/call":
            try:
                out = self.wb.call(params.get("name"), params.get("arguments") or {}, self.client)
                return dict(content=[dict(type="text", text=json.dumps(out, separators=(",", ":"), ensure_ascii=False))], isError=False)
            except (ConfigError, DataError, ValueError, TypeError) as exc:      # the model can read this and try again
                return dict(content=[dict(type="text", text=f"error: {exc}")], isError=True)
        if method == "resources/list":
            return dict(resources=RESOURCES)
        if method == "resources/templates/list":
            return dict(resourceTemplates=[])
        if method == "prompts/list":
            return dict(prompts=[])
        if method == "resources/read":
            mime, text = self.wb.read(params.get("uri"))
            return dict(contents=[dict(uri=params.get("uri"), mimeType=mime, text=text)])
        if method in ("resources/subscribe", "resources/unsubscribe"):
            uri = params.get("uri")
            if uri not in {r["uri"] for r in RESOURCES}:
                raise RpcError(-32002, f"unknown resource {uri!r}")
            (self.subscribed.add if method.endswith("/subscribe") else self.subscribed.discard)(uri)
            return {}
        raise RpcError(-32601, f"method {method!r} is not supported")


def serve_stdio(config_path, stdin=None, stdout=None, watch_seconds=5.0, read_only=False):
    """One session over stdin/stdout, one JSON message a line. With `watch_seconds`, a subscribed client is told when
    the data behind a resource changes."""
    if stdin is None and stdout is None:
        # MCP is UTF-8 with "\n" line ends. Windows would otherwise use the console code page and "\r\n".
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    wb = Workbench(config_path, read_only)
    wb.warm()
    session, out_lock, stop = Session(wb), threading.Lock(), threading.Event()

    def send(msg):
        with out_lock:
            stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
            stdout.flush()

    def watch():
        wb.fresh()                                           # wait for the first read, so its own files do not count as a change
        seen = wb.signature()
        while not stop.wait(watch_seconds):
            now = wb.signature()
            if now != seen:
                seen = now
                for uri in sorted(session.subscribed):
                    send(dict(jsonrpc="2.0", method="notifications/resources/updated", params=dict(uri=uri)))

    if watch_seconds:
        threading.Thread(target=watch, daemon=True).start()
    try:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                send(dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="not JSON")))
                continue
            for one in msg if isinstance(msg, list) else [msg]:
                reply = session.handle(one)
                if reply is not None:
                    send(reply)
    finally:
        stop.set()
    return 0


class Limiter:
    """At most `per_minute` requests in any minute, for the whole server. One trader's assistant never comes near it;
    a loop gone wrong, or someone guessing at the key, does."""

    def __init__(self, per_minute):
        self.per_minute, self.times, self.lock = per_minute, collections.deque(), threading.Lock()

    def allow(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            while self.times and now - self.times[0] >= 60:
                self.times.popleft()
            if self.per_minute and len(self.times) >= self.per_minute:
                return False
            self.times.append(now)
            return True


def make_http_server(config_path, port, token, host="127.0.0.1", read_only=False, per_minute=240, access_log=None):
    """An HTTP server speaking MCP's Streamable HTTP transport in its simplest form: each POST of one JSON-RPC message
    gets one JSON answer. There is no server-to-client stream, so no change notifications over HTTP.

    The address is http://<host>:<port>/mcp/<token>. The token is the only thing that lets a client in."""
    wb = Workbench(config_path, read_only)
    wb.warm()
    session = Session(wb)                                    # no per-client state is kept over HTTP
    limiter, log_lock = Limiter(per_minute), threading.Lock()

    def record(handler, status, what=""):
        """One line per request: when, from where, what was asked, the answer's status. Never the path: it holds the key."""
        if access_log is None:
            return
        line = f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')} {handler.client_address[0]} {handler.command} {status} {what}".rstrip()
        with log_lock, open(access_log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    class Handler(BaseHTTPRequestHandler):
        server_version = "signal-workbench/" + __version__

        def log_message(self, fmt, *args):                   # the token is in the path: never log request lines
            pass

        def _send(self, status, body=None, mime="application/json"):
            data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
            self.send_response(status)
            if data:
                self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            bearer = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            given = path[len("/mcp/"):] if path.startswith("/mcp/") else (bearer if path == "/mcp" else "")
            return bool(given) and hmac.compare_digest(given.encode(), token.encode())

        def _drain(self):
            """Read past a refused request's body (up to the size limit) before answering. Answering and closing with
            the body unread makes some systems reset the connection, and the caller then never sees the refusal."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if 0 < length <= 1_000_000:
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass

        def _refuse(self):
            """Too many requests, or no key: answer and say True. Checked before anything is parsed or computed."""
            if not limiter.allow():
                self._drain()
                self.send_response(429)
                self.send_header("Retry-After", "30")
                self.send_header("Content-Length", "0")
                self.end_headers()
                record(self, 429)
                return True
            if not self._allowed():
                self._drain()
                self._send(404)
                record(self, 404, "no key")
                return True
            return False

        def do_GET(self):
            if not self._refuse():
                self._send(405)                              # no stream is offered
                record(self, 405)

        do_DELETE = do_GET

        def do_POST(self):
            if self._refuse():
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 1_000_000:
                    return self._send(413 if length > 1_000_000 else 400)
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._send(400, dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="not JSON")))
            messages = msg if isinstance(msg, list) else [msg]
            replies = [r for r in (session.handle(m) for m in messages) if r is not None]
            asked = ",".join(str(m.get("method")) + (":" + str((m.get("params") or {}).get("name")) if m.get("method") == "tools/call" else "")
                             for m in messages if isinstance(m, dict))[:200]
            if not replies:
                self._send(202)
                return record(self, 202, asked)
            self._send(200, replies if isinstance(msg, list) else replies[0])
            record(self, 200, asked)

    return ThreadingHTTPServer((host, port), Handler)


def token_for(config_path, new=False):
    """The access token for the HTTP server: kept beside the configuration so the address stays the same between runs.
    With `new`, the old one is thrown away: every address handed out before stops working."""
    file = Path(config_path).resolve().parent / ".workbench-agent-token"
    if file.exists() and not new:
        token = file.read_text(encoding="utf-8").strip()
        if len(token) >= 32:
            return token
    token = secrets.token_urlsafe(32)
    file.write_text(token + "\n", encoding="utf-8")
    return token

def connect_text(config_path, read_only=False):
    """What to paste into a desktop app so it starts this server itself. Uses this Python and the full path of the
    configuration, so it works whatever folder the app starts in."""
    args = ["-m", "signal_workbench", "serve", str(Path(config_path).resolve())] + (["--read-only"] if read_only else [])
    entry = dict(command=sys.executable, args=args)
    import os
    if os.environ.get("PYTHONPATH"):
        entry["env"] = {"PYTHONPATH": os.environ["PYTHONPATH"]}     # where your own adapters are found
    quoted = " ".join(f'"{a}"' if " " in a else a for a in [sys.executable] + args)
    return ("Claude Desktop: Settings > Developer > Edit Config, and add this inside \"mcpServers\" (then restart the app):\n\n"
            + json.dumps({"signal-workbench": entry}, indent=2) + "\n\n"
            "Claude Code, in the project folder:\n\n"
            f"  claude mcp add signal-workbench -- {quoted}\n\n"
            "Any other app that starts a local MCP server: give it the same command and arguments.\n"
            + ("This connection is read-only: the session can look and run what-ifs, and cannot propose.\n" if read_only else
               "The session can read, run what-ifs and propose. It cannot approve or change anything. Add --read-only to remove proposing.\n")
            + "For a chat app that connects to an address instead, see docs/agents.md.")
