"""Optional: ask a model directly, with your own API key.

The documented way to put an AI on the workbench is to connect your own chat session (`signal-workbench serve`, see
docs/agents.md): it needs no key and this program then never calls a model. This module is the other way, for
someone who has an API key and no chat session to connect. It is off until the configuration switches it on:

    [agents.api]
    enabled = true
    key_env = "ANTHROPIC_API_KEY"     # the NAME of an environment variable. The key itself is never written down.

    signal-workbench ask workbench.toml "Which rule costs the most, and is that real or noise?"

The key is read from that environment variable when the command runs. It is never read from the configuration, never
written to a file, never printed and never put in an error message. The model is given the same tools a connected
session has, and nothing more: it can read, score what-ifs and (only with --propose) record a proposal that a person
must still approve at the command line. It cannot approve, change the configuration or reach a trading system.

It talks to the Messages API over plain HTTPS with the standard library, because this project brings no libraries of its own.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import ConfigError

API_VERSION = "2026-10-21"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# models that can decline a request on safety grounds and accept "fallbacks": the API then tries another model itself
WITH_FALLBACK = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
SECRET_KEYS = ("key", "api_key", "apikey", "token", "secret", "password", "authorization")


@dataclass(frozen=True)
class ApiSettings:
    key_env: str = "ANTHROPIC_API_KEY"
    model: str = "claude-opus-5-5"
    base_url: str = "https://api.anthropic.com"
    effort: str = "high"
    max_turns: int = 16
    max_tokens: int = 16000
    fallbacks: bool = True


def settings(raw):
    """The [agents.api] table of a configuration (the whole file as a dict). Raises ConfigError when the mode is off,
    or when the table holds something that looks like the key itself."""
    table = ((raw.get("agents") or {}).get("api")) or {}
    for name in table:
        if name.lower() in SECRET_KEYS:
            raise ConfigError(f"[agents.api] has '{name}': never put a key in the configuration. Put it in an environment variable and name that "
                              "variable in key_env. If a real key was saved in this file, treat it as leaked and replace it.")
    unknown = set(table) - {"enabled", "provider", "key_env", "model", "base_url", "effort", "max_turns", "max_tokens", "fallbacks"}
    if unknown:
        raise ConfigError(f"[agents.api]: unknown key(s) {', '.join(sorted(unknown))}")
    if table.get("enabled") is not True:
        raise ConfigError("asking a model directly is switched off. The usual way needs no key: connect your own chat session with 'signal-workbench "
                          "connect'. To use an API key of your own instead, set [agents.api] enabled = true (see docs/agents.md).")
    if table.get("provider", "anthropic") != "anthropic":
        raise ConfigError("[agents.api] provider: only \"anthropic\" is built in")
    out = ApiSettings(**{k: table[k] for k in ("key_env", "model", "base_url", "effort", "max_turns", "max_tokens", "fallbacks") if k in table})
    if not isinstance(out.key_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", out.key_env):
        raise ConfigError("[agents.api] key_env must be the NAME of an environment variable, like \"ANTHROPIC_API_KEY\", not the key")
    if not isinstance(out.model, str) or not out.model or out.effort not in EFFORTS:
        raise ConfigError(f"[agents.api] model must be a model id and effort one of {', '.join(EFFORTS)}")
    local = re.match(r"http://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(/|$)", str(out.base_url))
    if not (str(out.base_url).startswith("https://") or local):
        raise ConfigError("[agents.api] base_url must start with https:// (the key travels with every request)")
    for name in ("max_turns", "max_tokens"):
        value = getattr(out, name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ConfigError(f"[agents.api] {name} must be a whole number above 0")
    if not isinstance(out.fallbacks, bool):
        raise ConfigError("[agents.api] fallbacks must be true or false")
    return out


def key_from_environment(api: ApiSettings, environ=None):
    """The key, from the environment variable the configuration names, and from nowhere else."""
    key = (os.environ if environ is None else environ).get(api.key_env, "").strip()
    if not key:
        raise ConfigError(f"the environment variable {api.key_env} is not set. Set it in the shell that runs this command; do not put the key in a file here.")
    return key


def http_post(url, headers, body, timeout=600.0, retries=2, sleep=time.sleep):
    """One JSON request. Too many requests and server errors are tried again; other errors are worded and raised.
    Nothing here ever includes the headers (they hold the key) in a message."""
    data = json.dumps(body).encode("utf-8")
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, data=data, method="POST", headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = (json.loads(exc.read().decode("utf-8")).get("error") or {}).get("message") or exc.reason
            except (ValueError, OSError, AttributeError):
                detail = exc.reason
            if exc.code in (408, 409, 429) or exc.code >= 500:
                if attempt < retries:
                    wait = exc.headers.get("retry-after") if exc.headers else None
                    sleep(min(60.0, float(wait)) if wait and wait.replace(".", "", 1).isdigit() else 2.0 * (attempt + 1))
                    continue
            if exc.code == 401:
                raise ConfigError("the model API refused the key (401). Check the environment variable; the key is not shown here.") from None
            raise ConfigError(f"the model API answered {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < retries:
                sleep(2.0 * (attempt + 1))
                continue
            raise ConfigError(f"could not reach the model API: {getattr(exc, 'reason', exc)}") from None
    raise ConfigError("could not reach the model API")


SYSTEM = (" You are answering one question from the person who owns this workbench, at their command line. Use the tools to look before you answer. "
          "Give the answer in plain words with the figures that carry it. Whenever you report a what-if total, report its real-or-noise verdict and any "
          "warnings with it, and say how many settings you tried. If the data cannot answer the question, say so.")


def ask(workbench, api: ApiSettings, question, key, tools, instructions, post=http_post, note=lambda text: None):
    """Put `question` to the model and let it use `tools` (MCP tool definitions) through `workbench.call` until it
    answers. Returns the answer as text. `note` is told each tool call, for the person watching."""
    if not isinstance(question, str) or not question.strip():
        raise ConfigError("ask needs a question")
    headers = {"Content-Type": "application/json", "x-api-key": key, "anthropic-version": API_VERSION}
    body = {"model": api.model, "max_tokens": api.max_tokens, "system": instructions + SYSTEM, "output_config": {"effort": api.effort},
            "cache_control": {"type": "ephemeral"},
            "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]} for t in tools]}
    if api.fallbacks and api.model in WITH_FALLBACK:           # should the model decline on safety grounds, the API tries another itself
        headers["anthropic-beta"] = FALLBACK_BETA
        body["fallbacks"] = "default"
    allowed = {t["name"] for t in tools}
    messages = [{"role": "user", "content": question.strip()}]
    for _turn in range(api.max_turns):
        reply = post(api.base_url.rstrip("/") + "/v1/messages", headers, {**body, "messages": messages})
        content = reply.get("content") or []
        stop = reply.get("stop_reason")
        text = "\n".join(block.get("text", "") for block in content if block.get("type") == "text").strip()
        if stop == "refusal":
            why = (reply.get("stop_details") or {}).get("explanation") or "no reason was given"
            raise ConfigError(f"the model declined to answer: {why}")
        if stop != "tool_use":
            if stop == "max_tokens":
                text += "\n\n[The answer was cut off: it reached [agents.api] max_tokens.]"
            return text or "[The model gave no text.]"
        messages.append({"role": "assistant", "content": content})          # the whole reply goes back, unchanged
        results = []
        for block in content:
            if block.get("type") != "tool_use":
                continue
            name, args = block.get("name"), block.get("input") if isinstance(block.get("input"), dict) else {}
            note(f"{name} {json.dumps(args, separators=(',', ':'), ensure_ascii=False)[:200]}")
            try:
                if name not in allowed:
                    raise ConfigError(f"there is no tool {name!r}")
                out, failed = json.dumps(workbench.call(name, args, "ask (API key mode)"), separators=(",", ":"), ensure_ascii=False), False
            except Exception as exc:                                         # noqa: BLE001  the model reads the error and tries again
                out, failed = f"error: {exc}", True
            results.append({"type": "tool_result", "tool_use_id": block.get("id"), "content": out, **({"is_error": True} if failed else {})})
        messages.append({"role": "user", "content": results})               # every result of the turn in one message
    raise ConfigError(f"the model was still calling tools after {api.max_turns} turns ([agents.api] max_turns); nothing was answered")
