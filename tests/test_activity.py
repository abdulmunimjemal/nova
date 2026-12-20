from novakit.assistant.activity import Activity


def test_timeline_merges_and_skips(tmp_path):
    t = [1_000_000.0]
    a = Activity(reader=lambda: None, path=tmp_path / "a.json", clock=lambda: t[0])
    for cur in [{"app": "Google Chrome", "title": "Tax form", "url": "docs.google.com/forms/x"}] * 3 + \
               [{"app": "1Password", "title": "Vault", "url": ""}, {"app": "Slack", "title": "Priya", "url": ""}] * 1:
        a.note(cur)
        t[0] += 5
    out = a.recent(30)
    assert "Tax form" in out and "Slack: Priya" in out and "1Password" not in out
    assert out.count("Tax form") == 1
    a.save()
    assert "Tax form" in Activity(reader=lambda: None, path=tmp_path / "a.json", clock=lambda: t[0]).recent(30)
