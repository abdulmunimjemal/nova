"""Test a pasted API key and say what is wrong in plain words, with the fix (setup's key step).

keycheck.py answers "valid, limited, refused or unreachable". This goes one step further for setup and
for the mascot: it reads the status AND the company's error text, and names the problem a person can fix:

  ok          the key works
  bad_key     the company does not know this key (typo, revoked, wrong company)
  no_credit   the account has no credit, no billing set up, or its quota is used up
  region      the company does not serve the country this Mac connects from
  rate_limit  too many requests right now; wait a minute
  no_access   the key is real but may not use this model or product
  offline     no answer at all (no connection, a firewall, a VPN)
  down        the company's servers answered with an error of their own
  unknown     anything else (the status is kept for the log, never the key)

Every check is one free request (list models, describe the key, read the balance): nothing is billed and
no prompt is sent. A few companies show no credit problem on a free request (OpenAI, Anthropic, Gemini);
with setup.key_probe on (the default), one extra 1-token request finds it (about a thousandth of a cent;
nothing at all when the account cannot pay). On 16 Dec 2026 the Gemini key on this Mac passed the free check
but its project has no billing: only the probe shows it.

The key is never logged, printed or put in a message: errors are matched on the company's text after
scrub() removed anything shaped like a key.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Callable
from urllib.parse import urlsplit

import requests

from .keys import VENDOR_NAMES

OK, BAD_KEY, NO_CREDIT, REGION, RATE_LIMIT, NO_ACCESS, OFFLINE, DOWN, UNKNOWN = (
    "ok", "bad_key", "no_credit", "region", "rate_limit", "no_access", "offline", "down", "unknown")


MAX_LIST = 400_000                # a company's list of models, whole


@dataclass(frozen=True)
class Vendor:
    id: str
    name: str
    url: str                                  # the free check: GET this
    headers: Callable[[str], dict]
    keys_url: str                             # where to make or copy a key
    billing_url: str                          # where to add credit or set up billing
    region_url: str = ""                      # the company's list of supported countries
    body_check: str = ""                      # how to read a 200 answer for credit (see _credit_from_body)
    probe: dict = field(default_factory=dict)  # the optional 1-token request (setup.key_probe)
    shape: str = ""                           # a regex a key from this company matches


def _bearer(k: str) -> dict:
    return {"Authorization": f"Bearer {k}"}


VENDORS: dict[str, Vendor] = {v.id: v for v in (
    Vendor("openai", "OpenAI", "https://api.openai.com/v1/models", _bearer,
           "https://platform.openai.com/api-keys",
           "https://platform.openai.com/settings/organization/billing/overview",
           "https://platform.openai.com/docs/supported-countries",
           probe={"url": "https://api.openai.com/v1/chat/completions",
                  "json": {"model": "gpt-6-luna", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}},
           shape=r"^sk-(proj-|svcacct-)?[A-Za-z0-9_\-]{20,}$"),
    Vendor("anthropic", "Anthropic", "https://api.anthropic.com/v1/models",
           lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"},
           "https://console.anthropic.com/settings/keys", "https://console.anthropic.com/settings/billing",
           "https://www.anthropic.com/supported-countries",
           probe={"url": "https://api.anthropic.com/v1/messages",
                  "json": {"model": "claude-haiku-5-5", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}},
           shape=r"^sk-ant-[A-Za-z0-9_\-]{8,}$"),
    Vendor("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/models",
           lambda k: {"x-goog-api-key": k}, "https://aistudio.google.com/apikey",
           "https://aistudio.google.com/usage", "https://ai.google.dev/gemini-api/docs/available-regions",
           probe={"url": "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent",
                  "json": {"contents": [{"parts": [{"text": "hi"}]}], "generationConfig": {"maxOutputTokens": 1}}},
           shape=r"^AIza[0-9A-Za-z_\-]{30,}$"),
    Vendor("openrouter", "OpenRouter", "https://openrouter.ai/api/v1/key", _bearer,
           "https://openrouter.ai/keys", "https://openrouter.ai/settings/credits", body_check="openrouter",
           probe={"url": "https://openrouter.ai/api/v1/chat/completions",
                  "json": {"model": "google/gemini-3.1-flash-lite", "max_tokens": 1,
                           "messages": [{"role": "user", "content": "hi"}]}},
           shape=r"^sk-or-[A-Za-z0-9_\-]{8,}$"),
    Vendor("xai", "xAI", "https://api.x.ai/v1/api-key", _bearer, "https://console.x.ai",
           "https://console.x.ai", body_check="xai", shape=r"^xai-[A-Za-z0-9]{20,}$"),
    Vendor("groq", "Groq", "https://api.groq.com/openai/v1/models", _bearer, "https://console.groq.com/keys",
           "https://console.groq.com/settings/billing", shape=r"^gsk_[A-Za-z0-9]{20,}$"),
    Vendor("elevenlabs", "ElevenLabs", "https://api.elevenlabs.io/v1/user/subscription",
           lambda k: {"xi-api-key": k}, "https://elevenlabs.io/app/settings/api-keys",
           "https://elevenlabs.io/app/subscription", body_check="elevenlabs", shape=r"^sk_[A-Za-z0-9]{20,}$"),
    Vendor("deepgram", "Deepgram", "https://api.deepgram.com/v1/projects", lambda k: {"Authorization": f"Token {k}"},
           "https://console.deepgram.com", "https://console.deepgram.com"),
    Vendor("cartesia", "Cartesia", "https://api.cartesia.ai/voices?limit=1",
           lambda k: {"Authorization": f"Bearer {k}", "Cartesia-Version": "2026-08-14"}, "https://play.cartesia.ai/keys",
           "https://play.cartesia.ai/subscription"),
    Vendor("assemblyai", "AssemblyAI", "https://api.assemblyai.com/v2/transcript?limit=1",
           lambda k: {"Authorization": k}, "https://www.assemblyai.com/app/api-keys",
           "https://www.assemblyai.com/app/account"),
    Vendor("ultravox", "Ultravox", "https://api.ultravox.ai/api/calls?pageSize=1", lambda k: {"X-API-Key": k},
           "https://app.ultravox.ai/settings", "https://app.ultravox.ai/billing"),
)}

# The company's own words that tell the problems apart (lower case, matched on the scrubbed body).
REGION_WORDS = ("unsupported_country", "country, region, or territory", "user location is not supported",
                "location is not supported", "not available in your country", "not available in your region",
                "unsupported region", "region is not supported", "request originated from an unsupported")
CREDIT_WORDS = ("insufficient_quota", "exceeded your current quota", "credit balance", "insufficient balance",
                "insufficient_balance", "billing", "payment required", "out of credits", "no credits",
                "quota_exceeded", "add credits", "top up", "insufficient credits", "spending limit",
                "account is not active", "quota exceeded", "payment_required", "billing_not_active",
                "credit_balance_exhausted", "free_disabled", "past_due")
BAD_KEY_WORDS = ("api_key_invalid", "api key not valid", "invalid api key", "invalid_api_key", "incorrect api key",
                 "invalid x-api-key", "invalid authentication", "unauthorized", "invalid_auth", "not a valid key")


@dataclass
class Diagnosis:
    vendor: str
    code: str
    ok: bool
    title: str          # a few words: the mascot's caption
    detail: str         # what is wrong, plain words
    fix: str            # what to do
    fix_url: str = ""
    fix_label: str = ""
    say: str = ""       # what the mascot says out loud
    mood: str = "ok"    # ok | warn | red
    status: int | None = None
    saved: bool = False
    note: str = ""
    models: list = field(default_factory=list)    # chat models the key can use (when the check lists them)

    def to_dict(self) -> dict:
        return asdict(self)


def scrub(text: str, key: str = "", limit: int = 4000) -> str:
    t = str(text or "")
    if key and len(key) >= 6:
        t = t.replace(key, "[key]")
    t = re.sub(r"\b(sk|xai|gsk|sk_or|sk-or|sk-ant)[-_][A-Za-z0-9_\-]{8,}", "[key]", t)
    t = re.sub(r"\bAIza[0-9A-Za-z_\-]{20,}", "[key]", t)
    return t[:limit]


def display_name(vendor: str) -> str:
    v = VENDORS.get(vendor)
    return v.name if v else VENDOR_NAMES.get(vendor, vendor)


def looks_wrong(vendor: str, key: str) -> str | None:
    """A key that is clearly from another company (pasted in the wrong box): which one, else None."""
    k = (key or "").strip()
    v = VENDORS.get(vendor)
    if not k:
        return None
    # OpenAI's "sk-..." also matches sk-ant- and sk-or- keys: a more specific shape wins.
    for other in VENDORS.values():
        if other.id in (vendor, "openai") or not other.shape or not re.match(other.shape, k):
            continue
        return other.id
    if v and v.shape and re.match(v.shape, k):
        return None
    if vendor != "openai" and re.match(VENDORS["openai"].shape, k):
        return "openai"
    return None


def _credit_from_body(kind: str, body) -> bool | None:
    """True when a 200 answer shows the account is out of credit; None when it does not say."""
    if not isinstance(body, dict):
        return None
    try:
        if kind == "openrouter":
            d = body.get("data") or {}
            rem = d.get("limit_remaining")
            return rem is not None and float(rem) <= 0
        if kind == "xai":
            return bool(body.get("team_blocked") or body.get("api_key_blocked") or body.get("api_key_disabled"))
        if kind == "elevenlabs":
            used, limit = body.get("character_count"), body.get("character_limit")
            if body.get("status") in ("past_due", "unpaid", "cancelled", "free_disabled"):
                return True
            return used is not None and limit is not None and int(limit) > 0 and int(used) >= int(limit)
        if kind == "ultravox":
            bal = body.get("balance") or body.get("billingBalance")
            return bal is not None and float(bal) <= 0 and not body.get("hasActiveSubscription", True)
    except (TypeError, ValueError):
        return None
    return None


_MODEL_KEEP = {"openai": re.compile(r"^(gpt-|o\d)(?!.*(audio|realtime|transcribe|tts|image|search|embedding|instruct))"),
               "openai-compatible": re.compile(r"(?!.*(embed|tts|transcribe|image|moderation|realtime|audio|rerank))"),
               "anthropic": re.compile(r"^claude-"), "gemini": re.compile(r"^gemini-(?!.*(embedding|tts|image|live|transcribe|banana))")}


def models_from(vendor: str, body) -> list[str]:
    """Chat model ids from a list-models answer (OpenAI and Anthropic: data[].id; Gemini: models[].name)."""
    keep = _MODEL_KEEP.get(vendor)
    if keep is None or not isinstance(body, dict):
        return []
    rows = body.get("data") if isinstance(body.get("data"), list) else body.get("models")
    out = []
    for r in rows if isinstance(rows, list) else []:
        mid = str((r.get("id") or r.get("name") or "") if isinstance(r, dict) else "").removeprefix("models/")
        if mid and keep.match(mid) and mid not in out:
            out.append(mid)
    return sorted(out)[:400]


def classify(status: int | None, body_text: str = "", vendor: str = "") -> str:
    """The problem code for one answer (status and the company's own words)."""
    low = (body_text or "").lower()
    if status is None:
        return OFFLINE
    if 200 <= status < 300:
        return OK
    if any(w in low for w in REGION_WORDS):
        return REGION
    if status == 402:
        return NO_CREDIT
    if status == 429:
        return NO_CREDIT if any(w in low for w in CREDIT_WORDS) else RATE_LIMIT
    if status == 401:
        return BAD_KEY
    if status == 403:
        if any(w in low for w in CREDIT_WORDS):
            return NO_CREDIT
        if any(w in low for w in BAD_KEY_WORDS) or vendor == "gemini" and "api key" in low:
            return BAD_KEY
        return NO_ACCESS
    if status == 400:
        if any(w in low for w in BAD_KEY_WORDS):
            return BAD_KEY
        if any(w in low for w in CREDIT_WORDS):
            return NO_CREDIT          # Gemini: FAILED_PRECONDITION when billing is off
        return UNKNOWN
    if status == 404:
        return NO_ACCESS
    if status >= 500:
        return DOWN
    return UNKNOWN


def explain(vendor: str, code: str, status: int | None = None, wrong_company: str | None = None) -> Diagnosis:
    """The plain-words verdict, fix and link for a problem code."""
    v = VENDORS.get(vendor)
    name = v.name if v else display_name(vendor)
    keys_url = v.keys_url if v else ""
    billing = v.billing_url if v else ""
    d = dict(vendor=vendor, code=code, ok=code == OK, status=status)
    if code == OK:
        return Diagnosis(**d, title="Key works", detail=f"{name} accepted the key.", fix="", say=f"Your {name} key works.",
                         mood="ok")
    if code == BAD_KEY:
        other = f" It looks like a {display_name(wrong_company)} key." if wrong_company else ""
        return Diagnosis(**d, title="Key not accepted", mood="red",
                         detail=f"{name} does not recognise this key.{other}",
                         fix=f"Copy the key again from your {name} account, all of it, and paste it here.",
                         fix_url=keys_url, fix_label=f"Open {name} keys",
                         say=f"{name} doesn't accept that key. Copy it again from your {name} account.")
    if code == NO_CREDIT:
        return Diagnosis(**d, title="No credit or billing", mood="red",
                         detail=f"The key is real, but the {name} account has no credit or no billing set up.",
                         fix=f"Add credit or a payment method in {name} billing, then test again.",
                         fix_url=billing, fix_label=f"Open {name} billing",
                         say=f"Your {name} account is out of credit. Add credit in billing, then test again.")
    if code == REGION:
        return Diagnosis(**d, title="Not available where you are", mood="red",
                         detail=f"{name} does not serve the country this Mac connects from.",
                         fix=f"Pick another company here, or connect from a country {name} supports.",
                         fix_url=v.region_url if v and v.region_url else keys_url,
                         fix_label="See supported countries" if v and v.region_url else f"Open {name}",
                         say=f"{name} isn't available in your country. Pick another company.")
    if code == RATE_LIMIT:
        return Diagnosis(**d, title="Too many requests", mood="warn",
                         detail=f"{name} says this key made too many requests just now. The key itself is fine.",
                         fix="Wait a minute and test again. A new account may have a low limit at first.",
                         fix_url=billing, fix_label=f"See {name} limits",
                         say=f"{name} says slow down. Wait a minute and try again.")
    if code == NO_ACCESS:
        return Diagnosis(**d, title="Key cannot use this", mood="red",
                         detail=f"{name} knows the key, but it may not use this product or model.",
                         fix=f"Give the key access in your {name} account (project or model permissions), "
                             f"or make a new key with full access.",
                         fix_url=keys_url, fix_label=f"Open {name} keys",
                         say=f"That {name} key isn't allowed to use this. Check its permissions.")
    if code == OFFLINE:
        return Diagnosis(**d, title="No connection", mood="warn",
                         detail=f"Nova could not reach {name}.",
                         fix="Check the internet connection, VPN or firewall, then test again. "
                             "You can also save the key now and test later.",
                         say=f"I can't reach {name}. Check the connection.")
    if code == DOWN:
        return Diagnosis(**d, title=f"{name} has a problem", mood="warn",
                         detail=f"{name}'s servers answered with an error of their own. Your key may be fine.",
                         fix="Try again in a few minutes.", say=f"{name} is having trouble. Try again soon.")
    return Diagnosis(**d, title="Could not check the key", mood="warn",
                     detail=f"{name} gave an answer Nova did not expect" + (f" (status {status})." if status else "."),
                     fix="Check the key and test again.", fix_url=keys_url, fix_label=f"Open {name} keys",
                     say=f"I couldn't check that {name} key. Try again.")


# ------------------------------------------------------------------------------------------ transport
def _get(url: str, headers: dict) -> tuple[int | None, str]:
    s = requests.Session()
    s.trust_env = False
    try:
        r = s.get(url, headers={**headers, "User-Agent": "curl/8.4.0", "Accept": "application/json"},
                  timeout=10, allow_redirects=False)
        return r.status_code, r.text[:MAX_LIST]
    except requests.RequestException:
        return None, ""


def _post(url: str, headers: dict, body: dict) -> tuple[int | None, str]:
    s = requests.Session()
    s.trust_env = False
    try:
        r = s.post(url, headers={**headers, "User-Agent": "curl/8.4.0"}, json=body, timeout=15, allow_redirects=False)
        return r.status_code, r.text[:20000]
    except requests.RequestException:
        return None, ""


def diagnose(vendor: str, key: str, *, probe: bool = False, get=_get, post=_post) -> Diagnosis:
    """Test one key: one free request, plus the optional 1-token probe. Never raises, never echoes the key."""
    k = (key or "").strip()
    v = VENDORS.get(vendor)
    if not k:
        return Diagnosis(vendor, BAD_KEY, False, "No key", "Paste a key first.", "Paste the key, then press Test.",
                         v.keys_url if v else "", f"Get a {display_name(vendor)} key" if v else "",
                         "Paste a key first.", "warn")
    if v is None:
        return Diagnosis(vendor, UNKNOWN, False, "Saved, not tested",
                         f"Nova has no free check for {vendor}; the key will be tried on first use.", "", note="no_check",
                         mood="warn")
    wrong = looks_wrong(vendor, k)
    status, text = get(v.url, v.headers(k))
    text = scrub(text, k, MAX_LIST)
    code = classify(status, text, vendor)
    try:
        body = json.loads(text) if code == OK and text else None
    except ValueError:
        body = None
    if code == OK and v.body_check and _credit_from_body(v.body_check, body):
        code = NO_CREDIT
    if code == OK and probe and v.probe:
        hdr = dict(v.headers(k))
        hdr["Content-Type"] = "application/json"
        pstatus, ptext = post(v.probe["url"], hdr, v.probe["json"])
        pcode = classify(pstatus, scrub(ptext, k), vendor)
        if pcode in (NO_CREDIT, REGION, BAD_KEY):     # a 404 (model renamed) is not the user's problem
            code, status = pcode, pstatus
    d = explain(vendor, code, status, wrong if code == BAD_KEY else None)
    if code == OK:
        d.models = models_from(vendor, body)
    return d


def server(url: str, key: str = "", get=_get) -> tuple[str, Diagnosis]:
    """Another server: (its address, the verdict with its models). The address may lack the /v1 it needs."""
    vendor, url, key = "openai-compatible", url.rstrip("/"), (key or "").strip()
    host = urlsplit(url).netloc
    for base in (url, url + "/v1"):
        status, text = get(base + "/models", _bearer(key) if key else {})
        text = scrub(text, key, MAX_LIST)
        code = classify(status, text, vendor)
        try:
            found = models_from(vendor, json.loads(text)) if code == OK else []
        except ValueError:
            found = []
        if found or code in (BAD_KEY, OFFLINE, REGION, NO_CREDIT):
            break
    made = lambda title, detail, fix, mood="red", ok=False: Diagnosis(       # noqa: E731
        vendor, code, ok, title, detail, fix, say=title + ".", mood=mood, status=status, models=found)
    if found:
        return base, made("Connected", f"{len(found)} models at {host}.", "", "ok", True)
    if code == BAD_KEY:
        return url, made("It wants a key" if not key else "Key not accepted", f"{host} answered, but did not accept the key."
                         if key else f"{host} answered, and asks for a key.", "Paste its API key, then press Connect.")
    if code == OFFLINE:
        return url, made("No answer", f"Nova could not reach {host}.", "Check the address, and that the server is running.", "warn")
    return url, made("No models found", f"{host} answered, but not with a list of models.",
                     "Check the address. It often ends in /v1.")


def from_exception(vendor: str, exc: BaseException) -> Diagnosis | None:
    """A provider error raised while Nova runs (SDK or HTTP), as a Diagnosis for the mascot; None when it is
    not an account problem (a bad request of Nova's own, a timeout of one call)."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    text = scrub(str(exc))
    if status is None:
        low = text.lower()
        if any(w in low for w in REGION_WORDS):
            return explain(vendor, REGION)
        if any(w in low for w in CREDIT_WORDS):
            return explain(vendor, NO_CREDIT)
        return None
    code = classify(int(status), text, vendor)
    if code in (BAD_KEY, NO_CREDIT, REGION, NO_ACCESS, RATE_LIMIT):
        return explain(vendor, code, int(status))
    return None


# ------------------------------------------------------------------------------------- sample mode
SAMPLE_WORDS = (("credit", NO_CREDIT), ("region", REGION), ("limit", RATE_LIMIT), ("bad", BAD_KEY),
                ("access", NO_ACCESS), ("offline", OFFLINE))


def sample(vendor: str, key: str) -> Diagnosis:
    """Sample mode (nothing leaves the Mac): a key with one of the words credit, region, limit, bad, access or
    offline in it shows that problem; any other key works."""
    low = (key or "").lower()
    if not low.strip():
        return diagnose(vendor, "")
    for word, code in SAMPLE_WORDS:
        if word in low:
            return explain(vendor, code, {NO_CREDIT: 429, REGION: 403, RATE_LIMIT: 429, BAD_KEY: 401,
                                          NO_ACCESS: 403}.get(code))
    return explain(vendor, OK, 200)
