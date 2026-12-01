# Signal workbench

See every signal your trading system produced, the one rule that stopped it (or that it was taken), and what each
rule cost you.

**[Live demo (synthetic sample)](https://markjspivey-xwisee.github.io/signal-workbench/)**: the page below, built from
the bundled made-up data, to click through in a browser.

![The workbench page on the synthetic sample: totals, what-if sliders, the funnel of stopping rules and the running result](docs/images/overview.png)

*Every picture on this page is the bundled synthetic sample: seeded random walks with made-up tickers and strategies.*

Under the totals the page answers the question a total cannot: **is this difference real, or noise?** Every what-if
is compared with the configured setting one session at a time, the sessions are resampled, and the page says
"likely better", "could be noise", or "insufficient data" when a few sessions carry the result.

It builds a single self-contained HTML page from three tables: your signals, minute bars, and (optionally) your real
results. The page works offline and sends nothing anywhere. Nothing in this project can place or change an order.

It is not tied to any broker, data vendor or trading framework. The built-in readers take CSV files; anything else
is a small adapter you write (see [docs/adapters.md](docs/adapters.md)).

## What you see

**Move a slider, and every number follows.** Here the "Maximum spread" limit is loosened step by step: more signals
are taken, the funnel and the after-tax total are re-tested in the browser, and the what-if line pulls away from the
logged one.

![Animation: the maximum-spread slider moves from 1.2% to 3% and the tiles, funnel and chart update](docs/images/what-if.gif)

**It tells you when a total flatters itself.** This what-if closes positions earlier and lets through signals that
were never quoted, so the page says how many signals dropped out of the total and how many are charged a default fee.
A rule can hold several thresholds joined by "and" and "or".

![A what-if on a rule with three thresholds, with the warning box above it](docs/images/warning.png)

**Every signal, and the one rule that stopped it.** Sort, filter, and download what you see as CSV.

![The signals table: time, symbol, measures, the stopping rule or "Taken", modelled and real result](docs/images/signals.png)

**Two rules at once, every stop and target, and a session replayed through the day.**

![The two-rule grid, the exit grid and the session replay](docs/images/grids-replay.png)

**Every session on one clock.** The running result against the time of day: all sessions added together, or one
line per session so the days can be compared, with any one of them picked out.

![All sessions by time of day: added together, and one line per session with one highlighted](docs/images/all-days-one-clock.png)

**One position on its chart.** Click a signal and its minute bars open under the session replay: the entry, every
leg of a scaled entry, where the configured exit closed it, the stop as it trailed, the real fill and close. The
replay's slider shades what was still to come.

![The trade replay: a position entered in three legs, its trailing stop, the modelled exits and the real fills](docs/images/trade-replay.png)

Select another exit and the chart shows both: here the configured 20% stop against a what-if 10% stop and 20% target.

![The trade replay of a short with the configured exit and a what-if exit](docs/images/trade-replay-stop.png)

**What the account's limits would have done, where the model parts from the account, and which setting matters.**

![The account limits card, the model-against-real buckets and the sensitivity ranking](docs/images/limits-gap-sensitivity.png)

**Light or dark, following your system setting.**

![The same page in dark colours](docs/images/dark.png)

## What the page shows

- **Funnel.** All signals, the count stopped by each rule, and the count taken, as logged and under "what-if".
- **What-if sliders.** One per threshold in your configuration. Move one and the page re-tests every signal in the
  browser: which would now be taken, which would now be stopped, and the modelled result of each group. A rule can
  hold several thresholds joined by "and" and "or", such as "(volume and gap) or a small float".
- **Two-rule grid.** Pick any two sliders and see the after-tax result at every pair of values. Click a cell to move
  both sliders there.
- **Exit grid.** The same view over stops and targets.
- **Modelled exit.** Every signal with minute bars is priced under a grid of stops, targets and closing times. Pick
  another exit and every number on the page follows.
- **After-tax test.** Gross result, less a share of any gain, less fees. A rule change has to pay for itself after
  costs, not before.
- **Running result by session**, as logged against what-if, with the same numbers as a table.
- **Real or noise.** A verdict on every what-if from resampling the sessions, how many sessions it rests on, and,
  once you have tried several settings, how much of the difference luck alone would explain.
- **Max drawdown and the tail** beside each total: the deepest fall on the way, and the worst sessions.
- **Which setting matters most.** Every threshold and every part of the exit swept one at a time and ranked by how
  far the total moves, each best value with its verdict.
- **Account limits.** With an `[account]` table (daily loss halt, most open positions, gross cap), every strategy's
  taken signals replayed as one account in time order: what the limits would have forgone or saved.
- **Model against real.** With real results: why they differ from the model, split into not filled, entry timing,
  entry slippage, exit, costs and size.
- **Every session on one clock.** The running result against the time of day for all selected sessions: added
  together, or one line per session so days can be compared.
- **Session replay.** One session through the day in five-minute marks: what was open, what had closed, and the
  running result, with a play button.
- **Trade replay.** Click a signal: its minute bars with entry, legs, exits, stop, target and time-exit lines, the
  what-if exit beside the configured one, and the real fills.
- **Signals table.** Every signal with its measures, outcome, what-if outcome, modelled result and real result.
  Download what you see as CSV.
- **A link to the view.** The strategy, sessions, sliders and exit are kept in the page address, so a copied link
  reopens the same view.

- **Strategies as data files.** A strategy can live in a file of its own, as TOML or as JSON-LD. Drop a file in the
  folder and it is loaded: no code, no edit to the configuration.
- **Any strategy shape.** Long or short, one entry or legs sharing a position, a fixed or trailing stop or an exit
  model of your own, closed by the clock or after a hold, a session that starts the evening before, rules on
  measures, the time of day, or a formula over measures. See [docs/strategies.md](docs/strategies.md).
- **Sessions held back.** `[model] hold_back = 5` keeps the last five sessions out of every what-if, on the page and
  for agents, and scores a proposed change on them once.
- **A knowledge graph.** `signal-workbench graph` writes the configuration and every signal as RDF (Turtle or
  JSON-LD) against a small vocabulary shipped with the package, so the same data can be queried with SPARQL or joined with other
  graphs. See [docs/graph.md](docs/graph.md).

- **Connect your own AI chat session.** `signal-workbench serve` lets a Claude or ChatGPT session read the workbench,
  run what-ifs and propose changes, on that person's own subscription: no API key lives here. It can propose; only a
  person at the command line can approve. `signal-workbench connect` prints the setup for a desktop app, and
  `--read-only` removes proposing for anything reachable from outside. See [docs/agents.md](docs/agents.md).
  A session can also propose one new rule as a formula over existing measures; formulas are arithmetic only and
  are never run as code.
- **Or an API key of your own, if you prefer.** Off by default. `signal-workbench ask` puts a question to a model
  with a key read from an environment variable only: never stored, never printed.

A signal whose logged price is far from what actually traded (a bad feed price) is flagged and left out of the model
rather than counted as an enormous gain or loss.

## Try it

Needs Python 3.11 or later. No other dependencies.

```
pip install .
signal-workbench sample my-example
signal-workbench build my-example/workbench.toml
```

Open `my-example/workbench.html`. The sample data is synthetic: seeded random walks with made-up tickers.

Without installing: `PYTHONPATH=src python -m signal_workbench sample my-example`.

## Use your own data

1. Write `signals.csv`: one row per signal, with `time, strategy, symbol, outcome`, a `price`, and one numeric column
   for every measure a rule tests (spread, fee, relative volume, whatever your system knew at that moment).
2. Provide minute bars as CSV, one file or one file per session.
3. Optionally provide `trades.csv` with the real result of each taken signal.
4. Describe your strategies, rules and exits in `workbench.toml`.
5. `signal-workbench validate workbench.toml`, then `signal-workbench build workbench.toml`.
6. Optionally `signal-workbench graph workbench.toml` for the same data as RDF.

The formats are specified in [docs/data-contract.md](docs/data-contract.md).

## What the numbers mean, and do not mean

- The modelled result is **a model, not an account**: one fixed position per signal, entered at the signal price,
  priced on minute bars. A stop and a target touched inside the same minute count as the stop.
- "What-if" can let through a signal that a rule stopped, and stop a signal that was taken. It cannot let through a
  signal stopped for a reason that is not a rule in your configuration (no shares to borrow, an unfilled order):
  those stay as logged.
- A threshold tuned on the same sessions it is scored on will look better than it is. Keep sessions back:
  `[model] hold_back` enforces it. The real-or-noise verdict judges the sessions it is given; it cannot see that a
  setting was picked by looking at them.
- Account limits are a separate replay. The totals elsewhere do not apply them.
- Two things flatter a what-if total, and the workbench warns about both. An exit that closes earlier drops every
  signal that came after its closing time, so the total covers fewer signals. A signal a rule stopped early was often
  never quoted, so it has no spread or fee figure and is charged the default (zero unless you set one in `[costs]`).

## Status

Version 0.7.1. The data contract, the vocabulary and the agent tools may still change before 1.0. You run it yourself, on your own data: there is no hosted service and no account. Not yet built: Parquet input, rules on text columns,
scaling out of a position, and re-running a strategy's own pattern detection with other settings. The API-key mode
has been tested against a stand-in for the API only.

## Licence

MIT. See [LICENSE](LICENSE). Nothing here is financial advice.
