# Releasing: the maintainers' checklist

Every step, in order. Run the commands from the project folder.

## 1. Tests

```
PYTHONPATH=src python -m unittest discover -s tests
```

All must pass. With Node.js installed (`node` on the path, or its location in `SIGNAL_WORKBENCH_NODE`) the tests also
run the page's own script and compare its numbers with Python's. Without it those tests are skipped, so do not
release from a machine that skips them.

## 2. Version and CHANGELOG

- The version is written in three places: `pyproject.toml`, `src/signal_workbench/__init__.py`, and the README
  (the version badge and the "Status" line). The badge is plain text and does not update itself.
- When the vocabulary changed, also `owl:versionInfo` in `src/signal_workbench/ontology/signal-workbench.ttl`.
  A test fails if it differs from the package version.
- Add the release to `CHANGELOG.md`. Say plainly when a change breaks stored data or page links.

## 3. Push main

Commit, and push to `origin main`.

## 4. Rebuild what is published on GitHub Pages

The `gh-pages` branch holds the demo page and the vocabulary files, and nothing else. One command builds all of it:

```
python tools/build_pages.py OUT
```

`OUT` then holds `index.html` (the demo, from the bundled synthetic sample), `.nojekyll`, and `ns/index.html`,
`ns/signal-workbench.ttl`, `ns/context.jsonld`. Replace the whole content of the `gh-pages` branch with `OUT`,
commit, and push. Do it in a separate clone, not in the working tree of `main`.

Before pushing, look over the built files once: the demo must hold no address, local path or name of yours, and the
`ns/` files only the public addresses they are meant to hold. The `ns/` paths must keep their names: the permanent
w3id.org address redirects to them.

## 5. Check the published pages

After a minute or two, each of these must load:

- `https://markjspivey-xwisee.github.io/signal-workbench/`: the demo. Its version is `M.version` in the browser
  console;
- `https://markjspivey-xwisee.github.io/signal-workbench/ns/`: the vocabulary page, which states the version;
- `https://markjspivey-xwisee.github.io/signal-workbench/ns/signal-workbench.ttl`
- `https://markjspivey-xwisee.github.io/signal-workbench/ns/context.jsonld`

and, once the redirect is live, `https://w3id.org/signal-workbench/ns`.

## 6. Only when the ontology file changed: the interego mirror

A copy of the vocabulary is kept as a public graph at

```
https://relay.interego.xwisee.com/ns/u-pk-33d42e6b33dc/signal-workbench
```

It is a snapshot and does not update by itself. When `signal-workbench.ttl` changed in this release, publish the new
Turtle to **that same graph address**, as a public publish through the maintainer's own interego connection. The new
version supersedes the one there; interego has no unpublish, so publish only what step 4 already made public. Then
open the address and check it returns the new `owl:versionInfo`.

This step needs the maintainer's interego access. Anyone else skips it: the mirror then lags a release, which the
docs say it may. Nothing in the package depends on the mirror, and nothing in the package talks to interego.

## What a release does not do

It does not change the repository's visibility or settings, and it does not publish the package to an index. Those
are separate decisions.
