"""Proposals: how an agent (or a script, or a person) suggests a change without being able to make it.

A proposal is one JSON file in the proposals folder. Anyone connected may write one. The evidence in it is computed
here, from the data, not supplied by whoever proposes. Only `signal-workbench proposals approve` (a person at the
command line) can approve one; approval adds it to approved.json, and the next build reads thresholds from there.

Nothing in this file can reach a broker or a running trading system. Approval changes what the WORKBENCH models.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from dataclasses import replace
from pathlib import Path

from .config import Config, ConfigError, apply_entries
from .whatif import evaluate, exit_index

STATUSES = ("proposed", "approved", "rejected")
MAX_REASON = 4000
MAX_OPEN = 200                     # an agent in a loop must not fill the disk


def folder(config: Config) -> Path:
    return config.resolve(config.proposals)


def _now(config):
    return dt.datetime.now(config.timezone).isoformat(timespec="seconds")


def _write(path: Path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_all(config: Config, status=None):
    out = []
    root = folder(config)
    if root.is_dir():
        for file in sorted(root.glob("p-*.json")):
            try:
                doc = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(doc, dict) and doc.get("id") == file.stem and (status is None or doc.get("status") == status):
                out.append(doc)
    return out


def get(config: Config, ident):
    if not re.fullmatch(r"p-[0-9a-f-]{6,40}", str(ident)):
        raise ConfigError(f"{ident!r} is not a proposal id")
    file = folder(config) / f"{ident}.json"
    if not file.exists():
        raise ConfigError(f"no proposal {ident}")
    return json.loads(file.read_text(encoding="utf-8"))


def submit(config: Config, data, strategy, changes=None, exit=None, reason="", by="unknown"):
    """Record a proposal to change thresholds and/or the exit of one strategy. Returns the stored document, with the
    evidence this tool computed for it."""
    if not changes and not exit:
        raise ConfigError("a proposal needs 'changes' (thresholds by name) or an 'exit', or both")
    if not isinstance(reason, str) or not reason.strip():
        raise ConfigError("a proposal needs a 'reason': say in plain words why the change should help")
    if len(read_all(config, "proposed")) >= MAX_OPEN:
        raise ConfigError(f"{MAX_OPEN} proposals are already waiting for a decision; none can be added until some are decided")
    evidence = evaluate(config, data, strategy, changes, exit)                 # also validates names, ranges and the exit
    st = config.strategy(strategy)
    changes = {k: v for k, v in evidence["values"].items() if v != next(c.value for r in st.rules for c in r.conditions if c.id == k)}
    new_exit = evidence["exit"] if exit and exit_index(st, exit) != st.live_index else None
    if not changes and new_exit is None:
        raise ConfigError("the proposal changes nothing: every value equals what is configured now")
    created = _now(config)
    body = dict(strategy=st.name, changes=changes, exit=new_exit, reason=reason.strip()[:MAX_REASON], by=str(by)[:200])
    ident = "p-" + created[:10].replace("-", "") + "-" + hashlib.sha256(json.dumps([body, created], sort_keys=True).encode()).hexdigest()[:8]
    doc = {"@type": "Proposal", "id": ident, "status": "proposed", "created": created, **body,
           "configured": {c.id: c.value for r in st.rules for c in r.conditions if c.id in changes}, "evidence": evidence}
    _write(folder(config) / f"{ident}.json", doc)
    return doc


def decide(config: Config, ident, approve, by, note=""):
    """Approve or reject. Called from the command line only: no agent tool reaches this."""
    doc = get(config, ident)
    if doc.get("status") != "proposed":
        raise ConfigError(f"proposal {ident} is already {doc.get('status')}")
    doc["status"] = "approved" if approve else "rejected"
    doc["decision"] = dict(by=str(by), at=_now(config), note=str(note))
    if approve:
        ledger = folder(config) / "approved.json"
        entries = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else []
        entries.append(dict(id=ident, strategy=doc["strategy"], changes=doc.get("changes") or {}, exit=doc.get("exit"), approved=doc["decision"]["at"], by=str(by)))
        _write(ledger, entries)
    _write(folder(config) / f"{ident}.json", doc)
    return doc


def forward(base: Config, data):
    """The forward ledger: every approved change, scored on the sessions it was chosen from and on the sessions since.

    `base` is the configuration WITHOUT approved changes (config.load(path, approved=False)). Each change is scored
    against the thresholds in force just before it, so earlier approvals are laid on first. Both columns compare the
    log with what the change would have done; that stays meaningful until the system that writes the log adopts the
    change itself, after which the log already shows it and the difference falls to zero."""
    ledger = folder(base) / "approved.json"
    try:
        entries = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else []
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {ledger}: {exc}") from None
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    out = []
    for n, e in enumerate(entries):
        row = dict(id=e.get("id"), strategy=e.get("strategy"), changes=e.get("changes") or {}, exit=e.get("exit"), approved=e.get("approved"))
        seen_to = str(e.get("approved") or "")[:10]
        try:
            seen_to = (get(base, e.get("id")).get("evidence") or {}).get("last") or seen_to
        except (ConfigError, OSError, ValueError):
            pass
        try:
            after = (dt.date.fromisoformat(seen_to) + dt.timedelta(days=1)).isoformat()
            before = replace(base, strategies=apply_entries(base.strategies, entries[:n])[0])
            parts = dict(seen=evaluate(before, data, e.get("strategy"), e.get("changes"), e.get("exit"), last=seen_to, by_session=False),
                         since=evaluate(before, data, e.get("strategy"), e.get("changes"), e.get("exit"), first=after, by_session=False))
        except (ConfigError, ValueError) as exc:
            out.append(dict(row, cannot_score=str(exc)))
            continue
        row["seen_to"] = seen_to
        for name, ev in parts.items():
            n_s, diff = ev["sessions_scored"], round(ev["proposed"]["after_tax"] - ev["as_logged"]["after_tax"], 2)
            row[name] = dict(sessions=n_s, as_logged_after_tax=ev["as_logged"]["after_tax"], with_change_after_tax=ev["proposed"]["after_tax"],
                             difference=diff, difference_per_session=round(diff / n_s, 2) if n_s else None, sessions_better=ev["sessions_better"],
                             sessions_worse=ev["sessions_worse"], newly_taken=ev["newly_taken"], newly_stopped=ev["newly_stopped"],
                             verdict=ev["real_or_noise"]["verdict"], interval_95=ev["real_or_noise"]["interval_95"],
                             **({"warnings": ev["warnings"]} if ev.get("warnings") else {}))
        out.append(row)
    return dict(approved=out, reading="`seen` is the sessions the change was chosen from; `since` is every session after them, which nobody had looked at "
                "when it was approved. A change that helped in `seen` and not in `since` was fitted to the past. Both compare the log with the change; "
                "once the system that writes the log adopts the change, the difference falls to zero. A model on minute bars, not an account.")


def summary(doc):
    """One proposal in a few lines, for a list."""
    e = doc.get("evidence") or {}
    a, p = (e.get("as_logged") or {}).get("after_tax"), (e.get("proposed") or {}).get("after_tax")
    return dict(id=doc["id"], status=doc["status"], strategy=doc.get("strategy"), by=doc.get("by"), created=doc.get("created"), changes=doc.get("changes"),
                exit=doc.get("exit"), reason=doc.get("reason"), after_tax_as_logged=a, after_tax_proposed=p,
                sessions_scored=e.get("sessions_scored"), sessions_better=e.get("sessions_better"), sessions_worse=e.get("sessions_worse"),
                **({"real_or_noise": {k: e["real_or_noise"].get(k) for k in ("verdict", "sentence")}} if e.get("real_or_noise") else {}),
                **({"warnings": e["warnings"]} if e.get("warnings") else {}))
