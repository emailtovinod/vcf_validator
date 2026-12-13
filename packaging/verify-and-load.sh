#!/usr/bin/env bash
# Verify and load the vks-validator bundle on the AIR-GAPPED side. Run it inside the unpacked bundle.
#
#   ./verify-and-load.sh
#   PUBKEY=/trusted/cosign.pub ./verify-and-load.sh               # key received through a separate channel
#   PUSH_TO=harbor.site.example/platform ./verify-and-load.sh     # also tag and push to your registry
#   ENGINE=podman ./verify-and-load.sh
#
# Needs: sha256sum, a container engine, and cosign or openssl for the signature. No network access
# is used, except the push to PUSH_TO when you ask for it.
# Steps: 1 checksums, 2 signature, 3 screening evidence, 4 load, 5 self-test (no network, read-only).
set -euo pipefail
cd "$(dirname "$0")"

ENGINE="${ENGINE:-docker}"
PUBKEY="${PUBKEY:-}"
step() { printf '\n[%s/5] %s\n' "$1" "$2"; }
die() { printf 'ERROR  %s\n' "$*" >&2; exit 1; }
warn() { printf 'WARNING  %s\n' "$*" >&2; }

command -v "$ENGINE" >/dev/null || die "$ENGINE is not installed. Set ENGINE=podman or ENGINE=nerdctl."
[ -f SHA256SUMS ] || die "SHA256SUMS not found. Run this script inside the unpacked bundle folder."
ARCHIVE="$(ls vks-validator-*.tar 2>/dev/null | head -1)"
[ -n "$ARCHIVE" ] || die "Image archive vks-validator-<version>.tar not found."

step 1 "Checksums"
sha256sum --quiet -c SHA256SUMS || die "A file does not match SHA256SUMS. The bundle is damaged or was changed; transfer it again."
listed="$(wc -l < SHA256SUMS)"
present="$(find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.sig ! -name cosign.pub | wc -l)"
[ "$listed" = "$present" ] || die "The bundle holds $present files but SHA256SUMS lists $listed. Unexpected files were added or removed."
echo "ok: $listed files match."

step 2 "Signature"
if [ ! -f SHA256SUMS.sig ]; then
  [ "${ALLOW_UNSIGNED:-0}" = 1 ] || die "The bundle is not signed. For a lab only, set ALLOW_UNSIGNED=1."
  warn "Unsigned bundle accepted because ALLOW_UNSIGNED=1."
else
  if [ -z "$PUBKEY" ]; then
    PUBKEY=cosign.pub
    warn "Using the public key from inside the bundle. That proves integrity, not origin."
    warn "Compare this fingerprint with the one the build team sent you separately:"
  fi
  [ -r "$PUBKEY" ] || die "Public key $PUBKEY is not readable."
  echo "public key fingerprint (SHA-256): $(sha256sum "$PUBKEY" | cut -d' ' -f1)"
  if command -v cosign >/dev/null; then
    cosign verify-blob --key "$PUBKEY" --signature SHA256SUMS.sig --insecure-ignore-tlog=true SHA256SUMS >/dev/null 2>&1 \
      || die "Signature verification failed (cosign). Do not load this image."
    echo "ok: signature verified with cosign (offline, no transparency log)."
  elif command -v openssl >/dev/null; then
    tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT
    base64 -d SHA256SUMS.sig > "$tmp" || die "SHA256SUMS.sig is not valid base64."
    openssl dgst -sha256 -verify "$PUBKEY" -signature "$tmp" SHA256SUMS >/dev/null 2>&1 \
      || die "Signature verification failed (openssl). Do not load this image."
    echo "ok: signature verified with openssl."
  else
    die "Neither cosign nor openssl is installed; the signature cannot be verified."
  fi
fi

step 3 "Screening evidence"
[ -f evidence/SCAN-SUMMARY.md ] || die "evidence/SCAN-SUMMARY.md is missing."
grep -E '^\|' evidence/SCAN-SUMMARY.md
result="$(cat evidence/RESULT 2>/dev/null || echo unknown)"
echo "screening result: $result"
[ "$result" = PASS ] || warn "Screening was not a clean PASS. Read evidence/SCAN-SUMMARY.md and get your security team's decision before use."

step 4 "Load image"
loaded="$("$ENGINE" load -i "$ARCHIVE" | tail -1)"
echo "$loaded"
REF="$(printf '%s\n' "$loaded" | sed -n 's/^Loaded image[^:]*: *//p')"
[ -n "$REF" ] || die "Could not read the image name from the engine output."
expected="$(sed -n 's/^image_id: //p' BUNDLE-INFO.txt)"
actual="$("$ENGINE" image inspect "$REF" --format '{{.Id}}')"
[ "$expected" = "$actual" ] || warn "Image ID is $actual, the bundle records $expected (engines can differ in how they compute it; the checksums above are authoritative)."
if [ -n "${PUSH_TO:-}" ]; then
  target="$PUSH_TO/${REF##*/}"
  "$ENGINE" tag "$REF" "$target" && "$ENGINE" push "$target" || die "Push to $target failed. Log in first: $ENGINE login ${PUSH_TO%%/*}"
  echo "pushed: $target"
fi

step 5 "Self-test (no network, read-only root, all capabilities dropped)"
"$ENGINE" run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=16m "$REF" self-test || die "Self-test failed. Keep the output and see docs/TROUBLESHOOTING.md."

printf '\nReady. Image: %s\nNext: docs/RUNBOOK.md, step 4 (configure).\n' "$REF"
