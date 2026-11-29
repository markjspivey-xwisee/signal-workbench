# Connecting an AI chat session

A person can connect their own Claude or ChatGPT session to the workbench and ask it to analyse the signals, try
changes, and propose the ones worth making. The model runs on that person's subscription. The workbench holds no API
key and never calls a model itself: it only answers the questions a connected session asks.

The connection is a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server.

## What a connected session can and cannot do

| It can | With |
|---|---|
| read the strategies, rules, thresholds, exits and totals | `summary` |
| look at signals, filtered by strategy, session, outcome or symbol | `signals` |
| score a change of thresholds or exit against the log, saving nothing | `what_if` |
| record a proposal, with a reason | `propose` |
| see earlier proposals and how each was decided | `proposals` |
| read the whole build as RDF | the `workbench://graph.ttl` resource |

It **cannot** approve a proposal, edit the configuration or a strategy file, or reach a broker or a running trading
system. There is no tool for any of those, so no instruction given to the model can make it happen. The workbench
models past signals; nothing in it places an order.

## Proposals

A proposal is one JSON file in the `proposals` folder beside the configuration: the strategy, the thresholds to
change, optionally another exit from the strategy's exit grid, who proposed it, and why. The evidence stored with it
(totals as logged and as proposed, signals that change, the result session by session) is computed by the workbench
over all sessions. The proposer does not supply it and cannot alter it.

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

## Connecting

### A desktop app that starts the server itself

Claude Desktop, Claude Code and similar apps start a local MCP server and talk to it over stdin and stdout. Give
them this command:

```
signal-workbench serve /full/path/to/workbench.toml
```

For Claude Code: `claude mcp add signal-workbench -- signal-workbench serve /full/path/to/workbench.toml`. A session
connected this way may subscribe to a resource and is told when the data behind it changes.

### A client that connects to an address

```
signal-workbench serve workbench.toml --http 8765
```

prints an address of the form `http://127.0.0.1:8765/mcp/<key>`. The key is a long random string kept in
`.workbench-agent-token` beside the configuration, so the address is the same on every run. Anyone who has the
address can read the workbench and write proposals; treat it like a password, and delete the file to change it.
A client may instead send the key as `Authorization: Bearer <key>` to `/mcp`.

Over HTTP every request gets one answer. There is no stream from server to client, so no change notifications.

### Claude and ChatGPT in the browser or on a phone

Those connect from the vendor's servers, not from your computer, so they need a public `https://` address. This
server listens on your own computer over plain HTTP. To use it from there you would put an HTTPS tunnel or reverse
proxy in front of it and give the chat product the resulting address with `/mcp/<key>` on the end.

Think before doing that: it publishes your signals to anyone holding the address, and the key travels in the URL.
The server has no accounts and no sign-in screen of its own. It also has not been tested against either product's
connector yet; only against a scripted client that speaks the protocol. Expect to adjust.

### What to expect

The server answers a client's first message at once and reads the data in the background. With a lot of history
the first question that needs data can take a while (about 45 seconds for 2,700 signals over 41 sessions of
whole-market minute files); after that answers are immediate until a source file changes. The graph resource is
large (megabytes for a few thousand signals): fine for a tool to load, too big for a model to read whole.

## Status

Tested with a scripted client over both transports. Protocol versions answered: 2025-06-18, 2025-03-26, 2024-11-05.
Not yet built: sign-in (OAuth) for a shared or public deployment, change notifications over HTTP, and proposals for
whole new strategies (today a proposal changes thresholds and the exit of a strategy that exists).
