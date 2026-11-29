# Data contract (version 0.1)

Three tables and one configuration file. The built-in readers take CSV (plain or `.gz`); an adapter can produce the
same tables from anything else.

## Times

- ISO 8601 (`2030-01-07T09:31:00-05:00`, or `...Z`), or a Unix epoch in seconds, milliseconds, microseconds or
  nanoseconds.
- A time with no zone is read in `[workbench] timezone`.
- A bar's time is the **start** of its minute.
- Each timestamp belongs to a session date: its local calendar date. Set `[workbench] session_rollover = "21:00"`
  if your market's day starts the evening before; times from then on belong to the next date.

## signals

One row per signal: each time your system decided something about a symbol.

| Column | Required | Meaning |
|---|---|---|
| `time` | yes | when the signal fired |
| `strategy` | yes | must match a `[[strategy]]` name; other rows are skipped with a note |
| `symbol` | yes | |
| `outcome` | yes | `taken`, or the `key` of the rule that stopped it, or any other label |
| `id` | no | unique; needed to match real results. Defaults to the row number |
| `price` | no | the signal price. Without it the signal cannot be modelled |
| `side` | no | `short` or `long`; defaults to the strategy's side |
| `detail` | no | free text shown in the table |
| anything else | no | a **measure**: a number known when the signal fired. Empty cells are allowed |

Exactly one outcome per signal. If several rules would have stopped it, log the first one your system applied.

## bars

Minute bars for the symbols that have signals: `symbol, time, open, high, low, close, volume`. `open` and `volume`
are optional. Either one file, or a folder with one file per session date named `YYYY-MM-DD.csv` (or `.csv.gz`).
Only bars after a signal's minute are used.

## trades (optional)

One row per taken signal: `signal_id`, and either `pnl`, or `quantity`, `entry_price`, `exit_price` (and optional
`fees`), from which the result is computed using the signal's side. Several rows for one signal are added up.

## workbench.toml

```toml
[workbench]
title = "My workbench"
timezone = "America/New_York"
notional = 1000            # modelled position per signal
tax_rate = 0.30            # 0 turns the tax part of the test off
# session_rollover = "21:00"

[costs]
fee_column = "fee_pct"         # measure holding a per-signal cost, in percent of the position
spread_column = "spread_pct"   # measure holding the quoted spread, in percent of the price
default_fee_pct = 0.0          # used where a signal has no figure
default_spread_pct = 0.0

[sources.signals]
path = "signals.csv"           # adapter = "csv" is the default
[sources.bars]
path = "bars"
[sources.trades]
path = "trades.csv"

[[strategy]]
name = "Gap fade"
side = "short"
# notional = 500               # overrides [workbench] notional
  [strategy.exit]              # the exit as you trade it
  stop_pct = 20                # percent against the position; leave out for none
  target_pct = 30              # percent in its favour; leave out for none
  time = "15:55"               # required: the latest a position is held
  [strategy.exit_grid]         # the other exits to price every signal under
  stops = [10, 20, 40]
  targets = [10, 20, 30]
  times = ["11:00", "15:55"]
  [[strategy.rule]]
  key = "spread"               # the outcome label your signals carry when this rule stopped them
  label = "Maximum spread"
  column = "spread_pct"        # a measure, or "price"
  op = "<="                    # a signal passes when  column op value ; one of <= >= < >
  value = 1.0                  # the threshold you trade with
  min = 0.1                    # slider range
  max = 4
  step = 0.1
  unit = "%"
  missing = "pass"             # what a signal with no value does: "pass" or "fail"
```

## How a signal is scored

- Entry at `price`. Stop checked before target on each later minute. Otherwise closed at the last minute close
  before the exit time.
- Dollars = return x notional, less spread once, less the fee.
- After-tax total = gross, less `tax_rate` of a positive gross, less fees.
