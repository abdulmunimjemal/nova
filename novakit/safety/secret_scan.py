"""Does a file hold a live key or token? The one check for releases (novakit/setup/update.py) and the public copy
(scripts/public_check.py). Clearly fake ones pass: a marker word (fake, demo, example, test, dummy, not-a, secret), a body of
very few distinct characters (sk-ant-api03-aaaaaaaa), or a run of the alphabet (sk-ant-abcdefghijklmnop). Those are the
fakes Nova's tests use to check redaction."""
from __future__ import annotations

import re

SECRET = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{10,}|\bsk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|\bgh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|\bxox[abposr]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|GOCSPX-[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b|\bhf_[A-Za-z0-9]{30,}|\bntn_[A-Za-z0-9]{30,}"
    r"|\"seed\": ?\"[A-Za-z0-9+/]{43}=\"")                       # the last one: the key that signs updates
FAKE_MARKERS = ("fake", "demo", "example", "test", "dummy", "not-a", "secret")
PREFIX = re.compile(r"^(?:sk-ant-(?:api\d+-)?|sk-(?:proj-|or-v1-)?|AIza|gh[pousr]_|github_pat_|xox[abposr]-|GOCSPX-|"
                    r"AKIA|hf_|ntn_)")


def is_fake(token: str) -> bool:
    low = token.lower()
    if any(m in low for m in FAKE_MARKERS):
        return True
    body = PREFIX.sub("", token).lower().replace("-", "").replace("_", "")
    return len(set(body)) <= 6 or "abcdefghij" in body


def secrets_in(text: str) -> list[str]:
    return [m.group(0) for m in SECRET.finditer(text) if not is_fake(m.group(0))]
