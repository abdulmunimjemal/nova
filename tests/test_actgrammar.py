"""The act grammar turns a weak model's garbled steps into a fixable problem."""
from novakit.hands import actgrammar




def test_numeric_action_is_a_problem_the_model_can_fix():
    steps, problems = actgrammar.normalize([{"do": 1, "id": 35}])
    assert steps == [] and problems and "action word" in problems[0]


def test_drag_between_ids():
    assert actgrammar.normalize(["drag w32 to w40"])[0] == [{"do": "drag", "id": "w32", "to": "w40"}]
    assert actgrammar.normalize(["drag 1 2 3 4"])[0][0]["x2"] == 3.0


def test_type_drops_a_text_label():
    assert actgrammar.normalize(["type text: Item"])[0] == [{"do": "type", "text": "Item"}]
    assert actgrammar.normalize(["type text=Amount"])[0] == [{"do": "type", "text": "Amount"}]
    assert actgrammar.normalize(["type textbook"])[0] == [{"do": "type", "text": "textbook"}]


def test_a_table_is_pasted_with_tabs_and_lines():
    ok, probs = actgrammar.normalize([{"do": "paste_text", "rows": [["Item", "Amount"], ["Rent", 1200], [None, 3]]}])
    assert ok == [{"do": "paste_text", "text": "Item\tAmount\nRent\t1200\n\t3"}] and not probs
    ok, probs = actgrammar.normalize([{"do": "paste_text", "rows": ["Item", "Amount", "Rent", 1200]}])
    assert probs and "list of rows" in str(probs[0])


def test_key_step_with_words_types_them():
    assert actgrammar.normalize([{"do": "key", "keys": "Healthy Breakfast"}])[0] == [{"do": "type", "text": "Healthy Breakfast"}]
    assert actgrammar.normalize([{"do": "key", "keys": "1200"}])[0] == [{"do": "type", "text": "1200"}]
    assert actgrammar.normalize([{"do": "key", "keys": "cmd+a"}])[0][0]["do"] == "key"
    assert actgrammar.normalize([{"do": "key", "keys": "return"}])[0][0]["do"] == "key"


def test_garbled_and_empty_key_steps_are_problems():
    for st in ({"do": "key,keys:"}, {"do": "key"}):
        ok, probs = actgrammar.normalize([st])
        assert not ok and probs
