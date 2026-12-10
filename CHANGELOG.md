# Changes

## Unreleased

- **Closed outside.** A trade row may be marked `outside`: closed by hand, or by another tool, not by the
  strategy's own orders. In "Model against real" (the page card and `model_vs_real`) the exit gap of those shares is
  a bucket of its own, "Closed outside", so the strategy's own exits can be judged apart from exits made around it.
  CSV: an `outside` column (`1`, `true`, `yes`); Python: `Trade(outside=True)`. The sample closes a few fills partly
  by hand.

## 0.8.1

- **Fixed on Windows:** a fresh install could not read any time zone ("not a known time zone name"), because
  Windows has no time-zone database of its own. The package now depends on `tzdata` on Windows only, and the error
  says what to install when the data is missing. Everywhere else it still needs nothing but Python.
- Ready for the package index: project links, classifiers, an SPDX licence, and `README.pypi.md`, the README with
  full addresses for where it is shown away from the repository (`tools/pypi_readme.py` writes it).
- Workflows: `tests.yml` runs the tests on Linux and Windows for Python 3.11 to 3.13; `publish.yml` publishes to
  PyPI when a GitHub release is published, by Trusted Publishing, with no stored token.
- The pages build also publishes the README's pictures under `images/`.
- Docs: where the vocabulary is published (the w3id.org namespace, the files on GitHub Pages, and a mirror on
  interego that may lag a release), and `docs/releasing.md`, the maintainers' release checklist.

## 0.8.0

- **Breaking: the vocabulary has its real namespace**, `https://w3id.org/signal-workbench/ns#`, in place of the
  placeholder `https://signal-workbench.invalid/ns#`. A graph or JSON-LD file written by 0.7 or earlier uses the old
  name: write it again, or replace the prefix. Strategy files that point at `context.jsonld` need only the new copy of
  that file (`signal-workbench ontology DIR`).
- The vocabulary is published: a page for people, the Turtle and the JSON-LD context, on GitHub Pages behind a
  permanent w3id.org address (see `docs/graph.md`). The ontology now states its title, description, licence, source
  and preferred prefix.
- `tools/build_pages.py` builds everything the project publishes (the demo page and the vocabulary files) in one go.

## 0.7.1

- **Every session on one clock.** A card that draws the running modelled result against the time of day for all
  selected sessions at once: one pair of lines with the sessions added together, or one line per session to compare
  days, with hover, click and a "Highlight" picker to tell them apart. Each line ends on its session's total.

## 0.7.0

- **Real or noise.** Every what-if carries a verdict on its difference from the configured setting: a paired block
  bootstrap over sessions (95% interval), an effective breadth, and "insufficient data" when a few sessions carry
  the result. On the page, in `what_if`, in proposal evidence, in `proposals list` and in the forward ledger.
- **Sessions held back.** `[model] hold_back = N` closes the last N sessions to every what-if on the page and in the
  agent tools, and scores a proposal on them once, for the person deciding. A connected session never sees the score.
- **Sensitivity.** A "Which setting matters most" panel and a read-only `sensitivity` tool: each threshold and each
  part of the exit swept one at a time, ranked by how far the after-tax total moves, each best value with its verdict.
- **Account limits.** An optional `[account]` table (`daily_loss`, `max_positions`, `max_gross`) replayed in time
  order over every strategy, showing what the limits would have forgone or saved.
- **Settings tried.** The agent server counts the distinct settings scored for a strategy; a what-if and a proposal
  carry the count and a deflated difference. Information, never a gate. The page keeps its own count.
- **Max drawdown and the tail** (`cvar_95`) beside every total.
- **Model against real.** The gap between real and modelled results in buckets: not filled, entry timing, entry
  slippage, exit, costs, size. A page card and a `model_vs_real` tool. Trades may carry `entry_time` and `exit_time`.
- **Formula rules.** A threshold may test `formula = "gap_pct / rvol"`: arithmetic over measures through a strict
  whitelist, parsed by the workbench and never run as code. `what_if` and `propose` take a `new_rule`; an approved
  one joins the strategy marked `always`. Python and the page evaluate formulas identically, and the tests compare
  them.
- **Any strategy shape.** Signals may share a `position` (legs of a scaled entry, or a pair). An exit may trail
  (`model = "trailing"`), close after a hold (`hold_minutes`, `exit_grid.holds`), or use an exit model of your own
  (`model = "module:function"`). Clock times in a strategy follow `session_rollover`. The contract is in
  `docs/strategies.md`, and the sample has a third strategy, "Evening ladder", that uses all of it.
- **Trade replay.** Click a signal: its minute bars with the entry, every leg, the configured and what-if exits,
  stop, target and time-exit lines, and the real fills, inside the session replay card and moving with its slider.
  The page now carries minute bars for this (`[model] chart`, `chart_max_bars`), which makes it larger.
- **API-key mode (optional, off by default).** `signal-workbench ask` puts a question to a model with a key read
  from an environment variable only. The connected chat session remains the documented way and needs no key.
- Changed: on the page, "as logged" (the tile and the chart line) is now always the configured exit, as it already
  was in `what_if`. Selecting another exit moves the what-if side only.
- Changed: `whatif.evaluate` returns the exit of a hold strategy as `hold_minutes`; the page data gained fields
  (`xm`, `bars`, `gap`, `rt`, `pos`). Rebuild pages made with 0.6.
- Fixed: the HTTP agent server reads a refused request's body before answering, so a caller with a wrong key sees
  the refusal instead of a reset connection.
- The tests run the page's own script under Node.js when it is installed, and compare its numbers with Python's.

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
