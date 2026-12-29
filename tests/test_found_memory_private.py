"""Found by a break-it pass: what was told in confidence must stay in confidence after the daily memory pass."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.brain.memory import consolidate  # noqa: E402
from novakit.brain.memory.memory import Memory  # noqa: E402
from novakit.core.store import Store  # noqa: E402

MAYA = [{"name": "Maya", "type": "person", "relation": "sister"}]


def _close_people(block: str) -> str:
    """The "Close people and places" part of the active block: shown with nobody's confidence in mind."""
    part = block.split("Close people and places", 1)
    return part[1].split("\n\n")[0] if len(part) > 1 else ""


@pytest.fixture
def maya(tmp_path):
    st = Store(tmp_path / "nova.db")
    mem = Memory(tmp_path / "memory", store=st)
    mem.remember("Maya is Sam's younger sister.", about=MAYA, importance=3)
    a = mem.remember("Maya is seeing a therapist for anxiety.", about=MAYA, importance=3, private=True)
    b = mem.remember("Maya started anxiety medication in November.", about=MAYA, importance=3, private=True)
    eid = next(e["id"] for e in mem.entities() if e["name"] == "Maya")
    return mem, eid, a, b


def test_a_gist_of_private_items_stays_private(maya):
    mem, eid, a, b = maya
    assert "anxiety" not in _close_people(mem.active_block())          # before the pass: kept apart
    groups = [(eid, "Maya (sister)", mem.entity_items(eid))]
    data = {"gists": [{"covers": [a, b], "text": "Maya is being treated for anxiety (therapist, medication).",
                       "kind": "fact", "about": MAYA, "importance": 3}],
            "duplicates": [], "changes": [], "summaries": [], "raw": []}
    res = consolidate.apply(mem, data, groups, [])
    assert res["gists"] == 1
    assert "anxiety" not in _close_people(mem.active_block())


def test_a_persons_summary_does_not_carry_private_items(maya):
    mem, eid, a, b = maya
    groups = [(eid, "Maya (sister)", mem.entity_items(eid))]
    prompt_items = "\n".join(consolidate._record(i) for _e, _l, items in groups for i in items)
    data = {"gists": [], "duplicates": [], "changes": [],
            "summaries": [{"group": 1, "summary": "Sam's younger sister, in therapy for anxiety."}], "raw": []}
    consolidate.apply(mem, data, groups, [])
    # either the pass never shows the model the confided items, or what it writes from them stays out of the open list
    assert "therapist" not in prompt_items or "anxiety" not in _close_people(mem.active_block())

