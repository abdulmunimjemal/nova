#!/bin/bash
# Nova's local code-signing identity, so macOS keeps Nova's permissions across rebuilds.
#
#   scripts/signing.sh ensure      create the identity once, if it is missing (no password or dialog)
#   scripts/signing.sh identity    print the identity's SHA-1 to sign with; exit 1 when there is none
#   scripts/signing.sh sign PATH [ENTITLEMENTS]   sign PATH (an app bundle or a file) with it; exit 1 when there is none
#   scripts/signing.sh status      one line: the identity, or how to create it
#
# Why: an ad hoc signature (codesign -s -) makes macOS (TCC) tie Accessibility, Screen Recording and the
# microphone to the exact code hash, so every rebuild of Nova.app silently loses them. Signed with a
# certificate, the designated requirement becomes
#   identifier "local.nova.assistant" and certificate leaf = H"<this certificate's SHA-1>"
# which stays the same from build to build, so the permissions survive.
#
# What it makes: a self-signed code-signing certificate named "Nova Local Signing" (RSA 2048, 20 years),
# kept in its own keychain, $NOVA_SIGNING_DIR/nova-signing.keychain-db (default ~/.config/nova/signing),
# with a random password in keychain-password next to it (mode 600). Measured on macOS 26 (2026-12-16):
# - codesign signs with an untrusted self-signed identity (find-identity shows CSSMERR_TP_NOT_TRUSTED),
#   so no trust settings are needed (security add-trusted-cert, which asks for a password in a dialog);
# - codesign finds an identity only in a keychain on the user's search list (--keychain alone is not
#   enough), so `sign` adds this keychain to the list for the one codesign call and then puts the list
#   back exactly as it was (a locked keychain left on the list could make other apps ask to unlock it);
# - the key's partition list is set with the keychain's own password (set-key-partition-list), so
#   codesign uses the key without the "codesign wants to sign using key" dialog.
# Its own keychain, not the login keychain: setting the partition list in the login keychain needs the
# login password, and without it the first codesign shows that dialog. Nothing here uses sudo.
#
# The certificate is only good on this Mac. For other Macs, ship a Developer ID signed and notarized app.
set -euo pipefail

NAME="${NOVA_SIGNING_NAME:-Nova Local Signing}"
DIR="${NOVA_SIGNING_DIR:-$HOME/.config/nova/signing}"
KC="$DIR/nova-signing.keychain-db"
PWF="$DIR/keychain-password"
OPENSSL=/usr/bin/openssl     # LibreSSL: its .p12 files import with `security` (OpenSSL 3's need -legacy)

err() { printf 'signing: %s\n' "$*" >&2; }

# The user's keychain search list, one path per line.
search_list() {
  security list-keychains -d user | sed -e 's/^[[:space:]]*"//' -e 's/"[[:space:]]*$//'
}

# Put the search list back to the paths in "$1" (newline separated).
set_search_list() {
  local IFS=$'\n'
  # shellcheck disable=SC2086
  security list-keychains -d user -s $1
}

unlock() {
  [ -f "$KC" ] && [ -f "$PWF" ] || return 1
  security unlock-keychain -p "$(cat "$PWF")" "$KC" 2>/dev/null
}

DEVID_PREFIX="Developer ID Application:"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ENTITLEMENTS="$HERE/launcher/Nova.entitlements"

# Listing the identity does not need the keychain unlocked (and never shows a dialog). A Developer ID
# Application identity (Apple-issued, import-developer-id) wins over the self-signed local one.
identity() {
  [ -f "$KC" ] || return 1
  local list id
  list="$(security find-identity -p codesigning "$KC" 2>/dev/null)"
  id="$(printf '%s\n' "$list" | awk -v name="\"$DEVID_PREFIX" 'index($0, name) && $2 ~ /^[0-9A-F]{40}$/ { print $2; exit }')"
  [ -n "$id" ] || id="$(printf '%s\n' "$list" \
        | awk -v name="\"$NAME\"" 'index($0, name) && $2 ~ /^[0-9A-F]{40}$/ { print $2; exit }')"
  [ -n "$id" ] || return 1
  printf '%s\n' "$id"
}

# "developer-id" when the identity in use is Apple's Developer ID, else "local".
kind() {
  local id
  id="$(identity)" || return 1
  if security find-identity -p codesigning "$KC" 2>/dev/null | grep "$id" | grep -q "\"$DEVID_PREFIX"; then
    echo developer-id
  else
    echo local
  fi
}

# Make Nova's own keychain (random password kept in $PWF, never on the search list) if it is missing,
# and leave it unlocked.
make_keychain() {
  umask 077
  mkdir -p "$DIR"
  chmod 700 "$DIR"
  if [ -f "$KC" ]; then
    unlock || { err "cannot unlock $KC with $PWF"; return 1; }
    return 0
  fi
  local kcpass before
  kcpass="$("$OPENSSL" rand -hex 24)"
  printf '%s' "$kcpass" > "$PWF"
  chmod 600 "$PWF"
  before="$(search_list)"
  [ -n "$before" ] || { err "cannot read the keychain search list"; return 1; }
  security create-keychain -p "$kcpass" "$KC"     # this also adds it to the search list...
  set_search_list "$before"                       # ...which is put back at once
  security set-keychain-settings "$KC"            # no automatic lock while unlocked
  security unlock-keychain -p "$kcpass" "$KC"
}

# Import an Apple Developer ID Application certificate and its private key (made with openssl, so no
# Keychain dialog), plus Apple's Developer ID G2 intermediate, into Nova's keychain.
import_developer_id() {
  local key="${1:-}" cer="${2:-}" inter="${3:-}"
  [ -f "$key" ] && [ -f "$cer" ] || { err "import-developer-id KEY.pem CERT.cer [INTERMEDIATE.cer]"; return 2; }
  make_keychain || return 1
  TMPD="$(mktemp -d "${TMPDIR:-/tmp}/nova-signing.XXXXXX")"
  trap 'rm -rf "$TMPD"' EXIT
  local p12pass
  p12pass="$("$OPENSSL" rand -hex 16)"
  "$OPENSSL" x509 -inform der -in "$cer" -out "$TMPD/cert.pem" 2>/dev/null || cp "$cer" "$TMPD/cert.pem"
  "$OPENSSL" pkcs12 -export -name "Nova Developer ID" -inkey "$key" -in "$TMPD/cert.pem" \
    -out "$TMPD/id.p12" -passout "pass:$p12pass"
  security import "$TMPD/id.p12" -k "$KC" -P "$p12pass" -T /usr/bin/codesign >/dev/null
  if [ -n "$inter" ]; then
    security import "$inter" -k "$KC" >/dev/null 2>&1 || true
    # Apple's public intermediate also goes in the login keychain, as Xcode does: codesign builds the
    # chain from the keychains it already knows, and a keychain just added to the search list is seen
    # only seconds later (errSecInternalComponent). A certificate only, no key; no dialog.
    security import "$inter" -k "$HOME/Library/Keychains/login.keychain-db" >/dev/null 2>&1 || true
  fi
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$(cat "$PWF")" "$KC" >/dev/null 2>&1
  [ "$(kind)" = developer-id ] || { err "imported, but no \"$DEVID_PREFIX\" identity is usable in $KC"; return 1; }
  echo "Developer ID ready: $(identity) (keychain $KC)"
}

ensure() {
  local id
  if id="$(identity)"; then
    echo "\"$NAME\" is ready: $id"
    return 0
  fi
  if [ -e "$KC" ]; then             # never replace a keychain that may hold the identity macOS trusts
    err "$KC exists but has no \"$NAME\" identity; move it aside yourself, then run ensure again"
    return 1
  fi
  command -v security >/dev/null && [ -x "$OPENSSL" ] || { err "needs /usr/bin/security and $OPENSSL"; return 1; }
  umask 077
  mkdir -p "$DIR"
  chmod 700 "$DIR"
  TMPD="$(mktemp -d "${TMPDIR:-/tmp}/nova-signing.XXXXXX")"
  trap 'rm -rf "$TMPD"' EXIT
  local tmp="$TMPD"
  cat > "$tmp/cert.cnf" <<CNF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
CNF
  "$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 7300 -config "$tmp/cert.cnf" \
    -keyout "$tmp/key.pem" -out "$tmp/cert.pem" 2>/dev/null
  local p12pass kcpass
  p12pass="$("$OPENSSL" rand -hex 16)"
  kcpass="$("$OPENSSL" rand -hex 24)"
  "$OPENSSL" pkcs12 -export -name "$NAME" -inkey "$tmp/key.pem" -in "$tmp/cert.pem" \
    -out "$tmp/id.p12" -passout "pass:$p12pass"
  printf '%s' "$kcpass" > "$PWF"
  chmod 600 "$PWF"

  local before
  before="$(search_list)"
  [ -n "$before" ] || { err "cannot read the keychain search list"; return 1; }
  security create-keychain -p "$kcpass" "$KC"     # this also adds it to the search list...
  set_search_list "$before"                       # ...which is put back at once
  security set-keychain-settings "$KC"            # no automatic lock while unlocked
  security unlock-keychain -p "$kcpass" "$KC"
  security import "$tmp/id.p12" -k "$KC" -P "$p12pass" -T /usr/bin/codesign >/dev/null
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$kcpass" "$KC" >/dev/null 2>&1
  cp "$tmp/cert.pem" "$DIR/nova-local-signing.pem"   # the public certificate, for reference
  chmod 644 "$DIR/nova-local-signing.pem"
  if ! id="$(identity)"; then
    err "made the keychain but cannot find \"$NAME\" in it"
    return 1
  fi
  echo "Created \"$NAME\": $id (keychain $KC)"
}

sign() {
  local target="${1:-}" entitlements="${2:-$ENTITLEMENTS}"
  [ -n "$target" ] && [ -e "$target" ] || { err "sign: no such path: ${target:-<none>}"; return 2; }
  local id
  id="$(identity)" || { err "no \"$NAME\" identity (run: scripts/signing.sh ensure)"; return 1; }
  # codesign on a locked keychain would show an unlock dialog, so unlock it here first or stop.
  unlock || { err "cannot unlock $KC with $PWF; not signing (no dialog shown)"; return 1; }
  local rc=0
  BEFORE="$(search_list)"
  [ -n "$BEFORE" ] || { err "cannot read the keychain search list"; return 1; }
  if ! printf '%s\n' "$BEFORE" | grep -Fxq "$KC"; then
    trap 'set_search_list "$BEFORE"' EXIT
    trap 'exit 130' INT TERM
    set_search_list "$BEFORE"$'\n'"$KC"
    # The keychain daemon takes the new list a moment later; a codesign started before that cannot build
    # the Developer ID chain (errSecInternalComponent). Read it back until the keychain is on it.
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      search_list | grep -Fxq "$KC" && break
      sleep 0.2
    done
  fi
  if [ "$(kind)" = developer-id ]; then
    # Apple's identity: hardened runtime and a secure timestamp, as notarization requires.
    codesign --force --options runtime --timestamp --entitlements "$entitlements" -s "$id" "$target" || rc=$?
  else
    codesign --force --timestamp=none -s "$id" "$target" || rc=$?
  fi
  return "$rc"                                    # the EXIT trap puts the search list back
}

case "${1:-}" in
  ensure)   ensure ;;
  identity) identity ;;
  kind)     kind ;;
  import-developer-id) import_developer_id "${2:-}" "${3:-}" "${4:-}" ;;
  sign)     sign "${2:-}" "${3:-}" ;;
  status)   if id="$(identity)"; then echo "$(kind): $id"; else echo "no \"$NAME\" identity; create it with: scripts/signing.sh ensure"; fi ;;
  -h|--help|"") sed -n '2,7p' "$0"; [ -n "${1:-}" ] ;;
  *)        err "unknown command: $1 (ensure | identity | kind | import-developer-id KEY CERT [CA] | sign PATH | status)"; exit 2 ;;
esac
