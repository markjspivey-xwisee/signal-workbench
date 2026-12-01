# Strategies as data, and the workbench as a knowledge graph

Two things live here: a strategy can be a data file of its own, and a whole build can be written out as RDF.

## A strategy in its own file

Name the files in the configuration. Each pattern is looked up beside the configuration file:

```toml
[workbench]
strategies = ["strategies/*.toml", "strategies/*.jsonld"]
```

Strategies from files are added after any `[[strategy]]` tables in the configuration itself. Adding a strategy is
then dropping one file into the folder: no code changes and no edit to the configuration.

**TOML.** The file is one strategy: the same keys a `[[strategy]]` table takes, without the `strategy.` prefix.

```toml
name = "Gap fade"
side = "short"
[exit]
stop_pct = 20
time = "15:55"
[[rule]]
key = "spread"
column = "spread_pct"
op = "<="
value = 1.0
min = 0.1
max = 4
```

A file may instead hold several `[[strategy]]` tables.

**JSON-LD** (`.jsonld` or `.json`). The same strategy as a document that is plain JSON and RDF at once. Names are the
TOML names in camelCase (`stopPct`, `holdMinutes`, `exitGrid`, `defaultFeePct`). Keys that start with `@` are for RDF tools and are
ignored by the loader.

```json
{
  "@context": "context.jsonld",
  "@id": "urn:signal-workbench:strategy/Gap-fade",
  "@type": "Strategy",
  "name": "Gap fade",
  "side": "short",
  "exit": {"stopPct": 20, "time": "15:55"},
  "exitGrid": {"stops": [10, 20, 40]},
  "rule": [{"key": "spread", "column": "spread_pct", "op": "<=", "value": 1.0, "min": 0.1, "max": 4}]
}
```

`signal-workbench ontology DIR` writes `context.jsonld` (the context those files point at) and the vocabulary into a
folder. A file may also be a list of strategies, or an `@graph` whose members of type `Strategy` are read. A document
holding nothing but `@` keys, such as the context itself, declares no strategy and is skipped.

The loader reads this fixed shape. It is not a general JSON-LD processor: a document that says the same thing with
other term names, or with a different nesting, is not understood.

## The graph

```
signal-workbench graph workbench.toml -o workbench.ttl        # Turtle
signal-workbench graph workbench.toml -o workbench.jsonld     # JSON-LD
```

Any RDF tool can load the result. It holds:

- the workbench, each strategy, its exit, its rules in order, and each rule's conditions with their thresholds;
- each session;
- each signal: strategy, session, symbol, time, side, price, every measure, the outcome as logged, the modelled
  return under the configured exit, and the real result where there is one.

A signal's `sw:outcome` points at a node. When a rule stopped the signal, that node **is the rule**, so the path from
a signal to the threshold that stopped it is two steps:

```sparql
PREFIX sw: <https://w3id.org/signal-workbench/ns#>
SELECT ?symbol ?column ?op ?limit ?had WHERE {
  ?signal sw:symbol ?symbol ; sw:outcome ?rule ; sw:measure [ sw:column ?column ; sw:value ?had ] .
  ?rule sw:condition [ sw:column ?column ; sw:op ?op ; sw:value ?limit ] .
}
```

The vocabulary is `ontology/signal-workbench.ttl` in the package: classes `Workbench`, `Strategy`, `Exit`, `Rule`,
`Condition`, `Outcome`, `Session`, `Signal`, `Measure`, and their properties, each with a definition.

### Names

- **Your data.** Every IRI minted for your data starts with `--base` (default `urn:signal-workbench:`). Give it a
  namespace you control if the graph will be joined with others.
- **The vocabulary.** Its namespace is `https://w3id.org/signal-workbench/ns#`, usual prefix `sw`.

### Where the vocabulary lives

The vocabulary is published in three places. **The w3id.org namespace is the one to use**; the other two are where
its files can be fetched.

1. **The permanent address**, `https://w3id.org/signal-workbench/ns`. [w3id.org](https://w3id.org) keeps it and
   redirects it to the files on GitHub Pages, so the address can stay the same if the files ever move.
2. **GitHub Pages**, the home of the files behind that address:

| | Served directly at |
|---|---|
| a page for people: every class and property with its definition | `https://markjspivey-xwisee.github.io/signal-workbench/ns/` |
| the vocabulary, Turtle | `https://markjspivey-xwisee.github.io/signal-workbench/ns/signal-workbench.ttl` |
| the JSON-LD context for strategy files | `https://markjspivey-xwisee.github.io/signal-workbench/ns/context.jsonld` |

3. **A mirror on interego**, as a public graph that resolves as Turtle:
   `https://relay.interego.xwisee.com/ns/u-pk-33d42e6b33dc/signal-workbench`. It is a copy kept by the maintainers.
   Its terms use the w3id.org namespace above, it is a snapshot that does not update by itself, and it may lag a
   release. When it and the files on GitHub Pages differ, GitHub Pages is right.

The redirect was requested on 2026-11-30 ([perma-id/w3id.org#7354](https://github.com/perma-id/w3id.org/pull/7354))
and goes live when that request is merged. Until it does, the w3id.org address does not resolve and the files are at
the GitHub Pages addresses above. Nothing in the workbench fetches either: the namespace is
a name, and the vocabulary ships with the package (`signal-workbench ontology DIR` copies it out).

Up to version 0.7 the namespace was a placeholder, `https://signal-workbench.invalid/ns#`. A graph written by an
earlier version uses that name; write it again with this version, or replace the prefix in the file.

The published files are built by `python tools/build_pages.py OUT`, which writes the demo page and the `ns/` folder
together; the `gh-pages` branch holds exactly that folder. Every step of a release, the mirror included, is in
[releasing.md](releasing.md). The package itself has no part in any of this: it neither fetches the vocabulary nor
talks to any of these services.

### What the graph is not

It is a snapshot of one build, read-only like the page. It does not hold the what-if results (those depend on where
you put the sliders), the exit grid's other results, or the replay path. The Turtle writer has no RDF library behind
it; if a tool rejects a file, that is a bug here, please report it.
