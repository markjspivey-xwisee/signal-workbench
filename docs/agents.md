# Connecting an AI chat session

A person can connect their own Claude or ChatGPT session to the workbench and ask it to analyse the signals, try
changes, and propose the ones worth making. The model runs on that person's subscription. The workbench holds no API
key and never calls a model itself: it only answers the questions a connected session asks.

That is the default and everything on this page but the last section is about it. Someone with an API key of their
own and no chat session to connect can switch on a second way, described at the end: "An API key of your own".

The connection is a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server.

## What a connected session can and cannot do

| It can | With |
|---|---|
| read the strategies, rules, thresholds, exits and totals | `summary` |
| look at signals, filtered by strategy, session, outcome or symbol | `signals` |
| score a change of thresholds or exit against the log, saving nothing | `what_if` |
| see which setting moves the after-tax total most, and whether its best value is real or noise | `sensitivity` |
| see why the real result differs from the modelled one: not filled, entry timing, slippage, exit, costs, size | `model_vs_real` |
| score one more rule on the strategy, on a measure or a formula over measures, saving nothing | `what_if` with `new_rule` |
| record a proposal, with a reason | `propose` |
| see earlier proposals and how each was decided | `proposals` |
| see how approved changes did on sessions nobody had looked at | `forward` |
| read the whole build as RDF | the `workbench://graph.ttl` resource |

It **cannot** approve a proposal, edit the configuration or a strategy file, or reach a broker or a running trading
system. There is no tool for any of those, so no instruction given to the model can make it happen. The workbench
models past signals; nothing in it places an order.

## Proposals

A proposal is one JSON file in the `proposals` folder beside the configuration: the strategy, the thresholds to
change, optionally another exit from the strategy's exit grid, who proposed it, and why. The evidence stored with it
(totals as logged and as proposed, signals that change, the result session by session) is computed by the workbench
over all sessions. The proposer does not supply it and cannot alter it.

A proposal may also add **one new rule** to the strategy: a threshold on a column the signals already carry, or on
a formula over such columns (`"gap_pct / rvol" <= 12`). A formula is arithmetic only (numbers, measure names,
`+ - * /`, `min`, `max`, `abs`) and is never run as code: see "A rule on a formula" in
[data-contract.md](data-contract.md). `what_if` scores a `new_rule` without saving it; `propose` records it. Once
approved, the rule joins the strategy from the next build, marked `always`: tested on every signal, since no log
ever applied it. It cannot read anything the signals do not already carry, and it cannot change what your trading
system does.

A person decides, at the command line:

```
signal-workbench proposals workbench.toml                    # list
signal-workbench proposals workbench.toml show p-20300107-1a2b3c4d
signal-workbench proposals workbench.toml approve p-20300107-1a2b3c4d --note "try for two weeks"
signal-workbench proposals workbench.toml reject  p-20300107-1a2b3c4d --note "three sessions is too few"
```

Approval adds the change to `proposals/approved.json`. From the next build, the workbench reads that strategy's
thresholds and exit from there, and says so in the build log. The file is a dated record of every change approved.
To build from the configuration alone, set:

```toml
[agents]
apply_approved = false
# proposals = "proposals"      # the folder, if you want it elsewhere
```

Approving a proposal changes what the **workbench** models. It does not change your trading system. Carrying an
approved value into live trading stays a separate, deliberate step of your own.

Read the evidence the way you would read a salesman's chart: the change was chosen by looking at the same sessions
it is scored on. Every answer the server gives says so.

Every `what_if` answer, and the evidence of every proposal, carries `real_or_noise`: a verdict (`better`, `worse`,
`noise`, `insufficient_data` or `no_change`), a 95% interval for the after-tax difference from resampling the
sessions, and how many sessions the result rests on. `proposals list` prints it under each proposal. See "Real or
noise" in [data-contract.md](data-contract.md).

With `[model] hold_back = N` the last N sessions are closed to every tool: `what_if` leaves them out, and a signal
not taken there has no modelled result to read. A proposal is scored on them once. The score is kept in the proposal
file and printed by `proposals list` and `proposals show`; the `propose` and `proposals` tools say only that it was
scored. See "Sessions held back" in [data-contract.md](data-contract.md).

A `what_if` answer, and the evidence of a proposal, carries a `warnings` list when the total hides something: signals
left out because the chosen exit closes before they came, or newly taken signals with no spread or fee figure, charged
the default. A result with warnings is not yet a finding. `proposals list` prints them under the proposal.

### How many settings were tried

Try enough settings and one of them looks good by luck. The server counts the distinct settings it has scored for
each strategy: every `what_if`, and every value a `sensitivity` sweep tried. The configured setting is not counted,
and a setting scored twice counts once. The count is kept in `proposals/trials.json`; a `--read-only` server writes
nothing and counts only while it runs.

Every `what_if` answer and every proposal carries a `trials` block:

- `tried`: the count for that strategy;
- `luck_allowance`: what the best of that many settings would show, on average, if none of them did anything. It is
  the expected largest of `tried` standard normal draws, times the standard error of the difference (from the same
  resampling as the verdict);
- `deflated_difference`: the after-tax difference less that allowance.

`proposals list` prints it. It is **information, never a gate**: nothing is refused, delayed or ranked by it. It
overstates the allowance, because settings tried one after another are related rather than independent, and it
undercounts the trials, because what-ifs made on the page or in a script are not counted. The page keeps its own
count of the settings looked at since it was opened and shows the same allowance in the "Real or noise?" box.
Delete `trials.json` to start the count again.

### The forward ledger

The only fair test of a change is the sessions that came after it was chosen:

```
signal-workbench proposals workbench.toml forward
```

For every approved change this prints two lines: the sessions it was chosen from, and the sessions since. Each gives
the after-tax difference the change makes against the log, in total and per session, and how many sessions were
better and worse. A change that helped before and does not help since was fitted to the past. With few sessions since,
it says little either way.

Both lines compare the log with what the change would have done. Once you carry the change into your own trading
system, the log already shows it and the difference falls to zero: read the ledger for the period in between.

## Two ways to run it

| | Local, for yourself | Reachable from outside |
|---|---|---|
| Who connects | a desktop app on your own computer | a chat product's servers, or other people |
| Command | `signal-workbench serve workbench.toml` | `signal-workbench serve workbench.toml --http 8765 --read-only` |
| What the session can do | read, what-if, propose | read and what-if only |
| What protects it | nothing leaves the computer | the key in the address, the request limit, the log |

Proposing is for the person who owns the workbench. Anything reachable from outside should be `--read-only`: it
removes the `propose` tool altogether, so a session can only look.

## Connecting

### A desktop app that starts the server itself

This is the simple case and the private one. Nothing listens on the network.

```
signal-workbench connect workbench.toml
```

prints exactly what to paste into Claude Desktop's configuration and the one-line command for Claude Code, with the
full paths filled in. Add `--read-only` there too if you want a session that cannot propose. A session connected this
way may subscribe to a resource and is told when the data behind it changes.

### A client that connects to an address

```
signal-workbench serve workbench.toml --http 8765
```

prints an address of the form `http://127.0.0.1:8765/mcp/<key>`. The key is a long random string kept in
`.workbench-agent-token` beside the configuration, so the address is the same on every run. Anyone who has the
address can use the server; treat it like a password. A client may instead send the key as
`Authorization: Bearer <key>` to `/mcp`.

| Option | What it does |
|---|---|
| `--read-only` | no `propose` tool |
| `--new-key` | throws the key away and makes a new one; every address handed out before stops working |
| `--per-minute N` | refuses more than N requests in any minute, wrong keys included (default 240; 0 = no limit) |
| `--log FILE` | appends one line per request: time, caller's address, what was asked, the status. Never the key |
| `--host ADDRESS` | listen somewhere other than this computer only. Plain HTTP is not encrypted: put HTTPS in front |

Over HTTP every request gets one answer. There is no stream from server to client, so no change notifications.

### Claude and ChatGPT in the browser or on a phone

Those connect from the vendor's servers, not from your computer, so they need a public `https://` address that
reaches your machine. The project does not run one for you, and should not: your signals stay on your computer.
You open your own tunnel:

1. Start the server for outside use: `signal-workbench serve workbench.toml --http 8765 --read-only --log access.log`.
2. Start a tunnel that gives a public `https://` address and forwards it to `http://127.0.0.1:8765`. Any tunnel or
   reverse proxy that does HTTPS will do. Keep `--host` at its default, so only the tunnel can reach the server.
3. In the chat product, add a custom connector with the tunnel's address followed by `/mcp/<key>`.
4. When you are done, stop the tunnel. If the address may have leaked, restart with `--new-key`.

Know what this does: while the tunnel is up, anyone holding the address can read your signals, and the key travels
inside the URL, where a chat product or a proxy may log it. There are no accounts and no sign-in screen. That is a
reasonable trade for one person looking at their own data for an afternoon; it is not a way to give access to
others. This path has been tested with a scripted client only, not yet with either product's connector, and what
each product demands of a connector changes: expect to adjust.
### What to expect

The server answers a client's first message at once and reads the data in the background. Minute bars already read
are kept in `.workbench-cache`, so only the first start after new data is slow: about 50 seconds cold and 4 warm for
2,700 signals over 41 sessions of whole-market minute files. After that answers are immediate until a source file
changes. The graph resource is
large (megabytes for a few thousand signals): fine for a tool to load, too big for a model to read whole.

## An API key of your own (optional, off by default)

`signal-workbench ask` puts one question to a model directly and prints the answer. It exists for a person who has a
model API key and would rather not connect a chat app. Nothing above needs it, and it does nothing until you switch
it on:

```toml
[agents.api]
enabled = true
key_env = "ANTHROPIC_API_KEY"   # the NAME of an environment variable, never the key
# model = "claude-opus-5-5"     # the default
# effort = "high"               # low, medium, high, xhigh or max: how hard the model works, and what it costs
# max_turns = 16                # how many rounds of tool calls before it gives up
# base_url = "https://api.anthropic.com"
```

```
signal-workbench ask workbench.toml "Which rule costs the most, and is that real or noise?"
signal-workbench ask workbench.toml "Try a wider spread limit and propose it if it holds up." --propose
```

**The key.** It is read from the environment variable when the command runs, sent as a request header, and that is
all. It is never read from the configuration, never written to a file, never printed, and never put in an error
message. A configuration that holds anything named like a key (`key`, `api_key`, `token`) is refused with a note to
replace that key. Set the variable in the shell that runs the command:

```
$env:ANTHROPIC_API_KEY = "..."        # PowerShell
export ANTHROPIC_API_KEY=...          # sh
```

**What the model can do.** Exactly what a connected session can: the same tools, run in the same process. By default
it can only look. With `--propose` it can also record proposals, which still wait for a person's
`proposals approve`. It has no tool to approve, to change the configuration, or to reach a trading system.

**What leaves your computer.** Your question, and whatever the model reads through the tools to answer it: signals,
measures, totals. They go to the address in `base_url` over HTTPS (plain HTTP is accepted only for a server on this
computer). The command says so each time it runs, and lists each tool call as it happens. A connected chat session
sends the same kind of data to the same kind of place; here it is your key that pays for it.

**How it is built.** The request is the Messages API over HTTPS with the Python standard library, because this
project brings no libraries of its own; there is no SDK to install. Only the Anthropic API is built in. Should the model decline
a request on safety grounds, the API is asked to try its default fallback model itself (`fallbacks = false` switches
that off). This mode has been tested against a scripted stand-in for the API, not yet against the real one.

## Status

Tested over stdin/stdout with Claude as the client, and over both transports with a scripted client. Protocol versions
answered: 2025-06-18, 2025-03-26, 2024-11-05. Not built, on purpose: accounts and sign-in. This is software a trader
runs for themselves. Not built yet: change notifications over HTTP, and proposals for whole new strategies (today a
proposal changes thresholds and the exit of a strategy that exists, or adds one rule to it).
