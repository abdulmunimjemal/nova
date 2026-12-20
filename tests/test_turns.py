"""Turn detection: answers to Nova's own questions count as talking to Nova."""


def test_decider_question_counts_replies():
    from novakit.brain.decide import decide
    q = decide.addressed_to_agent()
    text = q.question if hasattr(q, "question") else str(q)
    assert "an answer" in text and "reaction to what it just said" in text


def test_key_aliases_share_one_keychain_item():
    # "google" and "gemini" must be the same key: setup once saved to GOOGLE_API_KEY while Gemini read GEMINI_API_KEY.
    from novakit.brain.providers import keys
    assert keys.account("google") == keys.account("gemini") == "GEMINI_API_KEY"
    assert keys.account("Claude") == keys.account("anthropic") == "ANTHROPIC_API_KEY"
    assert keys.account("openrouter") == "OPENROUTER_API_KEY"
