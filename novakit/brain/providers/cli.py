"""Command line for keys and models (the `nova key`, `nova keys` and `nova models` commands).

    nova key openrouter            paste a key (not shown), checked with one free request, saved in the Keychain
    nova key openrouter --no-check
    nova keys                      which providers have a key and where it comes from (never the value)
    nova models openrouter --vision --tools [--refresh] [--json]
    nova migrate-keys              copy key files into the Keychain now (files are kept)
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys

from . import canonical, catalog, keycheck, keys
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.brain import providers
from novakit.settings import Settings


def cmd_key(a) -> int:
    vendor = canonical(a.vendor)
    if vendor not in keys.KEY_ENVS:
        print(f"No key needed or unknown provider: {a.vendor}. Known: {', '.join(sorted(keys.KEY_ENVS))}")
        return 1
    hint = keys.KEY_HINTS.get(vendor)
    value = getpass.getpass(f"Paste the {keys.VENDOR_NAMES.get(vendor, vendor)} key"
                            f"{f' (from {hint})' if hint else ''}: ").strip()
    if not value:
        print("Nothing saved.")
        return 1
    if not a.no_check:
        p = (Settings().get().get("provider") or {})
        base = p.get("base_url") if canonical(p.get("name") or "") == vendor else None
        v = keycheck.check(vendor, value, base)
        if not keycheck.saves(v):
            print(keycheck.MESSAGES[v])
            if v == keycheck.REFUSED or input("Save it anyway? [y/N] ").strip().lower() != "y":
                return 1
        msg = keycheck.MESSAGES[v] if keycheck.saves(v) else "Saved in the Keychain without a check."
    else:
        msg = "Saved in the Keychain without a check."
    if not keys.save_key(vendor, value):
        print("Could not save it in the Keychain.")
        return 1
    print(msg)
    try:                                  # on the Demo model: the new key's provider takes over (Freefall)
        st = Settings()
        nxt = providers.provider_after_saving_key((st.get().get("provider") or {}).get("name"), vendor)
        if nxt:
            st.update({"provider.name": nxt}, source="key")
            print(f"Switched from the Demo model to {keys.VENDOR_NAMES.get(nxt, nxt)}.")
    except Exception:
        pass
    return 0


def cmd_keys(a) -> int:
    for vendor in sorted(keys.KEY_ENVS):
        src = keys.key_source(vendor)
        print(f"  {vendor:<18} {src or 'no key'}")
    return 0


def cmd_models(a) -> int:
    vendor = canonical(a.vendor)
    try:
        cat = catalog.load(vendor, refresh=a.refresh)
    except (catalog.CatalogError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    models = cat.filtered(vision=a.vision, tools=a.tools)
    if a.json:
        print(json.dumps(catalog.to_json(cat, models), indent=1))
        return 0
    wants = " and ".join(w for w, on in (("take images", a.vision), ("call tools", a.tools)) if on)
    print(f"{cat.vendor} models{' that ' + wants if wants else ''}: {len(models)} of {len(cat.models)} "
          f"(catalog from {cat.date}, {cat.source})")
    for m in models:
        mark = "  tested with Freefall" if m.tested else ""
        caps = ",".join(c for c, on in (("images", m.vision), ("tools", m.tools)) if on) or "-"
        print(f"  {m.id:<52} {caps:<13}{mark}")
    if not a.tools:
        print(f"Nova's brain needs tools: nova models {cat.vendor} --tools (add --vision for screen work)")
    return 0


def cmd_migrate(a) -> int:
    moved = keys.migrate_files()
    print(f"Copied {len(moved)} key(s) into the Keychain. The files are kept as the fallback.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="nova", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("key")
    k.add_argument("vendor")
    k.add_argument("--no-check", action="store_true")
    k.set_defaults(fn=cmd_key)
    sub.add_parser("keys").set_defaults(fn=cmd_keys)
    m = sub.add_parser("models")
    m.add_argument("vendor", nargs="?", default="openrouter")
    m.add_argument("--vision", action="store_true")
    m.add_argument("--tools", action="store_true")
    m.add_argument("--refresh", action="store_true")
    m.add_argument("--json", action="store_true")
    m.set_defaults(fn=cmd_models)
    sub.add_parser("migrate-keys").set_defaults(fn=cmd_migrate)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
