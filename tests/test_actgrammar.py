"""The act grammar turns a weak model's garbled steps into steps or a problem the model can fix."""
import pytest

from novakit.hands import actgrammar


@pytest.mark.parametrize("raw, want", [
    (["drag w32 to w40"], [{"do": "drag", "id": "w32", "to": "w40"}]),
    (["type text: Item"], [{"do": "type", "text": "Item"}]),
    ([{"do": "key", "keys": "Healthy Breakfast"}], [{"do": "type", "text": "Healthy Breakfast"}]),
    ([{"do": "paste_text", "rows": [["Item", "Amount"], ["Rent", 1200]]}], [{"do": "paste_text", "text": "Item\tAmount\nRent\t1200"}])])
def test_garbled_steps_are_repaired(raw, want):
    assert actgrammar.normalize(raw) == (want, [])


@pytest.mark.parametrize("raw", [{"do": 1, "id": 35}, {"do": "key,keys:"}, {"do": "key"}, {"do": "paste_text", "rows": ["a", 1]}])
def test_unusable_steps_become_problems(raw):
    steps, problems = actgrammar.normalize([raw])
    assert steps == [] and problems
