<h1 align="center">Signal workbench</h1>

<p align="center">
  See every signal your trading system produced, the one rule that stopped it, and what each rule cost you.<br>
  Then find out whether a change would have helped, or whether that is noise.
</p>

<p align="center">
  <a href="https://markjspivey-xwisee.github.io/signal-workbench/"><b>Live demo</b></a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/data-contract.md">Data contract</a> ·
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/strategies.md">Strategies</a> ·
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/agents.md">AI sessions</a> ·
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/CHANGELOG.md">Changes</a>
</p>

<p align="center">
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/LICENSE"><img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-blue"></a>
  <img alt="Python 3.11 or later" src="https://img.shields.io/badge/python-3.11%2B-blue">
  <img alt="Standard library only" src="https://img.shields.io/badge/standard%20library-only-brightgreen">
  <a href="https://github.com/markjspivey-xwisee/signal-workbench/blob/main/CHANGELOG.md"><img alt="Version 0.8.1" src="https://img.shields.io/badge/version-0.8.1-informational"></a>
</p>

<p align="center">
  <a href="https://markjspivey-xwisee.github.io/signal-workbench/">
      <img alt="The what-if sliders: the maximum-spread limit is loosened step by step, and the totals, the funnel and the real-or-noise verdict follow" src="https://markjspivey-xwisee.github.io/signal-workbench/images/hero-light.gif" width="880">
  </a>
</p>

It builds **one self-contained HTML page** from three tables: your signals, minute bars, and (optionally) your real
results. The page works offline and sends nothing anywhere. It is not tied to any broker, data vendor or trading
framework, and nothing in this project can place or change an order.

Every picture here is the bundled **synthetic sample**: seeded random walks with made-up tickers and strategies.
The [live demo](https://markjspivey-xwisee.github.io/signal-workbench/) is that same page.

## What you can do

### Move a slider, and learn whether the difference is real

Every threshold in your configuration is a slider. Move one and the page re-tests every signal in the browser: which
would now be taken, which stopped, and the after-tax result. Under the totals it answers the question a total
cannot. The what-if is compared with your configured setting one session at a time, the sessions are resampled, and
the verdict is **likely better**, **likely worse**, **could be noise**, or **insufficient data** when a few sessions
carry the result. It also warns when a total flatters itself, as in the red box above.

### Replay one position on its chart

Click any signal. Its minute bars open with the entry, every leg of a scaled entry, where the configured exit closed
it, where a what-if exit would have, the stop as it trailed, and the real fill and close.

  <img alt="Trade replay: a position entered in three legs, the trailing stop, the configured and what-if exits and the real fills" src="https://markjspivey-xwisee.github.io/signal-workbench/images/trade-replay-light.png" width="100%">

### Put every session on one clock

The running result against the time of day, one line per session, so days can be compared and any one picked out.
Or all sessions added together, to see at what time of day the result is made or given back.

  <img alt="One line per session against the time of day, with one session highlighted" src="https://markjspivey-xwisee.github.io/signal-workbench/images/one-clock-light.png" width="100%">

### See which setting matters most

Every threshold and every part of the exit is swept one at a time and ranked by how far the after-tax total moves.
Each best value comes with its verdict, because the best value of a sweep was picked after the fact.

  <img alt="The sensitivity ranking: each setting, how far it moves the total, its best value and whether that is real or noise" src="https://markjspivey-xwisee.github.io/signal-workbench/images/sensitivity-light.png" width="100%">

### Replay the account's limits

A what-if scores each signal by itself; an account does not work that way. With an `[account]` table (daily loss
halt, most open positions, gross cap), the taken signals of every strategy are replayed as one account in time
order, showing what the limits would have forgone or saved.

  <img alt="Account limits: totals without and with the limits, and the signals each limit turned away" src="https://markjspivey-xwisee.github.io/signal-workbench/images/account-limits-light.png" width="100%">

### Measure how far the model is from the account

Every what-if is priced by a model. With real results in the trades table, the gap between the two is split into
buckets that add up to it: not filled, entry timing, entry slippage, exit, costs, size.

  <img alt="Model against real: where the difference between the real and the modelled result comes from" src="https://markjspivey-xwisee.github.io/signal-workbench/images/model-vs-real-light.png" width="100%">

<details>
<summary><b>More of the page</b>: the whole top of it, the grids, and the signals table</summary>
<br>

The top of the page: totals with max drawdown and the worst sessions, the warning and the verdict, the sliders, the
funnel of stopping rules, and the running result by session.

  <img alt="The top of the page" src="https://markjspivey-xwisee.github.io/signal-workbench/images/overview-light.png" width="100%">

Two rules at once, and every stop against every target. Click a cell to move there.

  <img alt="The two-rule grid and the exit grid" src="https://markjspivey-xwisee.github.io/signal-workbench/images/grids-light.png" width="100%">

Every signal with its measures, the rule that stopped it, and its modelled and real result. Sort, filter, download
as CSV.

  <img alt="The signals table" src="https://markjspivey-xwisee.github.io/signal-workbench/images/signals-light.png" width="100%">

</details>

Also on the page: a session replayed through the day with a play button, max drawdown and the tail beside every
total, a count of the settings you have tried with what luck alone would explain, and a link that reopens the exact
view.

## Quick start

Python 3.11 or later. It uses the standard library only; on Windows, installing it also brings `tzdata`, Python's
own time-zone data, which Windows does not have.

```
pip install signal-workbench
signal-workbench sample my-example
signal-workbench build my-example/workbench.toml
```

Open `my-example/workbench.html`.

`pip install signal-workbench` works once the first release is on the package index. Until then, or to run the
source as it is, install from a copy of this repository with `pip install .`, or do not install at all:
`PYTHONPATH=src python -m signal_workbench sample my-example` (on Windows, `pip install tzdata` first).

### With your own data

1. Write `signals.csv`: one row per signal, with `time, strategy, symbol, outcome`, a `price`, and one numeric column
   for every measure a rule tests (spread, fee, relative volume, whatever your system knew at that moment).
2. Provide minute bars as CSV, one file or one file per session.
3. Optionally provide `trades.csv` with the real result of each taken signal.
4. Describe your strategies, rules and exits in `workbench.toml`.
5. `signal-workbench validate workbench.toml`, then `signal-workbench build workbench.toml`.

The formats are in [docs/data-contract.md](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/data-contract.md). Anything that is not CSV is a small adapter you
write: [docs/adapters.md](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/adapters.md).

A strategy is data, not code: long or short, one entry or legs sharing a position, a fixed or trailing stop or an
exit model of your own, closed by the clock or after a hold, a session that starts the evening before, rules on
measures, the time of day, or a formula over measures. See [docs/strategies.md](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/strategies.md).

## Working with an AI chat session

`signal-workbench serve` lets your own Claude or ChatGPT session read the workbench, run what-ifs and propose
changes. It runs on your subscription: no API key lives here. `signal-workbench connect` prints the setup for a
desktop app. Details in [docs/agents.md](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/agents.md).

The rules are few, and they are enforced by what exists rather than by instruction:

- **An agent can read, run what-ifs and propose.** A proposal is a file with a reason and evidence the workbench
  computes itself: the verdict, the warnings, and how many settings were tried first.
- **Only a person approves**, at the command line. There is no tool that approves, edits the configuration, or
  changes a strategy file.
- **It never acts on a live system.** Nothing here reaches a broker or a running trading system. Approving a
  proposal changes what the workbench models; carrying a value into live trading stays your own separate step.
- **Anything reachable from outside is `--read-only`**, which removes proposing altogether.
- **Sessions can be held back.** `[model] hold_back = 5` closes the last five sessions to every what-if, on the page
  and for agents, and scores a proposed change on them once, for the person deciding.
- **A proposed rule is arithmetic, never code.** An agent may propose a rule as a formula over existing measures
  (`gap_pct / rvol <= 12`). Formulas pass a strict whitelist and are parsed, not executed.

Prefer an API key of your own to a chat session? `signal-workbench ask` is optional and off by default; the key is
read from an environment variable only, never stored and never printed.

## Documentation

| Document | What it covers |
|---|---|
| [Data contract](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/data-contract.md) | the three tables, `workbench.toml`, and exactly how every number is computed |
| [Describing a strategy](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/strategies.md) | sides, legs, exit styles, session clocks, formulas |
| [Adapters](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/adapters.md) | reading your own logs, broker export or market data |
| [AI sessions](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/agents.md) | connecting a chat session, proposals, the forward ledger, API-key mode |
| [Knowledge graph](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/graph.md) | strategies as data files, the whole build as RDF, and the [vocabulary](https://markjspivey-xwisee.github.io/signal-workbench/ns/) and where it is published |
| [Releasing](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/docs/releasing.md) | the maintainers' checklist: tests, version, the demo and vocabulary pages, the mirror |
| [Changes](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/CHANGELOG.md) | what each version added |

## What it is not

- **Not an account statement.** The modelled result is a model: one fixed position per signal, entered at the signal
  price, priced on minute bars. A stop and a target touched inside the same minute count as the stop.
- **Not a backtester of your strategy's logic.** A what-if moves thresholds and exits over the signals that were
  logged. It cannot find signals your system never logged, and it cannot let through a signal stopped for a reason
  that is not a rule in your configuration (no shares to borrow, an unfilled order).
- **Not proof.** A threshold tuned on the sessions it is scored on looks better than it is. The verdict judges the
  sessions it is given; it cannot see that a setting was picked by looking at them. Hold sessions back, and read the
  forward ledger for what happened after a change was chosen.
- **Not a trading system, and not advice.** It places no orders, sizes nothing, and connects to nothing. Nothing here
  is financial advice.
- **Not a hosted service.** You run it yourself, on your own data. There is no account and no server of ours.

## Status

Version 0.8.1. The data contract, the vocabulary and the agent tools may still change before 1.0. Not yet built:
Parquet input, rules on text columns, scaling out of a position, and re-running a strategy's own signal detection
with other settings. The API-key mode has been tested against a stand-in for the API only.

## Licence

MIT. See [LICENSE](https://github.com/markjspivey-xwisee/signal-workbench/blob/main/LICENSE).
