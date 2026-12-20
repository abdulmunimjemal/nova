"""What MkDocs does besides turning Markdown into pages (mkdocs.yml, hooks)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from website.home import build as home  # noqa: E402

PLAIN = re.compile(r"<[^>]+>")
MOVED = {"overview": "getting-started"}          # old address: where its readers are sent


def on_page_content(html, page, config, files):
    """Give every table cell the name of its column, so that a phone can show a row as a small list (nova.css)."""
    def table(found):
        names = [PLAIN.sub("", n).strip() for n in re.findall(r"<th[^>]*>(.*?)</th>", found[0], re.S)]
        if not any(names):
            return found[0]

        def row(r):
            column = iter(names)

            def cell(c):
                name = next(column, "")
                says_it = re.match(re.escape(name) + r"(?!\w)", PLAIN.sub("", c[2]).strip(), re.I)      # "When: when you ask" reads badly
                return f'<td data-name="{"" if says_it else name.replace(chr(34), "&quot;")}"{c[1]}>{c[2]}</td>'
            return re.sub(r"<td([^>]*)>(.*?)</td>", cell, r[0], flags=re.S)
        return re.sub(r"<tr>.*?</tr>", row, found[0], flags=re.S)
    return re.sub(r"<table>.*?</table>", table, html, flags=re.S)


def on_post_page(output, page, config):
    """The theme gives its search window no name, and a screen reader then says only "dialog"."""
    return output.replace('data-md-component="search" role="dialog"', 'data-md-component="search" role="dialog" aria-label="Search"')


def on_post_template(output_content, template_name, config):
    return on_post_page(output_content, None, config)          # 404.html


def on_post_build(config):
    """The home page, old addresses that lead on, and llms.txt: the pages with what each is about, for programs that read documentation."""
    out, pages = Path(config.site_dir), []
    home.build(out)
    for old, new in MOVED.items():
        (out / old).mkdir(exist_ok=True)
        (out / old / "index.html").write_text(
            f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Nova: this page has moved</title>'
            f'<meta name="description" content="This page is now {new}."><meta name="robots" content="noindex">'
            f'<link rel="canonical" href="{config.site_url or '../'}{new}/"><meta http-equiv="refresh" content="0; url=../{new}/">'
            f'<p><a href="../{new}/">This page has moved.</a></p></html>\n', encoding="utf-8")
    for md in sorted(Path(config.docs_dir).glob("*.md")):
        head = re.match(r"---\n(.*?)\n---\n", md.read_text(encoding="utf-8"), re.S)
        meta = dict(re.findall(r"^(title|description): (.+)$", head[1], re.M)) if head else {}
        if md.stem != "index" and len(meta) == 2:
            pages.append(f"- [{meta['title']}]({config.site_url}{md.stem}/): {meta['description']}")
    (out / "llms.txt").write_text(f"# Nova\n\n> {config.site_description}\n\n## Documentation\n\n" + "\n".join(pages) + "\n",
                                  encoding="utf-8")
