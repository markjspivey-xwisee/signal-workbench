# Describing a strategy: the contract

The workbench knows nothing about any particular strategy. A strategy reaches it as **data**: a table in
`workbench.toml` or a file of its own (TOML or JSON-LD, see [graph.md](graph.md)), and rows in the signals table.
This page says what that data can express, so a strategy of another shape can be loaded without touching the code.

The synthetic sample (`signal-workbench sample DIR`) holds three strategies chosen to differ in every respect below.

| | Gap fade | Breakout | Evening ladder |
|---|---|---|---|
| Where it is declared | `workbench.toml` | `strategies/breakout.jsonld` | `strategies/evening-ladder.toml` |
| Side | short | long | long |
| Entry | one signal, one position | one signal, one position | three legs sharing a position |
| Stop | fixed at the entry | fixed at the entry | trails the best price |
| Closed | by the clock | by the clock | after a hold, and never past a clock time |
| Rules | three thresholds | "(A and B) or C", and a threshold | a threshold, and the time of day |
| Trades | regular hours | regular hours | the evening before, in the next session date |

## What a strategy is, to the workbench

1. **Signals.** Each time the strategy decided something about a symbol: a time, a symbol, a price, and the outcome
   (taken, or what stopped it). Anything the strategy knew at that moment is a numeric column, a *measure*.
2. **Rules.** Thresholds over measures, the price, or the time of day, in the order the strategy applies them.
3. **An exit.** How a position is closed, and the other exits worth pricing.

Whatever logic finds the signals stays in your own system. The workbench starts from the signals it logged.

## Side

`side = "short"` or `"long"` on the strategy, and optionally a `side` column on a signal that overrides it. A strategy
that trades both ways is one strategy with a `side` on every signal.

## Entries in legs, and pairs

One row per leg. Legs that belong together share a value in the signals' **`position`** column, and each carries its
share of the strategy's notional in **`weight`**:

```
id,time,strategy,symbol,price,outcome,position,weight
s1,2030-01-07T18:20:00,Evening ladder,YABC,12.40,taken,L1,0.5
s2,2030-01-07T18:32:00,Evening ladder,YABC,12.25,taken,L1,0.3
s3,2030-01-07T18:55:00,Evening ladder,YABC,12.10,late,L1,0.2
```

- Each leg is a signal of its own: it passes or fails the rules by itself, is priced from its own price and time,
  and can be let through or stopped by a what-if by itself.
- A position counts **once** against `[account] max_positions`, however many legs it has.
- The trade chart draws every leg of a position together.
- A pair is two legs of one position with different symbols and sides.

Scaling **out** is not modelled: each leg leaves at its own modelled exit.

## The exit

```toml
[strategy.exit]
model = "fixed"          # how the stop behaves: "fixed" (default), "trailing", or your own
stop_pct = 5             # leave out for no stop
target_pct = 10          # leave out for no target
time = "15:55"           # closed by the clock ...
# hold_minutes = 45      # ... or after a hold. With a hold, `time` is optional: no position is held past it.

[strategy.exit_grid]     # the other exits every signal is priced under
stops = [3, 5, 8]
targets = [5, 10, 20]
times = ["12:00", "15:55"]     # with a hold: holds = [15, 45, 90]
```

| `model` | The stop |
|---|---|
| `fixed` | `stop_pct` from the entry price. It does not move. |
| `trailing` | `stop_pct` from the best price since entry. It follows a position that goes well and never moves back. A minute is tested against the stop as it stood before that minute. |
| `"module:function"` | your own, see below |

In every model the stop is checked before the target inside a minute, and a position not stopped or at target is
closed at the last minute close before its time exit.

A strategy closes **by the clock** (`time`, with `exit_grid.times`) or **after a hold** (`hold_minutes`, with
`exit_grid.holds`: a signal at 10:02 held 45 minutes is closed at the close of the 10:46 bar). Proposals and agent
tools name the same thing: `{"time": "13:00"}` for the first kind, `{"hold_minutes": 30}` for the second.

### An exit model of your own

When neither built-in model is how the strategy leaves a position, name a function:

```toml
[strategy.exit]
model = "my_exits:scale_to_breakeven"
```

```python
def scale_to_breakeven(side, entry, bars_after, stops, targets, ends):
    """bars_after: [(minute, high, low, close), ...] strictly after the signal's minute.
    stops, targets: the strategy's grid values (None = none). ends: for each value of the time axis, the last bar
    minute that still counts. Return two flat lists over every stop x target x time, in that nesting order: the
    return in basis points, and the minute of the bar the position was closed in. None where no bar exists."""
```

The module must be importable, like an adapter. The page, the what-if, the account replay and the session replay
read only those two lists, so they work with any exit model. The trade chart draws the stop and target lines for the
two built-in models only. What the three grid axes *mean* is then yours: the page still labels them stop, target and
time.

## Session clocks

One workbench has one clock: `[workbench] timezone`, and optionally `session_rollover`.

- **A day that is a calendar day** (most stock markets): no rollover. A session is the local date.
- **A day that starts the evening before** (futures, an evening session): `session_rollover = "17:00"`. Times from
  17:00 on belong to the next session date. Inside a session they come first: 22:00 is before 09:30.
- **A market that never closes**: no rollover, and a time exit before midnight, or a hold.

Every clock time in a strategy is read on that clock: the exit `time`, the exit grid's `times`, and thresholds on
the column `time`. Under a 17:00 rollover an exit at `"23:30"` closes evening positions half an hour before midnight
and is already past for a signal the next morning.

Strategies on different clocks (two time zones, or two rollovers) belong in two workbenches.

## What needs an adapter, and what cannot be said

- **A measure your logs hold as two numbers** (a ratio, a distance from a level): derive it in the adapter that
  reads the signals. See [adapters.md](adapters.md).
- **A signal that could not have traded at its price** (a limit never reached): give it `unmodelled` with the reason.
- **A reason no rule measures** (no shares to borrow): any outcome label, and `locked` so no slider lets it through.
- **Rules on text columns** are not built.
- **Sizing that depends on the account** (risk per trade, equity): the model is a fixed notional times the weight.
  Put the size the strategy would have used into `weight`.
- **Re-running the strategy's own signal detection** with other settings is not built. A what-if moves thresholds
  over the signals that were logged; it cannot find signals that were never logged.
