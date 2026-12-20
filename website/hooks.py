"""What MkDocs does besides turning Markdown into pages (mkdocs.yml, hooks)."""
import re
from pathlib import Path

PLAIN = re.compile(r"<[^>]+>")


def on_config(config):
    """The film of Nova at work has a place on the home page once docs/media/demo.mp4 is there."""
    config.extra["demo"] = (Path(config.docs_dir) / "media" / "demo.mp4").is_file()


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
                says_it = PLAIN.sub("", c[2]).strip().lower().startswith(name.lower())      # "When: when you ask" reads badly
                return f'<td data-name="{"" if says_it else name}"{c[1]}>{c[2]}</td>'
            return re.sub(r"<td([^>]*)>(.*?)</td>", cell, r[0], flags=re.S)
        return re.sub(r"<tr>.*?</tr>", row, found[0], flags=re.S)
    return re.sub(r"<table>.*?</table>", table, html, flags=re.S)


def on_post_page(output, page, config):
    """The theme gives its search window no name, and a screen reader then says only "dialog"."""
    return output.replace('data-md-component="search" role="dialog"', 'data-md-component="search" role="dialog" aria-label="Search"')


def on_post_template(output_content, template_name, config):
    return on_post_page(output_content, None, config)          # 404.html


def on_post_build(config):
    """llms.txt: the pages with what each is about, for programs that read documentation."""
    out, pages = Path(config.site_dir), []
    for md in sorted(Path(config.docs_dir).glob("*.md")):
        head = re.match(r"---\n(.*?)\n---\n", md.read_text(encoding="utf-8"), re.S)
        meta = dict(re.findall(r"^(title|description): (.+)$", head[1], re.M)) if head else {}
        if md.stem != "index" and len(meta) == 2:
            pages.append(f"- [{meta['title']}]({config.site_url}{md.stem}/): {meta['description']}")
    (out / "llms.txt").write_text(f"# Nova\n\n> {config.site_description}\n\n## Documentation\n\n" + "\n".join(pages) + "\n",
                                  encoding="utf-8")
