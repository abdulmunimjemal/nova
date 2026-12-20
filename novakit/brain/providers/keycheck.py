"""Check a pasted API key before it is saved (Freefall FreefallCore/KeyCheck.swift).

One free request that lists models or describes the key: no screenshot, no prompt, nothing billed.
It goes where the brain will send that key: the company's own API, or the custom base URL set for
it. A base URL the brain itself would refuse never gets the key; the key is then saved without a
check and shown as not verified, so a gateway user can always finish setup.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import requests

from .http import check_base_url

VALID, LIMITED, REFUSED, UNREACHABLE, NOT_VERIFIED = "valid", "limited", "refused", "unreachable", "not_verified"

MESSAGES = {
    VALID: "Key checked and saved in the Keychain.",
    LIMITED: "Key accepted and saved, but the company says it is over its limit or out of credit.",
    REFUSED: "The company refused this key. Check it and paste it again.",
    UNREACHABLE: "Could not check the key (no connection?). Save it anyway, or try again.",
    NOT_VERIFIED: "Saved in the Keychain, not verified: your custom base URL could not confirm the key.",
}


def saves(verdict: str) -> bool:
    """Whether to save without asking again."""
    return verdict in (VALID, LIMITED, NOT_VERIFIED)


@dataclass
class Route:
    base: str
    path: str
    headers: Callable[[str], dict]


def _bearer(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


ROUTES = {
    "openai": Route("https://api.openai.com/v1", "/models", _bearer),
    "anthropic": Route("https://api.anthropic.com/v1", "/models",
                       lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"}),
    "gemini": Route("https://generativelanguage.googleapis.com/v1beta", "/models", lambda k: {"x-goog-api-key": k}),
    "openrouter": Route("https://openrouter.ai/api/v1", "/key", _bearer),
}


def plan(vendor: str, key: str, base_url: str | None = None):
    """("send", url, headers, custom) | ("save_unchecked",) | ("none",)."""
    k = (key or "").strip()
    r = ROUTES.get(vendor)
    if not k or r is None:
        return ("none",)
    custom = (base_url or "").strip().strip("/")
    is_custom = bool(custom) and custom != r.base
    if is_custom:
        try:
            check_base_url(vendor, custom)
        except ValueError:
            return ("save_unchecked",)
    return ("send", (custom if is_custom else r.base) + r.path, r.headers(k), is_custom)


def verdict(status: int | None, custom: bool = False) -> str:
    if status is None:
        return NOT_VERIFIED if custom else UNREACHABLE
    if 200 <= status < 300:
        return VALID
    if status in (401, 403):
        return REFUSED
    if status in (402, 429):
        return LIMITED
    if status == 400 and not custom:
        return REFUSED      # Gemini answers 400 API_KEY_INVALID
    return NOT_VERIFIED if custom else UNREACHABLE


def _send(url: str, headers: dict) -> int | None:
    s = requests.Session()
    s.trust_env = False
    try:
        return s.get(url, headers=headers, timeout=10, allow_redirects=False).status_code
    except requests.RequestException:
        return None


def check(vendor: str, key: str, base_url: str | None = None, send: Callable[[str, dict], int | None] = _send) -> str:
    p = plan(vendor, key, base_url)
    if p[0] == "none":
        return UNREACHABLE
    if p[0] == "save_unchecked":
        return NOT_VERIFIED
    _, url, headers, custom = p
    return verdict(send(url, headers), custom)
