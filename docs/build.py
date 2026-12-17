#!/usr/bin/env python3
"""Build the GitHub Pages site with python docs/build.py (needs markdown-it-py).

Edit docs/template.html for the overview and README.md for the reference.
Publish the docs directory together with its local assets.
"""

import html
import re
import sys
from pathlib import Path

try:
    from markdown_it import MarkdownIt
except ImportError:
    sys.exit("docs/build.py needs markdown-it-py:  pip install markdown-it-py")

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
OUT = ROOT / "docs" / "index.html"
REPO = "https://github.com/MuchDevSuchCode/NeuralDeck-Proxy"


def slug(text: str) -> str:
    """GitHub's heading anchors, so the README's own #links keep working."""
    s = re.sub(r"<[^>]+>", "", text)
    s = html.unescape(s).strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def split_readme(md: str):
    """Skip the overview and contents. The site supplies its own navigation."""
    body = md[md.index("\n## Quick start\n"):]
    return body.replace("\n---\n", "\n").strip()


def render(md: str) -> str:
    mdi = MarkdownIt("commonmark", {"html": True, "typographer": False}) \
        .enable("table").enable("strikethrough")
    out = mdi.render(md)

    # anchors on h2-h4, GitHub-style, de-duplicated like GitHub does
    seen = {}

    def anchor(m):
        level, inner = m.group(1), m.group(2)
        base = slug(inner)
        n = seen.get(base, 0)
        seen[base] = n + 1
        sid = base if n == 0 else f"{base}-{n}"
        return (f'<h{level} id="{sid}"><a class="hash" href="#{sid}" '
                f'aria-label="Link to this section">#</a>{inner}</h{level}>')
    out = re.sub(r"<h([234])>(.*?)</h\1>", anchor, out, flags=re.S)

    # wide tables scroll inside their own box, never the page; each cell also
    # carries its column name, so phones can show a row as a labeled card
    def label_cells(m):
        table = m.group(0)
        heads = [re.sub(r"<[^>]+>", "", h).strip()
                 for h in re.findall(r"<th\b[^>]*>(.*?)</th>", table, re.S)]

        def row(r):
            cells = iter(heads)
            # one wrapper per cell: a phone lays a cell out as a two-column
            # grid (label, value), and loose text nodes and <code> runs would
            # otherwise each become a grid item of their own
            return re.sub(r"<td([^>]*)>(.*?)</td>",
                          lambda c: f'<td{c.group(1)} data-label="'
                                    f'{html.escape(next(cells, ""), quote=True)}">'
                                    f'<span class="cell">{c.group(2)}</span></td>',
                          r.group(0), flags=re.S)
        table = re.sub(r"<tr>.*?</tr>", row, table, flags=re.S)
        return f'<div class="table-wrap">{table}</div>'
    out = re.sub(r"<table>.*?</table>", label_cells, out, flags=re.S)

    # relative links (LICENSE, files) point at the repository
    def fix_link(m):
        href = m.group(1)
        if href.startswith(("#", "http://", "https://", "mailto:")):
            return m.group(0)
        return f'href="{REPO}/blob/main/{href}"'
    out = re.sub(r'href="([^"]+)"', fix_link, out)
    return out


def nav(body_html: str) -> str:
    """Sidebar: every h2, with its h3s nested beneath it."""
    items, current = [], None
    for m in re.finditer(r'<h([23]) id="([^"]+)"><a[^>]*>#</a>(.*?)</h\1>',
                         body_html, re.S):
        level, sid, inner = m.group(1), m.group(2), m.group(3)
        label = re.sub(r"<[^>]+>", "", inner)
        if level == "2":
            current = {"id": sid, "label": label, "subs": []}
            items.append(current)
        elif current is not None:
            current["subs"].append({"id": sid, "label": label})
    parts = ['<ul class="toc">']
    for it in items:
        parts.append(f'<li><a href="#{it["id"]}">{it["label"]}</a>')
        if it["subs"]:
            parts.append('<ul>' + "".join(
                f'<li><a href="#{s["id"]}">{s["label"]}</a></li>'
                for s in it["subs"]) + '</ul>')
        parts.append("</li>")
    parts.append("</ul>")
    return "".join(parts)


def main():
    md = README.read_text(encoding="utf-8")
    body_html = render(split_readme(md))
    template = OUT.with_name("template.html").read_text(encoding="utf-8")
    page = (template
            .replace("__NAV__", nav(body_html))
            .replace("__REPO__", REPO)
            .replace("__BODY__", body_html))
    OUT.write_text(page, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(page) // 1024} KB)")


if __name__ == "__main__":
    main()
