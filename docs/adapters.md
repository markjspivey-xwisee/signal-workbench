# Writing an adapter

An adapter is a plain Python class that turns your own logs, broker export or market data into one of the three
tables. Name it in the configuration as `module:Class`; the module must be importable (on `PYTHONPATH`, or installed).

```toml
[sources.signals]
adapter = "my_adapters:RunnerLogSignals"
path = "logs"                 # optional; passed to the class, resolved beside the configuration file
pattern = "run_*.log"         # any other key is passed as a keyword argument
```

The class is built as `Class(path, config, **options)`, where `path` is a `pathlib.Path` or `None` and `config` is
the loaded configuration (use `config.timezone` and `config.session(timestamp)`).

## signals

```python
from signal_workbench.sources import Signal

class RunnerLogSignals:
    def __init__(self, path, config, pattern="*.log"):
        self.path, self.config, self.pattern = path, config, pattern

    def signals(self):
        for file in sorted(self.path.glob(self.pattern)):
            for record in parse(file):                     # your parser
                yield Signal(id=record.id, time=record.time,   # timezone-aware datetime
                             strategy="Gap fade", symbol=record.symbol, outcome=record.outcome,
                             price=record.price, measures={"spread_pct": record.spread, "fee_pct": record.fee})
```

`Signal` also takes `weight`, `position`, `unmodelled`, `locked` and `if_cleared`; they mean what the columns of the
same names mean in [data-contract.md](data-contract.md). How to describe a strategy of any shape (legs, exit styles,
session clocks, an exit model of your own) is in [strategies.md](strategies.md). An adapter is the right place to derive a measure a rule needs, for
example a ratio your logs only hold as two separate numbers.

## bars

```python
class VendorBars:
    def __init__(self, path, config, **options): ...

    def bars(self, date, symbols):
        """date: 'YYYY-MM-DD' session date. Return {symbol: [(minute, open, high, low, close, volume), ...]}
        in time order, where minute is the second value of config.session(bar_start_time)."""
```

It is called once per session with the symbols that have signals that day, so read only what is asked for.

Reading bars is usually the slow part of a build. Give the class one more method and the workbench keeps what it
read, per session date, and reuses it until the answer changes:

```python
    def fingerprint(self, date):
        """Anything JSON can hold that changes when the bars of this date would: typically the source file's
        name, modification time and size."""
        file = self.path / f"{date}.parquet"
        return [file.name, file.stat().st_mtime_ns, file.stat().st_size] if file.exists() else None
```

Without `fingerprint` nothing is cached and every build reads afresh.

## trades

```python
from signal_workbench.sources import Trade

class BrokerFills:
    def __init__(self, path, config, **options): ...

    def trades(self):
        yield Trade(signal_id="s0001", pnl=12.34)
        # or: Trade(signal_id=..., quantity=100, entry_price=5.10, exit_price=4.80, fees=1.25,
        #           entry_time=filled_at, exit_time=closed_at)     # optional, timezone-aware datetimes
        # shares closed by hand or by another tool: a row of their own with outside=True
```

With the two times, the gap between the model and the real result is split into entry timing and entry slippage,
and the fills are marked on the trade chart. With `outside=True` on the rows closed outside the strategy's own
orders, their exit gap is shown apart as "Closed outside".

Matching fills to signals is the adapter's job: only it knows how your broker's records relate to your signals.

## Keep private things private

An adapter usually knows your file layout, account and strategy. Keep it in your own repository; nothing requires
it to live here.
