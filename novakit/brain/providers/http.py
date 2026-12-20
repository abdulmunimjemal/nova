"""Small shared HTTP helpers for the adapters (requests only, no vendor SDKs).

Ported from Freefall providers/_http.py and config.py: the same timeouts, the same base URL safety
rule (check_base_url), the same scrubbed error text and SSE parsing. Nova is threaded, so this is
the synchronous version.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from typing import Any, Iterator
from urllib.parse import urlsplit

import requests

# Freefall DEFAULT_TIMEOUT: connect 10 s, read 60 s.
TIMEOUT = (10.0, 60.0)
USER_AGENT = "nova/1"

_PATTERNS = [
    (re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=\-]{6,}", re.I), r"\1 [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "[redacted]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[redacted]"),
    (re.compile(r"([?&](?:key|api[_-]?key|access[_-]?token|token)=)[^&\s\"']+", re.I), r"\1[redacted]"),
]


class ProviderError(RuntimeError):
    """An HTTP or protocol error. `status` is the HTTP status (None when there was no answer).
    The message is scrubbed of key values and token shapes."""

    def __init__(self, message: str, status: int | None = None, secrets: tuple = ()):
        super().__init__(redact(message, secrets))
        self.status = status


def redact(text: str, secrets=()) -> str:
    if not text:
        return text
    for s in sorted((s for s in secrets if s and len(s) >= 8), key=len, reverse=True):
        text = text.replace(s, "[redacted]")
    for rx, rep in _PATTERNS:
        text = rx.sub(rep, text)
    return text


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def check_base_url(vendor: str, url: str) -> None:
    """Raise ValueError for a URL that would leak keys or screenshots (Freefall config.check_base_url).
    The error never echoes the URL, which may hold a credential."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        raise ValueError(f"base URL for {vendor!r} is not a valid URL") from None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError(f"base URL for {vendor!r} must not contain credentials")
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"base URL for {vendor!r} must be an http:// or https:// URL")
    cleartext_ok = os.environ.get("NOVA_ALLOW_CLEARTEXT_BASE_URL") == "1"
    if parts.scheme == "http" and not is_loopback(host) and not cleartext_ok:
        raise ValueError(
            f"base URL for {vendor!r} uses cleartext http:// to {host!r}, which would send keys and screenshots "
            "unencrypted; use https://, an SSH tunnel to a local port, or set NOVA_ALLOW_CLEARTEXT_BASE_URL=1")


def safe_error_text(body: bytes | str, limit: int = 400, secrets=()) -> str:
    """Error message only, credentials scrubbed; keeps the error code when the body has one."""
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, list) and err and isinstance(err[0], dict):
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or err)
            code = err.get("code") or err.get("status")
            for more in (code, err.get("param")):            # the parameter a server refuses, when it says which
                if isinstance(more, (str, int)) and str(more) not in text:
                    text = f"{text} ({more})"
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    return redact(text, secrets)[:limit]


def session_for(base_url: str) -> requests.Session:
    s = requests.Session()
    s.headers["user-agent"] = USER_AGENT
    # A local model must not go through a proxy (Freefall: trust_env only for remote hosts).
    s.trust_env = not is_loopback(urlsplit(base_url).hostname)
    return s


def sse_json(url: str, *, headers: dict, payload: dict, secrets=(), session=None, cancel=None,
             comments: bool = False) -> Iterator[dict]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives. With `comments`, SSE comment lines
    come too, as {"_comment": text} (OpenRouter sends ": OPENROUTER PROCESSING" while a server tool runs)."""
    s = session or session_for(url)
    try:
        resp = s.post(url, headers=headers, json=payload, stream=True, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise ProviderError(f"could not reach {urlsplit(url).hostname}: {type(e).__name__}", None, secrets) from None
    with resp:
        host = urlsplit(url).hostname
        resp.encoding = "utf-8"   # SSE is always UTF-8; requests would guess Latin-1 for text/event-stream ("31Â°C")
        if resp.status_code >= 400:
            raise ProviderError(f"HTTP {resp.status_code} from {host}: {safe_error_text(resp.content, secrets=secrets)}",
                                resp.status_code, secrets)
        pending: list[str] = []
        try:
            for data in _sse_data(resp, comments):
                if cancel is not None and cancel():
                    return
                if isinstance(data, dict):
                    yield data
                    continue
                if data is None:
                    if not pending:
                        continue
                    raw = "\n".join(pending)
                    pending.clear()
                elif pending:
                    pending.append(data)
                    continue
                else:
                    raw = data   # some compatible servers omit separators between complete objects
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError as exc:
                    if data is not None and exc.pos == len(raw):
                        pending.append(data)
                    continue
                if isinstance(event, dict):
                    yield event
        except requests.RequestException as e:
            raise ProviderError(f"the stream from {host} broke: {type(e).__name__}", None, secrets) from None


def _sse_data(resp, comments: bool = False) -> Iterator[str | dict | None]:
    for line in resp.iter_lines(decode_unicode=True):
        if not line:
            yield None
        elif comments and line.startswith(":"):
            yield {"_comment": line[1:].strip()}
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                break
            if data:
                yield data
    yield None


def post_json(url: str, *, headers: dict, payload: dict, secrets=(), timeout=TIMEOUT) -> dict[str, Any]:
    s = session_for(url)
    try:
        resp = s.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise ProviderError(f"could not reach {urlsplit(url).hostname}: {type(e).__name__}", None, secrets) from None
    if resp.status_code >= 400:
        raise ProviderError(f"HTTP {resp.status_code} from {urlsplit(url).hostname}: "
                            f"{safe_error_text(resp.content, secrets=secrets)}", resp.status_code, secrets)
    return resp.json()
