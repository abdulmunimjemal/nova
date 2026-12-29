"""The settings table of docs/configuration.md, written from the declarations (novakit/settings/schema.py), never by
hand: `python -m novakit.settings.catalog` rewrites the block between the two markers, and a test fails when the
file and the declarations differ."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from novakit import settings

DOC = Path(__file__).resolve().parents[2] / "docs" / "configuration.md"
START, END = "<!-- settings:start -->", "<!-- settings:end -->"
_LONG = 36


def shown(value: Any) -> str:
    """A default as the table says it: on, off, empty, a list, or the text itself (cut when long)."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None or value == "" or value == []:
        return "empty"
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return f"`{text if len(text) <= _LONG else text[:_LONG - 3].rstrip() + '...'}`"


def render() -> str:
    """One collapsible table per section, rows in the order of settings.json."""
    sections: dict[str, list[settings.schema.Setting]] = {}
    for s in settings.SETTINGS:
        sections.setdefault(s.section, []).append(s)
    out = []
    for title, rows in sections.items():
        out += [f'??? note "{title}"', "    | Key | Default | What it does |", "    |---|---|---|"]
        out += [f"    | `{r.key}` | {shown(r.default)} | {r.doc.replace('|', '/')} |" for r in rows]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def merged(text: str) -> str:
    """The doc text with the block between the markers replaced by the table."""
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    return f"{head}{START}\n\n{render()}\n{END}{tail}"


def main() -> None:
    DOC.write_text(merged(DOC.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
