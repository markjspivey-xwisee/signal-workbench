# Data contract (version 0.7)

Three tables and one configuration file. The built-in readers take CSV (plain or `.gz`); an adapter can produce the
same tables from anything else.

## Times

- ISO 8601 (`2030-01-07T09:31:00-05:00`, or `...Z`), or a Unix epoch in seconds, milliseconds, microseconds or
  nanoseconds.
- A time with no zone is read in `[workbench] timezone`.
- A bar's time is the **start** of its minute.
- Each timestamp belongs to a session date: its local calendar date. Set `[workbench] session_rollover = "21:00"`
  if your market's day starts the evening before; times from then on belong to the next date. Clock times in a
  strategy (the exit time, a threshold on the time of day) are read on the same clock.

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
| `weight` | no | share of the strategy's notional this signal stands for; default 1. A ladder of four legs can carry 0.1, 0.2, 0.3, 0.4 |
| `position` | no | signals that share a value are legs of one position: a scaled entry, or the two sides of a pair. See [strategies.md](strategies.md) |
| `unmodelled` | no | a reason this signal could not have been traded at its price (say, a limit level never reached). It is shown and the signal is not modelled |
| `locked` | no | `yes` when the signal was stopped for something no rule measures. No slider lets it through |
| `if_cleared` | no | the outcome a what-if gives the signal once it passes every rule; default `taken`. Use it for sessions when the strategy was not trading yet (`paused`) |
| anything else | no | a **measure**: a number known when the signal fired. Empty cells are allowed |

Exactly one outcome per signal. If several rules would have stopped it, log the first one your system applied.

## bars

Minute bars for the symbols that have signals: `symbol, time, open, high, low, close, volume`. `open` and `volume`
are optional. Either one file, or a folder with one file per session date named `YYYY-MM-DD.csv` (or `.csv.gz`).
Only bars after a signal's minute are used to price it.

**Price check.** A signal is not modelled when its price is under half, or over double, what traded in its own minute
and the next minute with a bar. It is listed as "not modelled" with the reason. Change the factor with
`[model] price_check`, or set it to 0 to switch the check off.

## trades (optional)

One row per taken signal: `signal_id`, and either `pnl`, or `quantity`, `entry_price`, `exit_price` (and optional
`fees`), from which the result is computed using the signal's side. Several rows for one signal are added up.

Two more optional columns, `entry_time` and `exit_time`, say when it was filled and when it was closed. With them
the gap to the model is split further (see "Model against real") and the fills are drawn on the trade chart.

An optional `outside` column (`1`, `true` or `yes`) marks a row closed outside the strategy's own orders: by hand, or
by another tool. Its exit is counted apart as "Closed outside". When part of a position was closed by hand, give that
part a row of its own with its own `quantity` and `exit_price`.

## workbench.toml

```toml
[workbench]
title = "My workbench"
timezone = "America/New_York"
notional = 1000            # modelled position per signal
tax_rate = 0.30            # 0 turns the tax part of the test off
# session_rollover = "21:00"
# strategies = ["strategies/*.toml", "strategies/*.jsonld"]   # strategies kept in files of their own: see graph.md

[costs]
fee_column = "fee_pct"         # measure holding a per-signal cost, in percent of the position
spread_column = "spread_pct"   # measure holding the quoted spread, in percent of the price
default_fee_pct = 0.0          # used where a signal has no figure
default_spread_pct = 0.0

[model]
price_check = 2.0              # see "Price check" above; 0 = off
replay_step = 5                # minutes between the marks of the session replay
cache = ".workbench-cache"     # minute bars already read are kept here and reused while their source file is unchanged; false = keep nothing
hold_back = 0                  # keep the last N sessions out of every what-if: see "Sessions held back"
chart = "all"                  # minute bars kept on the page for the trade chart: "all" signals, "taken" only, or "none"
chart_max_bars = 400000        # and at most this many bars; taken signals and the latest sessions come first

[account]                      # optional: limits of the whole account, see "Account limits"
daily_loss = 500               # once a session's realised result is this far down, no new position that session
max_positions = 5              # at most this many positions open at once
max_gross = 10000              # at most this much notional open at once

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
  [strategy.exit]              # the exit as you trade it: every form it can take is in strategies.md
  # model = "trailing"         # the stop follows the best price since entry; default "fixed" at the entry price
  stop_pct = 20                # percent against the position; leave out for none
  target_pct = 30              # percent in its favour; leave out for none
  time = "15:55"               # the latest a position is held. Or hold_minutes = 45, to close after a hold
  [strategy.exit_grid]         # the other exits to price every signal under
  stops = [10, 20, 40]
  targets = [10, 20, 30]
  times = ["11:00", "15:55"]
  [[strategy.rule]]
  key = "spread"               # the outcome label your signals carry when this rule stopped them
  label = "Maximum spread"
  column = "spread_pct"        # a measure, "price", or "time" (see below)
  op = "<="                    # a signal passes when  column op value ; one of <= >= < >
  value = 1.0                  # the threshold you trade with
  min = 0.1                    # slider range
  max = 4
  step = 0.1
  unit = "%"
  missing = "pass"             # what a signal with no value does: "pass" or "fail"
```

### A rule with several conditions

Give the rule `[[strategy.rule.condition]]` tables instead of a `column` of its own. Each condition is a threshold
with its own slider. Conditions with the same `group` must all pass; the rule passes when any one group passes.
This one reads "(relative volume and gap) or a small float":

```toml
  [[strategy.rule]]
  key = "momentum"             # still the outcome label of the signals this rule stopped
  label = "Momentum screen"
    [[strategy.rule.condition]]
    key = "rvol"
    label = "Relative volume at least"
    column = "rvol"
    op = ">="
    value = 3.0
    min = 1
    max = 10
    [[strategy.rule.condition]]
    key = "gap"
    label = "and gap at least"
    column = "gap_pct"
    op = ">="
    value = 20
    min = 0
    max = 120
    [[strategy.rule.condition]]
    key = "float"
    label = "or float under"
    column = "float_m"
    op = "<"
    value = 10
    min = 1
    max = 100
    group = 2                  # default 1
    missing = "fail"
```

A price range is the same thing with two conditions on `price` in one group.

### A rule on the time of day

The column `time` is the signal's own time of day, in the configured time zone. Write the threshold as a clock time:

```toml
  [[strategy.rule]]
  key = "late"
  label = "No entries after"
  column = "time"
  op = "<="
  value = "10:30"
  min = "09:30"                # default: two hours either side of the value
  max = "12:00"
  # step = 5                   # minutes
```

The slider shows clock times. Inside, and in proposals and agent tools, the value is minutes after midnight of the
session (630 for 10:30); an agent may send `"10:30"`. A time window is two conditions on `time` in one group.

### A rule on a formula

A threshold can test a number worked out from several columns. Give `formula` in place of `column`:

```toml
  [[strategy.rule]]
  key = "stretch"
  label = "Gap per unit of relative volume"
  formula = "gap_pct / rvol"
  op = "<="
  value = 12
  min = 0
  max = 60
  # always = true              # see below
```

A formula is arithmetic and nothing else:

| It may hold | |
|---|---|
| numbers | `12`, `0.5`, `1e-3` |
| names | a measure column, `price`, or `time` (the signal's minute of its session) |
| operators | `+ - * /`, parentheses, a leading minus |
| functions | `min(a, b, ...)`, `max(a, b, ...)`, `abs(a)` |

There are no strings, comparisons, powers, attribute access or other functions, and a formula is at most 300
characters. The text is read by a small parser of the workbench's own and never run as code, which is what makes it
safe for an agent to propose one. The page is given the parsed tree and walks it by the same rules as Python, so the
two agree on every value; the tests compare them on random formulas.

A formula has **no value** for a signal when a column it reads is empty for that signal, when it divides by zero, or
when a step overflows. The condition's `missing` then decides, as for any empty measure. It can stand anywhere a
`column` can: on a rule, or on one condition of a rule with several.

**`always = true`** says the system that wrote the log never applied this rule. No signal carries its key, so there
is no logged decision to keep, and every what-if tests every signal against it, wherever its slider stands. With
such a rule in the configuration, "what-if" differs from "as logged" before any slider moves: the difference is what
the rule would have done. A rule added by an approved proposal is one of these (see [agents.md](agents.md)). Once
your own system applies the rule and logs its key, write it into the configuration without `always`.

## What-if, exactly

Limits change over time, so a signal's logged decision may not be what today's configured value would decide. The
page therefore **holds** a rule while all of its sliders sit at their configured values: a held rule repeats the log
instead of re-testing. With every slider at its configured value, what-if equals as logged. Move a slider and that
rule tests every signal at the slider's value.

1. A held rule stops exactly the signals logged with its key. A moved rule stops every signal that fails it, whatever
   the signal was logged as.
2. Otherwise a signal logged as `taken` stays taken.
3. Otherwise a signal whose logged outcome is a rule key, and that is not `locked`, has passed the rule that stopped
   it. It never reached the held rules, so those are tested at today's values. If it passes them too it becomes
   `if_cleared` (`taken` unless you said otherwise).
4. Every other signal keeps its logged outcome: a slider cannot conjure shares to borrow or fill an order.

A signal logged as stopped by a rule, but carrying none of that rule's numbers, stays stopped by it at any slider
value. The page counts the signals that today's values would decide differently, and a checkbox switches the holding
off to test all history at today's values.

## How a signal is scored

- Entry at `price`. Stop checked before target on each later minute. Otherwise closed at the last minute close
  before the exit time, or at the end of the hold. A trailing stop, a hold, and an exit model of your own are
  described in [strategies.md](strategies.md).
- Dollars = return x notional x weight, less spread once, less the fee.
- The session replay follows the exit as configured: at each mark an open position is valued at the last minute
  close before the mark, and a closed one at its final result.
- After-tax total = gross, less `tax_rate` of a positive gross, less fees.

Beside each total, how bad it got on the way, from the net result (after spread and fees) of every session in order:

- **Max drawdown**: the largest fall of the running total from an earlier high. A total that only ever rose has none.
- **The tail** (`cvar_95`): the average net result of the worst twentieth of the sessions, and at least one session.
  With twenty sessions or fewer it is simply the worst session; `tail_sessions` says how many it covers.

Two settings with the same total are not the same if one of them got there through a hole twice as deep.

## Every session on one clock

The card "Through the day: every session on one clock" draws the running modelled result against the **time of
day**, for all the sessions in the selected range at once. Its "Lines" selector has two forms:

- **One pair of lines: all sessions added together by time of day.** At each mark, the result so far of every
  selected session added up, as logged and what-if. It shows at what time of day the result is made or given back.
- **One line per session, all on this chart.** Each session is a line of its own on the same clock, so days can be
  compared: what-if or as logged, chosen beside it. Move over a line for its date, its value at that time and its
  total; click it, or pick it under "Highlight", to keep it standing out. With many sessions the other lines fade.

A session's line is flat at zero before its first entry and ends on that session's total, so the line ends add up to
the end of the summed line, and the same holds at every time on the way. The table under the chart lists each
session's end, with its lowest and highest point.

It follows the page's sessions, strategy and sliders. Like the session replay it uses the marks of the configured
exit (`[model] replay_step`, five minutes unless changed), values an open position at the last minute close before
the mark, and is after spread and fees. The dashed line is the session replay's time. With a `session_rollover` the
clock starts the evening before: 22:00 comes before 09:30.

## Trade replay

The session replay steps one session through the day. Click any row of it, or any row of the signals table, and the
card opens a **trade chart** underneath: that symbol's minute bars for the session (each grey stick a minute's high
to low, the line joining the closes), with

- a triangle at every entry: filled when the signal was taken, hollow when it was not, and every leg of a position
  numbered when signals share a `position`;
- a cross where the **configured exit** closed each leg, and a second cross where the **what-if exit** would have,
  when another exit is selected;
- the stop and the target of the clicked signal as dashed lines from its entry to its exit (a trailing stop is drawn
  as it moved), and the time exit as an upright line;
- a ring at the real fill and the real close, when the trades table gives `entry_time` and `exit_time`.

The slider and the Play button of the session replay move a cursor across the chart and shade what was still to
come. The table under the chart says, for every leg, how it left (stop, target, trailing stop or time), when, at
what price, and its modelled and real result. The open chart is part of the page address, so a copied link reopens
it.

The bars come with the page: from half an hour before a symbol's first signal to a little past the latest it could
be held. That is most of a page's size. `[model] chart = "taken"` keeps bars for taken signals only, `"none"` keeps
none, and `chart_max_bars` caps the total. Exits are modelled on minute bars; they are not fills.

## Model against real

Every what-if is priced by the model, so it matters how far the model is from the account. For each signal taken as
logged that has a modelled result under the configured exit, the gap

    gap = real result - modelled net result

is split into buckets that add up to it exactly. The page's "Model against real" card and the `model_vs_real` agent
tool show the buckets over the selected sessions.

| Bucket | What it measures |
|---|---|
| Not filled | the signal has no row in the trades table: the model counted a trade that did not happen |
| Entry timing | the market moved between the signal and the minute of the fill. Needs `entry_time`; the market price is the open of that minute's bar |
| Entry slippage | the fill price against the market in that minute (against the signal price when the fill has no time) |
| Exit | the real exit price against the modelled exit price, on the shares the strategy closed itself |
| Closed outside | the same, on the shares closed outside the strategy's own orders (trade rows marked `outside`). A large figure here says the account's result reflects exits the strategy did not make, so the model cannot be expected to match it |
| Costs | real `fees` against the modelled spread and fee |
| Size | the real position against the modelled notional, at the modelled return |
| Not broken down | the trade row gives `pnl` and no prices, so nothing can be split |

All but "Size" are measured on the real quantity, so they are dollars really made or lost. A negative bucket is
money the model counted and the account did not make. Several trade rows for one signal are one fill at their
average prices.

## Account limits

A what-if scores each signal by itself. An account does not work that way: a daily loss limit stops the day, and a
cap on open positions turns the next signal away. Which signals those are depends on the order things happened in.
With an `[account]` table, the taken signals of **every strategy** are replayed as one account, session by session,
minute by minute:

- **`daily_loss`**: once the session's realised result (closed positions, after spread and fees) is that far down,
  no new position is opened that session. Positions already open run to their own exit.
- **`max_positions`**: a signal is turned away while that many positions are open. Signals that share a `position`
  are legs of one position and count once.
- **`max_gross`**: a signal is turned away when its notional would take the open notional above the cap.

Inside one minute, entries are handled before exits (the conservative order for the two caps). A position opens in
its signal's minute and closes in the minute its modelled exit happened. A signal with no modelled result cannot be
placed in time and is left out.

The page's "Account limits" card, the `account` block of a `what_if` answer and of a proposal's evidence, and the
`summary` tool all show the same thing: the after-tax total without the limits and with them, how many signals each
limit turned away and what those would have made, and so what the limits would have **forgone or saved**. In a
what-if the selected strategy changes and the other strategies stay as logged.

The other totals on the page and in the tools do **not** apply these limits. Leave a limit out to switch it off, and
the table out for no limits at all. This is a replay of a modelled past: nothing here sizes or places an order.

## Which setting matters most

The page panel of that name, and the `sensitivity` agent tool, answer "where should I look first?".

- Every threshold is swept over its slider range (nine evenly spread values on its step, and the value it has now).
  Every part of the exit (stop, target, closing time) is swept over the strategy's exit grid.
- One setting moves at a time. Every other setting stays where the sliders stand (as configured, for a tool call
  that names no values).
- Settings are ranked by **how far the after-tax total moves** across the sweep.
- Each setting's best value is compared with the log and given its real-or-noise verdict and 95% interval.

It is a guide to where to look, not a result. The best value of a sweep was picked after the fact, and with several
settings tried some look good by luck. Sessions held back are left out.

## Sessions held back

A threshold tuned on the sessions it is scored on looks better than it is. `[model] hold_back = 5` keeps the last
five sessions out of every what-if, and it is enforced, not a promise:

- In those sessions a signal that was taken keeps its result under the configured exit and nothing else. A signal
  that was not taken keeps no modelled result at all. The page and the agent tools are given the data in that form,
  so no slider, exit, grid or tool can score a change there.
- On the page the held-back sessions still show as logged, marked "(held back)", and count as logged in every total.
- `what_if` leaves them out and says how many it left out. The verdict covers the other sessions only.
- When a change is **proposed**, it is scored on the held-back sessions once and the score is stored with the
  proposal. `proposals list` and `proposals show` print it for the person deciding. A connected session is told only
  that it was scored: a proposer who could read the score could fit the sessions that were kept back.
- Each proposal for a strategy scored on the same held-back sessions is counted ("look number 3"). Every look spends
  some of their honesty.

The window rolls: as new sessions arrive, the oldest held-back one opens. The forward ledger is not affected; it
always covers every session.

## Real or noise

A what-if total is one number from a handful of sessions. Every what-if therefore carries a verdict on its difference
from the configured setting, on the page, in `what_if`, and in a proposal's evidence.

- The comparison is **paired**: the same sessions and the same signals, as logged under the configured exit against
  the what-if. The unit is the session.
- The sessions are resampled 2,000 times in short runs of neighbours (a circular block bootstrap, run length the cube
  root of the number of sessions), so a good or bad week stays together. Each resampling gives an after-tax
  difference; the middle 95% of them is the interval.
- **Effective breadth** says how many sessions the result rests on: the squared sum of the per-session differences
  (in absolute value) over the sum of their squares. Twenty equal sessions give 20. One session carrying everything
  gives 1.

| Verdict | When |
|---|---|
| `no_change` | no session differs |
| `insufficient_data` | fewer than 5 sessions differ, or the effective breadth is under 5: a few sessions carry it |
| `better` / `worse` | the 95% interval lies wholly above / below zero |
| `noise` | the interval includes zero |

The resampling is seeded, so the same data gives the same verdict on every run, and the page and Python agree to the
last digit. The verdict judges these sessions only. It cannot see that a change was picked by looking at them: for
that, keep sessions back and read the forward ledger.
