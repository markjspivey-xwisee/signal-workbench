# Changes

## 0.2.0

- Rules with several conditions, joined by "and" (same group) and "or" (another group). Each condition has a slider.
- Two-rule grid and exit grid: the after-tax result over every pair of values, with a click to move there.
- Session replay in five-minute marks, with a play button.
- Price check: a signal priced far from what traded is flagged and not modelled (`[model] price_check`).
- Signals can carry `weight`, `unmodelled`, `locked` and `if_cleared`.
- The view is kept in the page address; "Copy link to this view" shares it. The signals table downloads as CSV.
- The page data changed shape: a rule now holds a list of conditions. Rebuild pages made with 0.1.

## 0.1.0

- Data contract, CSV adapters, exit model, page, synthetic sample, tests.
