"""The wake word: "Hey Nova", with the near misses speech to text makes of the name. Everything else that is said is understood
by a model (novakit/brain/decide/orders.py and up)."""

import re


_FILLERS = {"a", "uh", "um", "umm", "hmm", "so", "and", "oh", "okay", "ok", "yo", "well"}


_GREETINGS = {"hey", "hi", "hello", "hej", "hei", "hay", "he", "hai", "ay", "eh", "hallo", "hejsan", "by", "i", "a",
              "heyy", "ey", "hy", "high", "hiya", "okay", "ok"}


_CALLS = {"hey", "hi", "hello", "hej", "hei", "hay", "hallo", "heyy", "ey", "okay", "ok"}      # greetings that are little else


def wake_maybe(text: str):
    """A near miss of "Hey Nova" (the recognizer said "Hey no", "Okay, no", "No, no", "By Nova").
    Returns the rest, to be handled as speech that may not be for Nova (the model stays silent if not)."""
    toks = [(m.group(0).lower(), m.end()) for m in re.finditer(r"[A-Za-z\u00C0-\u024F']+", text)][:5]
    for k, (w, end) in enumerate(toks[:3]):
        if (4 <= len(w) <= 6 and _close(w, "nova", 0.6)) or w in ("noah", "nora", "novo", "nava", "lova", "nover", "nowa"):
            return text[end:].lstrip(" ,.!?;:-")
    if len(toks) >= 2 and toks[0][0] in _GREETINGS | {"no"} and toks[1][0] in ("no", "now", "noah", "over", "lover"):
        rest = text[toks[1][1]:].lstrip(" ,.!?;:-")
        if not rest.strip() and toks[0][0] in ("okay", "ok", "no", "i", "a"):
            return None                     # "Okay, no." / "No, no." on their own are everyday speech
        return rest
    return None


def _close(word, target, cutoff):
    import difflib
    return difflib.SequenceMatcher(None, word, target).ratio() >= cutoff


def wake_match(text: str):
    """Fuzzy "Hey Nova" at the start of an utterance, tolerant of speech recognition spellings
    (Hej Nova, Hey Noval, Heinova, No va). Returns the rest of the text, or None when there is no wake word."""
    toks = [(m.group(0).lower(), m.end()) for m in re.finditer(r"[A-Za-z\u00C0-\u024F']+", text)][:7]
    i = 0
    while i < len(toks) and i < 3 and (toks[i][0] in _FILLERS or toks[i][0] in _GREETINGS):
        i += 1
    greeted = any(t in _GREETINGS for t, _ in toks[:i])
    for k in range(i, min(i + 2, len(toks))):           # also try one leftover filler or greeting
        w, end = toks[k]
        # one word: "nova", "noval", "novah"; with a greeting glued on: "heinova", "heynova"
        if w in ("nover", "novar", "nowa", "noah va") or _close(w, "nova", 0.75) or _close(w, "heynova", 0.8) or (w.endswith("nova") and len(w) <= 8):
            rest = text[end:].lstrip(" ,.!?;:-")
            again = wake_match(rest) if rest else None      # "Hey Nova, hey Nova"
            return again if again is not None else rest
        # split: "no va", "no vah"
        if k + 1 < len(toks) and _close(w + toks[k + 1][0], "nova", 0.85):
            return text[toks[k + 1][1]:].lstrip(" ,.!?;:-")
        if not (greeted and w in _FILLERS | _GREETINGS):
            break
    return None


def names_it(text: str) -> bool:
    """Its name is somewhere in the words ("Do you remember her, Nova?", "Now heinova"), spelled as speech to text spells it. No wake word
    (the name alone is also talk about it): the model is only not told that the name was missing."""
    return any(_close(w, "nova", 0.88) or (len(w) >= 6 and w.endswith("nova") and _close(w, "heynova", 0.8))
               for w in (t.lower() for t in re.findall(r"[A-Za-z\u00C0-\u024F']+", text)))


def called_in(text: str):
    """"Hey Nova" anywhere in what was said ("Wake up. Hey Nova, wake up."), for when Nova sleeps. After the first words the
    greeting and the name must both be there: the name alone is also talk about it. Returns the rest, or None."""
    rest = wake_match(text)
    if rest is not None:
        return rest
    for m in re.finditer(r"[A-Za-z\u00C0-\u024F']+", text):
        w = m.group(0).lower()
        if w in _CALLS or (len(w) >= 6 and w.endswith("nova") and _close(w, "heynova", 0.8)):
            rest = wake_match(text[m.start():])
            if rest is not None:
                return rest
    return None
