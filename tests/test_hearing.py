from novakit.voice.listen.hearing import Hearing


def test_seeded_and_learned(tmp_path):
    h = Hearing(tmp_path / "h.json")
    assert h.apply("open the next reason tax form") == "open the next reason tax form"   # nothing built in
    h.add("next reason", "NexReason")
    assert h.apply("open the next reason tax form") == "open the NexReason tax form"
    assert h.apply("Next  Reason, hi") == "NexReason, hi"
    assert h.apply("the next reasonable thing") == "the next reasonable thing"
    h.add("pre ya shah", "Priya Shah")
    assert Hearing(tmp_path / "h.json").apply("email pre ya shah") == "email Priya Shah"
    assert "too common" in h.add("the", "Thee")
