"""A field is a secret field by its own structure: the secure role, an input of type password, or a credential,
one-time-code or card autocomplete token. Never by its name."""
import pytest

from novakit.safety import relaxed, signals


@pytest.mark.parametrize("value, secret", [
    ("current-password", True), ("new-password", True), ("one-time-code", True), ("cc-number", True), ("cc-csc", True),
    ("cc-exp", True), ("shipping cc-number", True), ("section-a billing CC-NAME", True),
    ("off", False), ("on", False), ("username", False), ("email", False), ("tel", False), ("", False), (None, False),
])
def test_autocomplete_tokens_the_html_standard_defines_for_secrets(value, secret):
    assert signals.secret_autocomplete(value) is secret


@pytest.mark.parametrize("el, secret", [
    ({"role": "AXTextField", "subrole": "AXSecureTextField"}, True),
    ({"role": "AXSecureTextField"}, True),
    ({"role": "AXTextField", "secure": True}, True),
    ({"role": "AXTextField", "input_type": "password"}, True),
    ({"role": "AXTextField", "autocomplete": "one-time-code"}, True),
    ({"role": "AXTextField", "title": "Password", "description": "PIN", "placeholder": "Kennwort"}, False),
    ({"role": "AXTextField", "title": "\u5bc6\u7801 \u30d1\u30b9\u30ef\u30fc\u30c9 \ube44\u00ad\ubc00\ubc88\ud638"}, False),
    ({}, False), (None, False),
])
def test_a_secret_field_is_told_by_structure_only(el, secret):
    assert signals.holds_secret(el) is secret


def test_credentials_always_ask_is_read_from_the_same_structure():
    ask = {"verdict": "ask", "reason": "x"}
    for ctx in ({"focused": {"role": "AXTextField", "autocomplete": "one-time-code"}},
                {"target": {"role": "AXTextField", "input_type": "password"}}, {"secure_input": True}):
        assert relaxed.credential(ask, "type", {}, ctx)
    assert not relaxed.credential(ask, "type", {}, {"focused": {"role": "AXTextField", "title": "Password"}})
    assert relaxed.credential({**ask, "credential": True}, "type", {}, {})


def test_the_page_scripts_use_the_same_tokens():
    from novakit.hands import webpage
    for token in signals.SECRET_AUTOCOMPLETE:
        assert token.replace("-", r"\-") in signals.js_pattern()
    assert "%SECRET_AC%" in webpage._JS_LIST and "%SECRET_AC%" in webpage._JS_DESCRIBE
