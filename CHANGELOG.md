# Changes

## 0.6.1

- A what-if now says what its total hides. It warns when signals have no result under the chosen exit (they came at or
  after its closing time) and so drop out of the total, and when newly taken signals carry no spread or fee figure and
  are charged the default. On the page, in `what_if`, in a proposal's evidence and in the forward ledger.

## 0.6.0

- Forward ledger: `signal-workbench proposals CONFIG forward`, and a `forward` tool for a connected session. Each
  approved change is scored on the sessions it was chosen from and, separately, on the sessions since.
- A rule can test the time of day: `column = "time"` with a clock time as its value.

## 0.5.0

- Minute bars already read are kept in `.workbench-cache` and reused while their source is unchanged. An adapter
  opts in with a `fingerprint(date)` method; the CSV reader has one.
- `signal-workbench connect` prints the setup for Claude Desktop and Claude Code.
- `serve --read-only` removes the `propose` tool. For HTTP: `--new-key`, `--per-minute` and `--log`.
- Agent server, from a test with a real client: money figures explained, compact results, filters validated,
  by-session detail optional, clearer errors, strategy names ignore case. It answers at once while data loads.

## 0.4.0

- `signal-workbench serve`: an MCP server, over stdin/stdout or HTTP, so a person's own Claude or ChatGPT session can
  read the workbench, score what-ifs and propose changes. It has no tool to approve or change anything.
- Proposals: one JSON file each, with evidence the workbench computes. `signal-workbench proposals` lists, shows,
  approves and rejects. Approved changes are read from `proposals/approved.json` at the next build.
- What-if in Python (`whatif.py`), the same rules as the page.

## 0.3.0

- A strategy can be a data file of its own, TOML or JSON-LD, named by `[workbench] strategies`.
- `signal-workbench graph` writes the configuration and every signal as RDF (Turtle or JSON-LD).
- A vocabulary (`ontology/signal-workbench.ttl`) and a JSON-LD context for strategy files; `signal-workbench ontology`
  copies them out. The vocabulary's namespace is a placeholder until the project has one of its own.
- The sample keeps its second strategy in `strategies/breakout.jsonld`.

## 0.2.0

- Rules with several conditions, joined by "and" (same group) and "or" (another group). Each condition has a slider.
- Two-rule grid and exit grid: the after-tax result over every pair of values, with a click to move there.
- Session replay in five-minute marks, with a play button.
- Price check: a signal priced far from what traded is flagged and not modelled (`[model] price_check`).
- Signals can carry `weight`, `unmodelled`, `locked` and `if_cleared`.
- The view is kept in the page address; "Copy link to this view" shares it. The signals table downloads as CSV.
- What-if equals as logged while a rule's sliders are at their configured values; the page counts the signals that
  today's values would decide differently, and a checkbox tests all history at today's values instead.
- The page data changed shape: a rule now holds a list of conditions. Rebuild pages made with 0.1.

## 0.1.0

- Data contract, CSV adapters, exit model, page, synthetic sample, tests.
