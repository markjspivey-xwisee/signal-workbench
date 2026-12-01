"""Write README.pypi.md: the README as the package index shows it.

    python tools/pypi_readme.py

On GitHub the README's pictures and links are relative paths into the repository, and its pictures come in a light
and a dark form. A package index shows the same text away from the repository, where relative paths lead nowhere
and the light/dark switch is not understood. So the copy made here points every picture at the published pages,
every document at the repository, and keeps the light picture of each pair. `pyproject.toml` names this file as the
package's description; a test fails when it is out of date, so run this after changing README.md.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = "https://markjspivey-xwisee.github.io/signal-workbench/"
REPO = "https://github.com/markjspivey-xwisee/signal-workbench/blob/main/"


def absolute(path):
    """A path of the repository as an address that works from anywhere."""
    if re.match(r"[a-z]+:|#", path):
        return path
    if path.startswith("docs/images/"):
        return PAGES + "images/" + path[len("docs/images/"):]
    return REPO + path


def convert(text):
    text = re.sub(r"[ \t]*<source [^>]*>\n", "", text)                         # the dark picture of a pair
    text = re.sub(r"[ \t]*</?picture>\n", "", text)
    text = re.sub(r'\b(src|href)="([^"]+)"', lambda m: f'{m.group(1)}="{absolute(m.group(2))}"', text)
    text = re.sub(r"\]\(([^)\s]+)\)", lambda m: f"]({absolute(m.group(1))})", text)
    return text


def main():
    out = convert((ROOT / "README.md").read_text(encoding="utf-8"))
    (ROOT / "README.pypi.md").write_text(out, encoding="utf-8", newline="\n")
    return out


if __name__ == "__main__":
    main()
    print(ROOT / "README.pypi.md")
