"""Formulas over measures: a rule can test a number worked out from the columns a signal already carries.

    formula = "gap_pct / rvol"
    formula = "abs(price - vwap) / price * 100"
    formula = "min(spread_pct, 2) + fee_pct"

The language is a strict whitelist, and small on purpose. An agent may propose a formula, so nothing in one can be
anything but arithmetic:

    numbers        12   0.5   1e-3
    names          a measure column, "price", or "time" (the signal's minute of its session)
    operators      +  -  *  /   and parentheses; a leading minus
    functions      min(a, b, ...)   max(a, b, ...)   abs(a)

There are no strings, comparisons, powers, attribute access, indexing, assignments or calls to anything else. The
text is read by the small parser below into a tree of plain lists; it is never given to eval(), exec() or compile().
The page receives the tree, not the text, and walks it with the same few rules, so Python and the browser agree on
every value (the tests compare them on random formulas).

A formula has no value (None) when a name it uses has no value for that signal, when it divides by zero, or when a
step overflows. The condition's `missing` setting then decides, as for any measure with no value.
"""
from __future__ import annotations

import math
import re

from .config import ConfigError

MAX_LENGTH, MAX_NODES, MAX_DEPTH = 300, 100, 20
FUNCTIONS = {"min": (2, 8), "max": (2, 8), "abs": (1, 1)}          # name: (fewest, most) arguments
TOKEN = re.compile(r"\s*(?:(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<op>[-+*/(),]))")


def parse(text):
    """The tree of a formula, as nested lists:
    ["n", 2.5]  ["v", "gap_pct"]  ["neg", x]  ["+", a, b]  ["-", a, b]  ["*", a, b]  ["/", a, b]  ["f", "min", a, b, ...]
    Raises ConfigError, worded for whoever wrote the formula, on anything outside the whitelist."""
    if not isinstance(text, str) or not text.strip():
        raise ConfigError("a formula must be text, like \"gap_pct / rvol\"")
    if len(text) > MAX_LENGTH:
        raise ConfigError(f"the formula is longer than {MAX_LENGTH} characters")
    tokens, at = [], 0
    while at < len(text):
        if not text[at:].strip():
            break
        m = TOKEN.match(text, at)
        if not m:
            raise ConfigError(f"formula {text!r}: {text[at:].strip()[0]!r} is not allowed. A formula may hold numbers, measure names, + - * / ( ) and "
                              f"the functions {', '.join(FUNCTIONS)}")
        kind = m.lastgroup
        tokens.append((kind, m.group(kind)))
        at = m.end()
    pos, nodes = 0, 0

    def peek():
        return tokens[pos] if pos < len(tokens) else (None, None)

    def take(value=None):
        nonlocal pos
        kind, got = peek()
        if kind is None or (value is not None and got != value):
            raise ConfigError(f"formula {text!r}: expected {value or 'a number, a name or ('} " + (f"before {got!r}" if kind else "at the end"))
        pos += 1
        return kind, got

    def node(*parts):
        nonlocal nodes
        nodes += 1
        if nodes > MAX_NODES:
            raise ConfigError(f"formula {text!r}: too long (more than {MAX_NODES} parts)")
        return list(parts)

    def sum_(depth):
        left = product(depth)
        while peek() in (("op", "+"), ("op", "-")):
            left = node(take()[1], left, product(depth))
        return left

    def product(depth):
        left = unary(depth)
        while peek() in (("op", "*"), ("op", "/")):
            left = node(take()[1], left, unary(depth))
        return left

    def unary(depth):
        if depth > MAX_DEPTH:
            raise ConfigError(f"formula {text!r}: nested more than {MAX_DEPTH} deep")
        if peek() == ("op", "-"):
            take()
            return node("neg", unary(depth + 1))
        if peek() == ("op", "+"):
            take()
            return unary(depth + 1)
        kind, got = take()
        if kind == "number":
            value = float(got)
            if not math.isfinite(value):
                raise ConfigError(f"formula {text!r}: the number {got} is too large")
            return node("n", value)
        if kind == "name":
            if peek() != ("op", "("):
                return node("v", got)
            if got not in FUNCTIONS:
                raise ConfigError(f"formula {text!r}: there is no function {got!r}; the functions are {', '.join(FUNCTIONS)}")
            take("(")
            args = [sum_(depth + 1)]
            while peek() == ("op", ","):
                take()
                args.append(sum_(depth + 1))
            take(")")
            fewest, most = FUNCTIONS[got]
            if not fewest <= len(args) <= most:
                raise ConfigError(f"formula {text!r}: {got}() takes {fewest if fewest == most else f'{fewest} to {most}'} argument{'s' if most > 1 else ''}")
            return node("f", got, *args)
        if got == "(":
            inner = sum_(depth + 1)
            take(")")
            return inner
        raise ConfigError(f"formula {text!r}: {got!r} is not expected there")

    tree = sum_(0)
    if pos < len(tokens):
        raise ConfigError(f"formula {text!r}: {tokens[pos][1]!r} is not expected there")
    return tree


def names(tree):
    """The measure names a formula reads."""
    if tree[0] == "v":
        return {tree[1]}
    return set().union(*(names(part) for part in tree[1:] if isinstance(part, (list, tuple))))


def freeze(tree):
    """The same tree as nested tuples, so a condition that holds it can be compared and hashed."""
    return tuple(freeze(part) if isinstance(part, (list, tuple)) else part for part in tree)


def thaw(tree):
    """And back to lists, the form the page is given."""
    return [thaw(part) if isinstance(part, (list, tuple)) else part for part in tree]


def value(tree, measure_of):
    """The formula's value for one signal: `measure_of(name)` gives a number or None. None when a name has no value,
    on division by zero, and when any step is not a finite number. The page's formulaValue() is this, line for line."""
    kind = tree[0]
    if kind == "n":
        return tree[1]
    if kind == "v":
        got = measure_of(tree[1])
        return None if got is None or isinstance(got, bool) or not math.isfinite(got) else float(got)
    if kind == "f":
        args = []
        for part in tree[2:]:
            x = value(part, measure_of)
            if x is None:
                return None
            args.append(x)
        if tree[1] == "abs":
            return -args[0] if args[0] < 0 else args[0]
        out = args[0]
        for x in args[1:]:
            if (x < out) if tree[1] == "min" else (x > out):
                out = x
        return out
    a = value(tree[1], measure_of)
    if a is None:
        return None
    if kind == "neg":
        return -a
    b = value(tree[2], measure_of)
    if b is None:
        return None
    if kind == "/":
        if b == 0:
            return None
        out = a / b
    else:
        out = a + b if kind == "+" else a - b if kind == "-" else a * b
    return out if math.isfinite(out) else None
