"""The memory bench's scenarios against Nova's code: no scenario can be known by the product, and every check of a probe
agrees with the replies its rubric allows and forbids. Reads only the repo."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench"))

import memory_cases as cases  # noqa: E402


def test_no_scenario_name_or_invented_person_appears_in_novas_code():
    words = sorted({w for s in cases.SCENARIOS for w in [s.person, *s.names]}
                   | {s.name for s in cases.SCENARIOS if "_" in s.name})
    found = []
    for f in sorted((ROOT / "novakit").rglob("*.py")):
        text = f.read_text("utf-8", "ignore")
        found += [f"{f.relative_to(ROOT)}: {w}" for w in words if re.search(rf"\b{re.escape(w)}\b", text)]
    assert not found


def test_probe_checks_agree_with_their_examples():
    for s in cases.SCENARIOS:
        for p, day in cases.probe_days(s):
            assert all(cases.reply_ok(p, ex, day) for ex in p.ok_examples), (s.name, p.say)
            assert not any(cases.reply_ok(p, ex, day) for ex in p.bad_examples), (s.name, p.say)


def test_every_long_category_has_five_probes_in_two_scenarios():
    by_kind: dict[str, set] = {}
    count: dict[str, int] = {}
    for s in cases.LONG:
        for p in cases.probes_of(s):
            by_kind.setdefault(p.kind, set()).add(s.name)
            count[p.kind] = count.get(p.kind, 0) + 1
    assert all(count[k] >= 5 and len(by_kind[k]) >= 2 for k in count), count
