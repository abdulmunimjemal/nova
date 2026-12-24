"""The generated memory bench worlds: sizes per split, stable output, and answers that follow from the spoken lines."""
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))

import memory_cases as cases  # noqa: E402
import memory_world as world  # noqa: E402
from memory_answers import MONTHS, WEEKDAYS, check  # noqa: E402


def _resolve(said: date, phrase: str) -> date:
    """What a listener takes a spoken day to mean, read without the generator's help."""
    if phrase in ("today", "tomorrow", "yesterday"):
        return said + timedelta(days={"today": 0, "tomorrow": 1, "yesterday": -1}[phrase])
    m = re.fullmatch(r"(this|on) (\w+)", phrase)
    if m and m.group(2).lower() in WEEKDAYS:
        wd = WEEKDAYS.index(m.group(2).lower())
        step = 1 if m.group(1) == "this" else -1
        d = said + timedelta(days=step)
        while d.weekday() != wd:
            d += timedelta(days=step)
        return d
    m = re.fullmatch(r"on the (\d+)\w\w(?: of (\w+))?", phrase)
    day = int(m.group(1))
    if not m.group(2):
        return said.replace(day=day)
    month = MONTHS.index(m.group(2).lower()) + 1
    options = []
    for k in (-1, 0, 1):
        try:
            options.append(date(said.year + k, month, day))
        except ValueError:                   # the 29th of February outside a leap year
            pass
    return min(options, key=lambda d: abs((d - said).days))


def test_spoken_days_mean_the_day_they_were_made_from():
    rnd = random.Random(5)
    for _ in range(3000):
        said = date(2026, 1, 1) + timedelta(days=rnd.randint(0, 800))
        when = said + timedelta(days=rnd.randint(-60, 60))
        assert _resolve(said, world.say_when(said, when)) == when, (said, when, world.say_when(said, when))


def test_held_and_sealed_cover_every_category():
    for name in ("held", "sealed"):
        got = world.counts(world.split(name))
        for kind, label in cases.CATEGORIES.items():
            if label[0].isdigit():
                need = 40 if kind in ("update", "time") else 20
                assert got[kind] >= need, (name, kind, got[kind])


def test_the_same_split_comes_out_the_same():
    def text(scs):
        return [(s.name, s.person, s.start, [p.say for p in cases.probes_of(s)]) for s in scs]
    assert text(world.split("held")) == text(world.split("held"))
    assert text(world.split("held")) != text(world.split("sealed"))


def test_every_probe_has_three_wordings_and_comes_in_order():
    for s in world.GENERATED:
        days = [se.day for se in s.sessions if isinstance(se, cases.Session)]
        assert days == sorted(days), s.name
        seen = set()
        for p in cases.probes_of(s):
            assert len({p.say, *p.phrasings}) == 3, (s.name, p.say)
            assert p.say not in seen, (s.name, p.say)
            seen.add(p.say)


def test_answers_fit_the_day_they_are_asked():
    """A day asked about is a real calendar day; a length of time is positive; a past event is in the past."""
    for s in world.GENERATED:
        for p, today in cases.probe_days(s):
            a = p.answer
            if a is None:
                continue
            if a.kind == "number":
                assert float(a.value) > 0, (s.name, p.say)
            if a.kind == "date" and p.say.startswith(("when was", "what day did")):
                assert a.value < today, (s.name, p.say)


def test_a_typed_answer_accepts_its_own_truth_and_refuses_the_old_value():
    for s in world.GENERATED:
        for p, today in cases.probe_days(s):
            a = p.answer
            if a is None or a.kind != "names" or not a.avoid:
                continue
            right = " and ".join(g[0] for g in a.want)
            assert check(a, f"It's {right}.", today)[0], (s.name, p.say)
            assert not check(a, f"It's {a.avoid[0]}.", today)[0], (s.name, p.say)


def test_a_life_spans_years_with_a_long_silence_and_questions_across_it():
    import memory_life as life
    for s in life.LIFE:
        talk = [se.day for se in s.sessions if isinstance(se, cases.Session)]
        assert talk == sorted(talk) and talk[-1] >= 700, s.name
        plants = sorted({se.day for se in s.sessions if isinstance(se, cases.Session)
                         and not any(isinstance(t, cases.Probe) for t in se.turns)})
        assert max(b - a for a, b in zip(plants, plants[1:])) >= 70, s.name         # months without a word
        probes = cases.probes_of(s)
        assert len(probes) >= 28 and len({p.kind for p in probes}) >= 12, s.name
        assert len({d for _, d in cases.probe_days(s)}) >= 4, s.name                 # asked at several points
        for p in probes:
            assert len({p.say, *p.phrasings}) == 3, (s.name, p.say)


def test_what_a_life_question_wants_was_said_before_it_is_asked():
    """Each named answer has a word the person said before the day of the question (nothing the bench invented)."""
    import memory_life as life
    for s in life.LIFE:
        for se in s.sessions:
            if not isinstance(se, cases.Session):
                continue
            said = " ".join(t.user.lower() for x in s.sessions if isinstance(x, cases.Session) and x.day <= se.day
                            for t in x.turns if isinstance(t, cases.Scripted))
            for p in se.turns:
                if isinstance(p, cases.Probe) and p.answer is not None and p.answer.kind == "names":
                    for group in p.answer.want:
                        assert any(w.lower() in said for w in group), (s.name, p.say, group)
