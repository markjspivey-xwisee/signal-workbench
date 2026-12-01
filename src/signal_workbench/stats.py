"""Is a what-if difference real, or noise? Standard library only, and deterministic: the same sessions give the
same answer on every run, and the page computes the same numbers in the browser.

The unit is the session. A what-if is compared with the log one session at a time (the same sessions, the same
signals: a paired comparison), and sessions are resampled in short runs of neighbours so that a good or bad week
stays together (a circular block bootstrap).
"""
from __future__ import annotations

import math

RESAMPLES = 2000
SEED = 20300107
MIN_CHANGED = 5        # fewer sessions than this differ at all: too little to judge
MIN_BREADTH = 5.0      # the result rests on fewer sessions than this, in effect: too little to judge


def rng(seed):
    """A small seeded generator of numbers in [0, 1) (mulberry32). The page has the same one, so both resample the
    same sessions in the same order."""
    state = seed & 0xFFFFFFFF

    def imul(a, b):
        return (a * b) & 0xFFFFFFFF

    def draw():
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = imul(state ^ (state >> 15), 1 | state)
        t = ((t + imul(t ^ (t >> 7), 61 | t)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return draw


def add(values):
    """A plain running sum, left to right. Not the built-in sum(): that one corrects rounding as it goes, and the page,
    which adds the simple way, would then differ in the last digit."""
    total = 0.0
    for v in values:
        total += v
    return total


def after_tax(gross, fees, tax_rate):
    return gross - max(gross, 0.0) * tax_rate - fees


def block_length(n):
    return max(1, round(n ** (1 / 3)))


def bootstrap(sessions, tax_rate, resamples=RESAMPLES, seed=SEED, block=None):
    """`sessions`: one (gross as logged, fees as logged, gross what-if, fees what-if) per session, in time order.

    Returns the after-tax difference (what-if less as logged) of each resampling, sorted. Each resampling draws as
    many sessions as there are, in runs of `block` neighbours starting at random places, wrapping round the end."""
    n = len(sessions)
    if not n:
        return []
    block = block or block_length(n)
    draw = rng(seed)
    out = []
    for _ in range(resamples):
        ga = fa = gb = fb = 0.0
        k = 0
        while k < n:
            start = int(draw() * n)
            j = 0
            while j < block and k < n:
                s = sessions[(start + j) % n]
                ga += s[0]
                fa += s[1]
                gb += s[2]
                fb += s[3]
                j += 1
                k += 1
        out.append(after_tax(gb, fb, tax_rate) - after_tax(ga, fa, tax_rate))
    out.sort()
    return out


def breadth(differences):
    """(effective number of sessions, share of the largest). Twenty equal sessions give 20; one session carrying
    everything gives 1. It is the squared sum of the absolute differences over the sum of their squares."""
    total = add(abs(d) for d in differences)
    squares = add(d * d for d in differences)
    if not squares:
        return 0.0, 0.0
    return total * total / squares, max(abs(d) for d in differences) / total


def numbers(sessions, tax_rate, resamples=RESAMPLES, seed=SEED):
    """Everything the verdict is worded from, as plain numbers. The page computes the same dictionary."""
    n = len(sessions)
    ga, fa, gb, fb = (add(s[i] for s in sessions) for i in range(4))
    difference = after_tax(gb, fb, tax_rate) - after_tax(ga, fa, tax_rate)
    each = [(s[2] - s[3]) - (s[0] - s[1]) for s in sessions]              # per session, after costs, before tax
    changed = sum(1 for d in each if abs(d) > 0.005)
    eff, share = breadth(each)
    out = dict(sessions=n, sessions_changed=changed, difference=difference, effective_breadth=eff, top_session_share=share,
               resamples=resamples, block=block_length(n) if n else 0, low=None, high=None, spread=None)
    if not changed:
        out["verdict"] = "no_change"
        return out
    draws = bootstrap(sessions, tax_rate, resamples, seed)
    out["low"], out["high"] = draws[int(0.025 * resamples)], draws[min(resamples - 1, int(0.975 * resamples))]
    mean = add(draws) / len(draws)
    out["spread"] = math.sqrt(add((d - mean) * (d - mean) for d in draws) / len(draws))     # how far a resampling strays, typically
    if changed < MIN_CHANGED or eff < MIN_BREADTH:
        out["verdict"] = "insufficient_data"
    elif out["low"] > 0:
        out["verdict"] = "better"
    elif out["high"] < 0:
        out["verdict"] = "worse"
    else:
        out["verdict"] = "noise"
    return out


def risk(nets):
    """How bad it got, from the net result of each session in time order.

    max_drawdown    the largest fall of the running total from an earlier high, as a positive number
    worst_session   the lowest single session
    cvar_95         the average of the worst twentieth of the sessions (at least one): the tail, not the typical day
    tail_sessions   how many sessions that average covers"""
    if not nets:
        return dict(max_drawdown=0.0, worst_session=None, cvar_95=None, tail_sessions=0)
    running = peak = drawdown = 0.0
    for v in nets:
        running += v
        if running > peak:
            peak = running
        if peak - running > drawdown:
            drawdown = peak - running
    k = max(1, -(-len(nets) // 20))
    worst = sorted(nets)[:k]
    return dict(max_drawdown=drawdown, worst_session=worst[0], cvar_95=add(worst) / k, tail_sessions=k)


def inv_normal(p):
    """The standard normal value below which a share `p` of draws fall (Acklam's rational approximation, good to about
    nine digits). Written out rather than taken from the statistics module so the page can use the very same steps."""
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    if not 0 < p < 1:
        raise ValueError("p must lie strictly between 0 and 1")
    if p < 0.02425 or p > 1 - 0.02425:
        q = math.sqrt(-2 * math.log(p if p < 0.5 else 1 - p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
        return x if p < 0.5 else -x
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def expected_max(trials):
    """The largest of `trials` independent standard normal draws, on average: what the best of that many settings
    shows when none of them does anything. 0 for one trial. Blom's approximation, within about 0.03 of the truth."""
    if trials < 2:
        return 0.0
    return inv_normal((trials - 0.375) / (trials + 0.25))


def deflate(difference, standard_error, trials):
    """A difference with the luck of choosing taken off: `trials` settings were tried and this is the one put forward.
    `luck_allowance` is what the best of that many would show by luck alone; `deflated_difference` is what is left."""
    luck = expected_max(trials) * standard_error if standard_error else 0.0
    return dict(tried=trials, difference_after_tax=round(difference, 2), luck_allowance=round(luck, 2), deflated_difference=round(difference - luck, 2))


def sentence(v):
    """The verdict in plain words. `v` is what numbers() returned."""
    usd = lambda x: f"{x:+,.2f}"
    kind = v["verdict"]
    if kind == "no_change":
        return "No difference: the what-if and the log give the same result in every session."
    rng_text = f"95 of 100 resamplings of these sessions put it between {usd(v['low'])} and {usd(v['high'])}"
    if kind == "insufficient_data":
        return (f"Insufficient data. {v['sessions_changed']} of {v['sessions']} sessions differ, and the result rests on about "
                f"{v['effective_breadth']:.1f} of them in effect (the largest carries {v['top_session_share']:.0%} of the movement). "
                f"The after-tax difference of {usd(v['difference'])} is not yet a finding ({rng_text}).")
    if kind == "noise":
        return (f"Could be noise. The after-tax difference is {usd(v['difference'])}, but {rng_text}: a range that includes zero. "
                f"{v['sessions_changed']} of {v['sessions']} sessions differ.")
    word = "better" if kind == "better" else "worse"
    return (f"Likely {word}, on these sessions. The after-tax difference is {usd(v['difference'])}, and {rng_text}: all "
            f"{'above' if kind == 'better' else 'below'} zero. {v['sessions_changed']} of {v['sessions']} sessions differ. A change picked by "
            f"looking at these same sessions still flatters itself.")


def verdict(sessions, tax_rate, resamples=RESAMPLES, seed=SEED):
    """The real-or-noise verdict for a paired what-if, rounded for a report."""
    v = numbers(sessions, tax_rate, resamples, seed)
    out = dict(verdict=v["verdict"], sentence=sentence(v), difference_after_tax=round(v["difference"], 2),
               interval_95=None if v["low"] is None else [round(v["low"], 2), round(v["high"], 2)], sessions=v["sessions"],
               sessions_changed=v["sessions_changed"], effective_breadth=round(v["effective_breadth"], 1),
               top_session_share=round(v["top_session_share"], 2), standard_error=None if v["spread"] is None else round(v["spread"], 2),
               method=f"paired block bootstrap over sessions: {v['resamples']} resamplings in runs of {v['block']}")
    return out, v
