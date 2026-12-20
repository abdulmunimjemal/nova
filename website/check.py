"""Checks the finished website: every link, picture and file it names is there, and nothing comes from another host.

    python3 website/check.py SITE_FOLDER

mkdocs --strict looks at the links in the Markdown only. This also reads the home page, the styles, the social card and the
structured data. Exit code 1 with one line for each problem."""
from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urldefrag, urljoin, urlparse

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://abdulmunimjemal.github.io/nova/"
SOURCE = "https://github.com/abdulmunimjemal/nova/"
LOADS = {"img", "script", "source", "track", "video", "iframe", "link"}      # tags that make a browser fetch something


class Page(HTMLParser):
    def __init__(self, text: str):
        super().__init__()
        self.links, self.loads, self.ids, self.problems = [], [], set(), []
        self.title, self.about, self._in, self.data = "", "", "", []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.ids |= {a[k] for k in ("id", "name") if a.get(k)}
        fetched = tag in LOADS and not (tag == "link" and a.get("rel") in ("canonical", "prev", "next", "alternate"))
        for key in ("href", "src", "poster"):
            if a.get(key):
                (self.loads if fetched else self.links).append(a[key])
        self.loads += [part.split()[0] for part in (a.get("srcset") or "").split(",") if part.strip()]
        if tag == "meta" and a.get("name") == "description":
            self.about = a.get("content") or ""
        if tag == "meta" and a.get("property") in ("og:image", "og:url"):
            if a.get("content"):
                self.links.append(a["content"])
            else:
                self.problems.append(f"{a['property']} is empty")
        if tag == "img" and "alt" not in a:
            self.problems.append(f"a picture without alt: {a.get('src')}")
        self._in = "title" if tag == "title" else "data" if a.get("type") == "application/ld+json" else ""
        if self._in == "data":
            self.data.append("")

    def handle_data(self, text):
        if self._in == "title" and not self.title:
            self.title = text.strip()
        elif self._in == "data":
            self.data[-1] += text

    def handle_endtag(self, tag):
        self._in = ""


def file_of(site: Path, url: str) -> Path:
    url = url.split("?", 1)[0]
    path = site / unquote(url[len(BASE):])
    return path / "index.html" if url.endswith("/") or path.is_dir() else path


def check(site: Path) -> list[str]:
    pages = {p: Page(p.read_text(encoding="utf-8")) for p in sorted(site.rglob("*.html"))}
    found, titles = [], {}
    for path, page in pages.items():
        rel = path.relative_to(site).as_posix()
        here = BASE + rel.removesuffix("index.html")
        found += [f"{rel}: {p}" for p in page.problems]
        for what, text in (("title", page.title), ("description", page.about)):
            if not text:
                found.append(f"{rel}: no {what}")
            elif rel != "404.html" and titles.setdefault((what, text), rel) != rel:
                found.append(f"{rel}: the same {what} as {titles[(what, text)]}")
        for block in page.data:
            try:
                json.loads(block)
            except ValueError as e:
                found.append(f"{rel}: the structured data is not JSON: {e}")
        for url in page.loads + page.links:
            full, anchor = urldefrag(urljoin(here, url))
            if full.startswith(BASE):
                target = file_of(site, full)
                if not target.is_file():
                    found.append(f"{rel}: leads nowhere: {url}")
                elif anchor and target in pages and unquote(anchor) not in pages[target].ids:
                    found.append(f"{rel}: no such part: {url}")
            elif url in page.loads and urlparse(full).scheme != "data":
                found.append(f"{rel}: loaded from another host: {url}")
            elif full.startswith(SOURCE + "blob/main/") or full.startswith(SOURCE + "edit/main/"):
                if not (ROOT / full.split("/main/", 1)[1]).is_file():
                    found.append(f"{rel}: not in the repository: {url}")
        if "\N{EM DASH}" in path.read_text(encoding="utf-8"):
            found.append(f"{rel}: an em dash")
    for css in [*(site / "stylesheets").glob("*.css"), *(site / "home").glob("*.css")]:
        for url in re.findall(r"url\(\s*[\"']?([^\"')]+)", css.read_text(encoding="utf-8")):
            scheme, path = urlparse(url).scheme, unquote(re.split(r"[?#]", url)[0])
            if scheme not in ("", "data") or (not scheme and path and not (css.parent / path).is_file()):
                found.append(f"{css.name}: leads nowhere or to another host: {url}")
    return found


if __name__ == "__main__":
    problems = check(Path(sys.argv[1]).resolve())
    print("\n".join(problems) or "Every link and file is there.")
    sys.exit(bool(problems))
