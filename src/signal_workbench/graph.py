"""The workbench as a knowledge graph: the configuration and every signal as RDF, written as Turtle or JSON-LD.

The vocabulary is in ontology/signal-workbench.ttl. Nothing here needs an RDF library: the graph is a list of triples
and two small writers. Any RDF tool can read the result.

    subject, predicate   an IRI (str), or a blank node "_:name"
    object               IRI("...") for a resource, or a plain Python value / Lit(text, datatype) for a literal
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import namedtuple
from urllib.parse import quote

from .config import Config, clock

SW = "https://w3id.org/signal-workbench/ns#"      # the vocabulary's namespace: a permanent address, see docs/graph.md
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
XSD = "http://www.w3.org/2001/XMLSchema#"
PROV = "http://www.w3.org/ns/prov#"
PREFIXES = {"sw": SW, "rdf": RDF, "rdfs": RDFS, "xsd": XSD, "prov": PROV}
TYPE = RDF + "type"
DEFAULT_BASE = "urn:signal-workbench:"


class IRI(str):
    """An object that is a resource, not text."""


Lit = namedtuple("Lit", "text datatype")


def _slug(text):
    return quote(str(text).strip().replace(" ", "-"), safe="-._~")


def triples(config: Config, data, base=DEFAULT_BASE):
    """The graph of one build. `data` is what dataset.collect() returned; `base` starts every IRI minted here."""
    out = []
    add = lambda s, p, o: out.append((s, p, o))
    wb = base + "workbench"
    add(wb, TYPE, IRI(SW + "Workbench"))
    add(wb, RDFS + "label", config.title)
    add(wb, SW + "timezone", str(config.timezone))
    add(wb, SW + "notional", config.notional)
    add(wb, SW + "taxRate", config.tax_rate)
    add(wb, PROV + "generatedAtTime", Lit(data["meta"]["generated"], XSD + "dateTime"))
    taken = base + "outcome/taken"
    add(taken, TYPE, IRI(SW + "Outcome"))
    add(taken, RDFS + "label", "taken")
    strategy_iri, rule_iri, outcomes = [], [], {"taken": taken}
    for st in config.strategies:
        s = base + "strategy/" + _slug(st.name)
        strategy_iri.append(s)
        rule_iri.append({})
        add(wb, SW + "hasStrategy", IRI(s))
        add(s, TYPE, IRI(SW + "Strategy"))
        add(s, RDFS + "label", st.name)
        add(s, SW + "side", st.side)
        add(s, SW + "notional", st.notional)
        ex = s + "/exit"
        add(s, SW + "exit", IRI(ex))
        add(ex, TYPE, IRI(SW + "Exit"))
        if st.exit.stop_pct is not None:
            add(ex, SW + "stopPct", st.exit.stop_pct)
        if st.exit.target_pct is not None:
            add(ex, SW + "targetPct", st.exit.target_pct)
        add(ex, SW + "exitModel", st.exit_model)
        if st.time_kind == "hold":
            add(ex, SW + "holdMinutes", st.exit.time)
        clock_exit = st.latest if st.time_kind == "hold" else st.exit.time
        if clock_exit is not None:
            add(ex, SW + "time", Lit(clock(clock_exit) + ":00", XSD + "time"))
        for n, rule in enumerate(st.rules, start=1):
            r = s + "/rule/" + _slug(rule.key)
            rule_iri[-1][rule.key] = r
            add(s, SW + "rule", IRI(r))
            add(r, TYPE, IRI(SW + "Rule"))
            add(r, TYPE, IRI(SW + "Outcome"))                 # a rule is also the outcome of the signals it stopped
            add(r, SW + "key", rule.key)
            add(r, RDFS + "label", rule.label)
            add(r, SW + "order", n)
            if rule.always:
                add(r, SW + "always", True)
            for c in rule.conditions:
                ci = r + "/condition/" + _slug(c.id.split(".", 1)[-1])
                add(r, SW + "condition", IRI(ci))
                add(ci, TYPE, IRI(SW + "Condition"))
                add(ci, RDFS + "label", c.label)
                add(ci, SW + ("formula" if c.formula else "column"), c.column)
                add(ci, SW + "op", c.op)
                add(ci, SW + "value", c.value)
                add(ci, SW + "min", c.min)
                add(ci, SW + "max", c.max)
                add(ci, SW + "step", c.step)
                add(ci, SW + "group", c.group)
                add(ci, SW + "missing", c.missing)
                if c.unit:
                    add(ci, SW + "unit", c.unit)
    for day in data["meta"]["sessions"]:
        d = base + "session/" + day
        add(d, TYPE, IRI(SW + "Session"))
        add(d, SW + "date", Lit(day, XSD + "date"))
    for n, row in enumerate(data["rows"]):
        st = data["strategies"][row["s"]]
        g = base + "signal/" + _slug(row["id"])
        add(g, TYPE, IRI(SW + "Signal"))
        add(g, SW + "strategy", IRI(strategy_iri[row["s"]]))
        add(g, SW + "session", IRI(base + "session/" + row["d"]))
        add(g, SW + "symbol", row["sym"])
        fired = dt.datetime.combine(dt.date.fromisoformat(row["d"]), dt.time()) + dt.timedelta(minutes=row["m"])
        add(g, SW + "firedAt", Lit(fired.replace(tzinfo=config.timezone).isoformat(timespec="seconds"), XSD + "dateTime"))
        add(g, SW + "side", row["side"])
        if "px" in row:
            add(g, SW + "price", row["px"])
        key = row["o"]
        if key in rule_iri[row["s"]]:
            add(g, SW + "outcome", IRI(rule_iri[row["s"]][key]))
        else:
            if key not in outcomes:
                outcomes[key] = base + "outcome/" + _slug(key)
                add(outcomes[key], TYPE, IRI(SW + "Outcome"))
                add(outcomes[key], RDFS + "label", key)
            add(g, SW + "outcome", IRI(outcomes[key]))
        if row.get("det"):
            add(g, SW + "detail", row["det"])
        if "w" in row:
            add(g, SW + "weight", row["w"])
        if "pos" in row:
            add(g, SW + "position", row["pos"])
        if row.get("lk"):
            add(g, SW + "locked", True)
        if "ic" in row:
            add(g, SW + "ifCleared", row["ic"])
        if "mn" in row:
            add(g, SW + "notModelledBecause", row["mn"])
        for column, value in sorted((row.get("v") or {}).items()):
            m = f"_:m{n}_{re.sub(r'[^A-Za-z0-9]', '_', column)}"
            add(g, SW + "measure", IRI(m))
            add(m, TYPE, IRI(SW + "Measure"))
            add(m, SW + "column", column)
            add(m, SW + "value", value)
        if "gx" in row and row["gx"][st["live"]] is not None:
            add(g, SW + "modelledReturnBps", row["gx"][st["live"]])      # under the strategy's configured exit
        if "real" in row:
            add(g, SW + "realResult", row["real"])
    return out


def _number(v):
    text = repr(float(v))
    return text if "e" in text or "." in text else text + ".0"


def _short(iri):
    for prefix, ns in PREFIXES.items():
        if iri.startswith(ns) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", iri[len(ns):]):
            return f"{prefix}:{iri[len(ns):]}"
    return None


def _term(v):
    if isinstance(v, IRI) or (isinstance(v, str) and v.startswith("_:") and not isinstance(v, Lit)):
        return v if v.startswith("_:") else (_short(v) or f"<{v}>")
    raise TypeError(v)


def _object(o):
    if isinstance(o, IRI):
        return _term(o)
    if isinstance(o, Lit):
        return f"{json.dumps(o.text, ensure_ascii=False)}^^{_short(o.datatype) or '<' + o.datatype + '>'}"
    if isinstance(o, bool):
        return "true" if o else "false"
    if isinstance(o, int):
        return str(o)
    if isinstance(o, float):
        return _number(o)
    return json.dumps(str(o), ensure_ascii=False)


def to_turtle(graph):
    lines = [f"@prefix {p}: <{ns}> ." for p, ns in PREFIXES.items()] + [""]
    by_subject = {}
    for s, p, o in graph:
        by_subject.setdefault(s, {}).setdefault(p, []).append(o)
    for s, props in by_subject.items():
        subject = s if s.startswith("_:") else (_short(s) or f"<{s}>")
        parts = []
        for p, objects in props.items():
            predicate = "a" if p == TYPE else (_short(p) or f"<{p}>")
            parts.append(f"    {predicate} {', '.join(_object(o) for o in objects)}")
        lines.append(subject + "\n" + " ;\n".join(parts) + " .\n")
    return "\n".join(lines)


def to_jsonld(graph):
    """Flattened JSON-LD: one node per subject, prefixed names for the vocabulary."""
    name = lambda iri: _short(iri) or iri
    nodes = {}
    for s, p, o in graph:
        node = nodes.setdefault(s, {"@id": s})
        if p == TYPE:
            node.setdefault("@type", []).append(name(o))
            continue
        if isinstance(o, IRI):
            value = {"@id": str(o)}
        elif isinstance(o, Lit):
            value = {"@value": o.text, "@type": name(o.datatype)}
        elif isinstance(o, float) and o == int(o) and abs(o) < 1e15:
            value = {"@value": _number(o), "@type": "xsd:double"}      # JSON would turn 20.0 into the integer 20
        else:
            value = o
        node.setdefault(name(p), []).append(value)
    for node in nodes.values():
        for k, v in node.items():
            if k != "@id" and isinstance(v, list) and len(v) == 1 and k != "@type":
                node[k] = v[0]
    return json.dumps({"@context": dict(PREFIXES), "@graph": list(nodes.values())}, indent=1, ensure_ascii=False)


def write(config: Config, data, out, base=DEFAULT_BASE):
    """Write the graph to `out`: Turtle for .ttl, JSON-LD for .jsonld or .json."""
    from pathlib import Path
    out = Path(out)
    graph = triples(config, data, base)
    if out.suffix.lower() == ".ttl":
        text = to_turtle(graph)
    elif out.suffix.lower() in (".jsonld", ".json"):
        text = to_jsonld(graph)
    else:
        raise ValueError(f"cannot tell the format of {out.name}: use .ttl for Turtle, or .jsonld for JSON-LD")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return len(graph)
