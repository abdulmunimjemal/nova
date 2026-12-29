"""Every setting is declared once (novakit/settings/schema.py): key, default, validator and a line saying what it does.
The defaults, validators, key list and the docs table are derived from those declarations."""
from novakit import settings
from novakit.settings import catalog, registry, schema


def _own(s):
    return not isinstance(s.read, schema.External)


def test_each_key_is_declared_once_with_a_line_and_a_section():
    keys = [s.key for s in settings.SETTINGS]
    assert len(keys) == len(set(keys)) == len(settings.VALID_KEYS)
    assert all(s.doc.strip() and s.section for s in settings.SETTINGS)
    assert set(settings.READERS) == set(keys)
    assert list(settings.VALID_KEYS) == keys                 # settings.json and the tool list follow the declarations


def test_every_default_passes_its_own_validator():
    for s in filter(_own, settings.SETTINGS):
        clean, err = s.read(s.key, s.default, dict(settings._FLAT_DEFAULTS))
        assert err is None, f"{s.key}: its default is refused: {err}"
        assert clean == s.default or str(clean) == str(s.default), f"{s.key}: default {s.default!r} reads as {clean!r}"


def test_a_key_that_waits_for_an_area_is_refused_until_it_registers():
    external = [s for s in settings.SETTINGS if not _own(s)]
    assert external and all(registry.expected()[s.key] == s.read.owner for s in external)
    for s in external:
        assert s.read(s.key, "x")[1]


def test_numbers_and_flags_refuse_words_that_are_neither():
    for s in filter(_own, settings.SETTINGS):
        if isinstance(s.default, (bool, int, float)):
            assert settings._validate(s.key, "nonsense", dict(settings._FLAT_DEFAULTS))[1], s.key


def test_the_docs_table_is_the_declarations():
    text = catalog.DOC.read_text(encoding="utf-8")
    assert catalog.merged(text) == text, "docs/configuration.md is stale: run python -m novakit.settings.catalog"
    assert all(f"`{k}`" in text for k in settings.VALID_KEYS)
