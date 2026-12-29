"""Whether a field holds a secret, from what the field says about itself: no field names.

Three structural signals, none of them words a person or a page picked:
- the field is a secure text field (the accessibility role AXSecureTextField, or the app's own `secure` flag);
- a web field's input type is password;
- a web field's autocomplete attribute carries one of the standard tokens the HTML spec defines for credentials,
  one-time codes and payment cards (current-password, new-password, one-time-code, cc-number ...). That is a web
  standard, not a word list: a page declares what the field is for, in any language.

Nothing here reads a label, a placeholder or a title.
"""
from __future__ import annotations

import re

# The HTML autocomplete tokens (WHATWG, "autofill field names") that name a secret: passwords, one-time codes and the
# payment card details.
SECRET_AUTOCOMPLETE = frozenset({
    "current-password", "new-password", "one-time-code",
    "cc-name", "cc-given-name", "cc-additional-name", "cc-family-name", "cc-number", "cc-exp", "cc-exp-month",
    "cc-exp-year", "cc-csc", "cc-type",
})


def secret_autocomplete(value) -> bool:
    """The autocomplete attribute value has a token of SECRET_AUTOCOMPLETE ("section-pay billing cc-number")."""
    return bool(SECRET_AUTOCOMPLETE & set(str(value or "").lower().split()))


def js_pattern() -> str:
    """The same tokens as a JavaScript regular expression body, for the page scripts (webpage.py)."""
    return "|".join(re.escape(t) for t in sorted(SECRET_AUTOCOMPLETE))


def holds_secret(el: dict | None) -> bool:
    """The element is a secret field by its own structure: secure flag, secure role or subrole, input type password,
    or a secret autocomplete token."""
    if not isinstance(el, dict) or not el:
        return False
    if el.get("secure"):
        return True
    if "secure" in f"{el.get('role') or ''} {el.get('subrole') or ''}".lower():
        return True
    return str(el.get("input_type") or "").lower() == "password" or secret_autocomplete(el.get("autocomplete"))
