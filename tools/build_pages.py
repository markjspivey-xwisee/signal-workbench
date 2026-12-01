"""Build everything the project publishes on GitHub Pages into one folder.

    python tools/build_pages.py OUT

    OUT/index.html                 the demo: the page built from the bundled synthetic sample
    OUT/.nojekyll                  so the files are served as they are
    OUT/ns/index.html              the vocabulary for people: every class and property, from the Turtle
    OUT/ns/signal-workbench.ttl    the vocabulary
    OUT/ns/context.jsonld          the JSON-LD context for strategy files
    OUT/images/                    the README's pictures, for where the README is shown away from the repository

https://w3id.org/signal-workbench/ns redirects to OUT/ns/, so those three paths must keep their names. To publish,
replace the contents of the gh-pages branch with OUT and push it. Run from the project folder; it needs nothing but
this package (src is put on the path here) and writes only inside OUT.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from signal_workbench import __version__, config, dataset, graph, sample  # noqa: E402

REPO = "https://github.com/markjspivey-xwisee/signal-workbench"
DEMO = "https://markjspivey-xwisee.github.io/signal-workbench/"
STRING = r'"((?:[^"\\]|\\.)*)"'
KINDS = (("Class", "Classes"), ("ObjectProperty", "Properties that point at another thing"), ("DatatypeProperty", "Properties that hold a value"))


def terms(turtle):
    """The vocabulary's terms, read from its own Turtle: [(local name, kind, label, comment, domain, range, parent)].
    The file keeps one term to a statement, which is all this reads; it is not a Turtle parser."""
    out = []
    for statement in re.split(r"\s\.\s*(?:\n|$)", turtle):
        head = re.search(r"(?m)^sw:(\w+) a owl:(Class|ObjectProperty|DatatypeProperty)\b", statement)
        if not head:
            continue
        text = lambda name: (lambda m: m and json.loads('"' + m.group(1) + '"'))(re.search(name + r"\s+" + STRING, statement))
        ref = lambda name: (lambda m: m and m.group(1))(re.search(name + r"\s+([\w-]+:\w+)", statement))
        out.append((head.group(1), head.group(2), text("rdfs:label") or head.group(1), text("rdfs:comment") or "", ref("rdfs:domain"), ref("rdfs:range"), ref("rdfs:subClassOf")))
    return out


def vocabulary_page(turtle):
    found = terms(turtle)
    esc = html.escape
    names = {t[0] for t in found}
    link = lambda ref: f'<a href="#{ref[3:]}">{esc(ref)}</a>' if ref and ref.startswith("sw:") and ref[3:] in names else esc(ref or "")
    parts = []
    for kind, title in KINDS:
        rows = []
        for name, _kind, label, comment, domain, range_, parent in (t for t in found if t[1] == kind):
            about = ([f"a kind of {link(parent)}"] if parent else []) + ([f"on {link(domain)}"] if domain else []) + ([f"value: {link(range_)}"] if range_ else [])
            rows.append(f'<tr id="{name}"><td><a class="term" href="#{name}">sw:{name}</a><br><span class="dim">{esc(label)}</span></td>'
                        f'<td>{esc(comment)}{"<br>" if comment and about else ""}<span class="dim">{"; ".join(about)}</span></td></tr>')
        parts.append(f"<h2>{esc(title)} ({len(rows)})</h2><table>{''.join(rows)}</table>")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Signal workbench vocabulary</title>
<style>
:root{{--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--grid:#e1e0d9;--accent:#256abf}}
@media (prefers-color-scheme:dark){{:root{{--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;--accent:#6da7ec}}}}
body{{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
main{{max-width:920px;margin:0 auto;padding:28px 16px 56px}}
h1{{font-size:24px;margin:0 0 6px}}h2{{font-size:16px;margin:30px 0 8px}}
a{{color:var(--accent)}}code,.term{{font-family:ui-monospace,Consolas,monospace;font-size:14px}}.term{{text-decoration:none;font-weight:600}}
.dim{{color:var(--ink2);font-size:13px}}
table{{border-collapse:collapse;width:100%;background:var(--surface);border:1px solid var(--grid);border-radius:8px}}
td{{padding:8px 12px;border-bottom:1px solid var(--grid);vertical-align:top}}td:first-child{{width:230px}}tr:last-child td{{border-bottom:0}}
tr:target td{{background:var(--grid)}}
</style></head><body><main>
<h1>Signal workbench vocabulary</h1>
<p>Signals a trading system produced, the rules that decide them, and what became of each. Version {esc(__version__)}.</p>
<p>Namespace: <code>{esc(graph.SW)}</code>, usual prefix <code>sw</code>.<br>
As data: <a href="signal-workbench.ttl">signal-workbench.ttl</a> (Turtle) and <a href="context.jsonld">context.jsonld</a> (the JSON-LD context for strategy files).<br>
The project: <a href="{REPO}">{REPO}</a>. A page built from made-up data: <a href="{DEMO}">the live demo</a>. Licence: MIT.</p>
{''.join(parts)}
</main></body></html>
"""


def build(out):
    out = Path(out)
    (out / "ns").mkdir(parents=True, exist_ok=True)
    ontology = ROOT / "src" / "signal_workbench" / "ontology"
    turtle = (ontology / "signal-workbench.ttl").read_text(encoding="utf-8")
    (out / "ns" / "signal-workbench.ttl").write_text(turtle, encoding="utf-8", newline="\n")
    shutil.copyfile(ontology / "context.jsonld", out / "ns" / "context.jsonld")
    (out / "ns" / "index.html").write_text(vocabulary_page(turtle), encoding="utf-8", newline="\n")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "images").mkdir(exist_ok=True)
    for picture in sorted((ROOT / "docs" / "images").iterdir()):
        if picture.suffix in (".png", ".gif"):
            shutil.copyfile(picture, out / "images" / picture.name)
    with tempfile.TemporaryDirectory() as tmp:
        folder = sample.write(Path(tmp) / "sample")
        dataset.build(config.load(folder / "workbench.toml"), out / "index.html")
    return sorted(str(p.relative_to(out)).replace("\\", "/") for p in out.rglob("*") if p.is_file() and ".git" not in p.parts)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for name in build(sys.argv[1]):
        print(name)
