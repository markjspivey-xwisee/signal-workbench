# Signal workbench

See every signal your trading system produced, the one rule that stopped it (or that it was taken), and what each
rule cost you.

![The workbench page on the synthetic sample: totals, what-if sliders, the funnel of stopping rules and the running result](docs/images/overview.png)

*Every picture on this page is the bundled synthetic sample: seeded random walks with made-up tickers and strategies.*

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
- **Session replay.** One session through the day in five-minute marks: what was open, what had closed, and the
  running result, with a play button.
- **Signals table.** Every signal with its measures, outcome, what-if outcome, modelled result and real result.
  Download what you see as CSV.
- **A link to the view.** The strategy, sessions, sliders and exit are kept in the page address, so a copied link
  reopens the same view.

- **Strategies as data files.** A strategy can live in a file of its own, as TOML or as JSON-LD. Drop a file in the
  folder and it is loaded: no code, no edit to the configuration.
- **A knowledge graph.** `signal-workbench graph` writes the configuration and every signal as RDF (Turtle or
  JSON-LD) against a small vocabulary shipped with the package, so the same data can be queried with SPARQL or joined with other
  graphs. See [docs/graph.md](docs/graph.md).

- **Connect your own AI chat session.** `signal-workbench serve` lets a Claude or ChatGPT session read the workbench,
  run what-ifs and propose changes, on that person's own subscription: no API key lives here. It can propose; only a
  person at the command line can approve. `signal-workbench connect` prints the setup for a desktop app, and
  `--read-only` removes proposing for anything reachable from outside. See [docs/agents.md](docs/agents.md).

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
- A threshold tuned on the same sessions it is scored on will look better than it is. Keep sessions back.
- Two things flatter a what-if total, and the workbench warns about both. An exit that closes earlier drops every
  signal that came after its closing time, so the total covers fewer signals. A signal a rule stopped early was often
  never quoted, so it has no spread or fee figure and is charged the default (zero unless you set one in `[costs]`).

## Status

Version 0.6. The data contract, the vocabulary and the agent tools may still change before 1.0. You run it yourself, on your own data: there is no hosted service and no account. Not yet built: Parquet input, rules on text columns,
and re-running a strategy's own pattern detection with other settings.

## Licence

MIT. See [LICENSE](LICENSE). Nothing here is financial advice.
