"""How many settings were tried before a change was proposed.

Try enough settings and one of them looks good by luck. The agent server therefore counts the distinct settings it
has scored for each strategy (every `what_if`, and every value a `sensitivity` sweep tried) in `trials.json` in the
proposals folder. A proposal carries the count and, from it, how much of its difference luck alone would explain.

The count is information for the person deciding. Nothing here refuses, delays or ranks anything.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

from . import stats
from .config import Config, Strategy

MAX_KEPT = 200_000                 # per strategy; beyond this the count still rises, the keys are no longer kept


def _file(config: Config) -> Path:
    return config.resolve(config.proposals) / "trials.json"


def _read(config: Config):
    try:
        doc = json.loads(_file(config).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and isinstance(doc.get("strategies"), dict) else {"strategies": {}}
    except (OSError, ValueError):
        return {"strategies": {}}


def key(st: Strategy, values, index, rule=None):
    """One setting: the thresholds that differ from the configured ones, the exit, and a proposed new rule if there
    is one. None for the configured setting itself, which is not a trial."""
    configured = {c.id: c.value for r in st.rules for c in r.conditions}
    changed = sorted((k, float(v)) for k, v in (values or {}).items() if configured.get(k) != v)
    if not changed and index == st.live_index and not rule:
        return None
    return hashlib.sha256(json.dumps([changed, index] + ([rule] if rule else []), sort_keys=True).encode()).hexdigest()[:16]


def add(config: Config, st: Strategy, settings, memory=None):
    """Count the settings in `settings` ([(values, exit index), ...], each optionally with a proposed rule as a third
    item) that were not tried before. With `memory` (a
    dict the caller keeps) nothing is written to disk: a read-only server counts for as long as it runs.
    Returns the number of distinct settings now on record for the strategy."""
    doc = memory if memory is not None else _read(config)
    mine = doc.setdefault("strategies", {}).setdefault(st.name, {"tried": 0, "since": None, "keys": {}})
    today = dt.datetime.now(config.timezone).date().isoformat()
    fresh = False
    for values, index, *rule in settings:
        k = key(st, values, index, *rule)
        if k is None or k in mine["keys"]:
            continue
        mine["tried"] += 1
        mine["since"] = mine["since"] or today
        if len(mine["keys"]) < MAX_KEPT:
            mine["keys"][k] = today
        fresh = True
    if fresh and memory is None:
        file = _file(config)
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, file)
        except OSError:
            pass                                             # a count that cannot be saved is only a lower count next time
    return mine["tried"]


def count(config: Config, st: Strategy, memory=None):
    """(distinct settings tried for the strategy, date of the first)."""
    mine = (memory if memory is not None else _read(config)).get("strategies", {}).get(st.name) or {}
    return int(mine.get("tried") or 0), mine.get("since")


def note(real_or_noise, tried, since=None):
    """What the count means for one difference, in numbers and a sentence. `real_or_noise` is a verdict from
    stats.verdict(). Information only."""
    out = stats.deflate(real_or_noise.get("difference_after_tax") or 0.0, real_or_noise.get("standard_error"), tried)
    usd = lambda x: f"{x:+,.2f}"
    when = f" since {since}" if since else ""
    if tried < 2 or not out["luck_allowance"]:
        out["reading"] = (f"{tried} setting{'' if tried == 1 else 's'} tried for this strategy through the agent server{when}: too few for luck in the choosing "
                          "to matter. What-ifs made on the page or in a script are not counted.")
    else:
        out["reading"] = (f"{tried} settings have been tried for this strategy through the agent server{when}. The best of {tried} settings that change nothing would "
                          f"still show about {usd(out['luck_allowance'])} by luck. Allowing for that leaves {usd(out['deflated_difference'])} of the "
                          f"{usd(out['difference_after_tax'])}. This is information, not a rule: the settings tried are related, so the true allowance is "
                          "smaller, and what-ifs made on the page or in a script are not counted.")
    return out
