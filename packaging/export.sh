#!/usr/bin/env bash
# Create the transfer bundle on the CONNECTED side, after build.sh and scan.sh.
#
#   COSIGN_KEY=/secure/cosign.key COSIGN_PASSWORD=... packaging/export.sh
#   packaging/export.sh --unsigned          # for a lab only; verify-and-load.sh will warn
#
# Result: dist/vks-validator-<version>-bundle.tar (+ .sha256), containing
#   vks-validator-<version>.tar   image archive; load with docker, podman or nerdctl
#   SHA256SUMS, SHA256SUMS.sig    checksums of every file, and their signature
#   cosign.pub                    public key matching the signature (compare with the copy you
#                                 received through a separate channel before trusting it)
#   evidence/                     SBOMs, scan results, tool versions, screening summary
#   docs/, examples/              runbook and sample configuration
#   verify-and-load.sh            run this on the air-gapped side
#
# The signature is a plain ECDSA P-256 signature over SHA256SUMS, made with 'cosign sign-blob'
# without a transparency log, so it verifies offline with cosign or with openssl alone.
set -euo pipefail
cd "$(dirname "$0")/.."

ENGINE="${ENGINE:-docker}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/vks_validator/__init__.py)"
IMAGE="${IMAGE:-vks-validator}"
REF="$IMAGE:$VERSION"
NAME="vks-validator-$VERSION"
OUT="dist/$NAME-bundle"
UNSIGNED=0; [ "${1:-}" = "--unsigned" ] && UNSIGNED=1

log() { printf '%s  %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
die() { printf 'ERROR  %s\n' "$*" >&2; exit 1; }

"$ENGINE" image inspect "$REF" >/dev/null 2>&1 || die "Image $REF not found; run packaging/build.sh."
[ -f build/evidence/RESULT ] || die "No scan evidence; run packaging/scan.sh first."
IMAGE_ID="$("$ENGINE" image inspect "$REF" --format '{{.Id}}')"
grep -q "$IMAGE_ID" build/evidence/tool-versions.txt || die "Scan evidence belongs to a different image build; run packaging/scan.sh again."
RESULT="$(cat build/evidence/RESULT)"
case "$RESULT" in
  PASS) ;;
  INCOMPLETE) [ "${ALLOW_NOT_RUN:-0}" = 1 ] || die "Screening is incomplete (a gate did not run). Set ALLOW_NOT_RUN=1 to ship anyway; the summary in the bundle says so." ;;
  *) die "Screening result is $RESULT; a failed image is not exported." ;;
esac
if [ $UNSIGNED -eq 0 ]; then
  command -v cosign >/dev/null || die "cosign is not installed. Install it, or pass --unsigned for a lab bundle."
  [ -r "${COSIGN_KEY:-}" ] || die "Set COSIGN_KEY to the private key file (create one with: cosign generate-key-pair)."
fi

rm -rf "$OUT" "$OUT.tar" "$OUT.tar.sha256"; mkdir -p "$OUT"
log "Exporting $REF"
"$ENGINE" save -o "$OUT/$NAME.tar" "$REF"
cp -r build/evidence "$OUT/evidence"
cp build/base-image.txt "$OUT/evidence/base-image.txt"
cp -r docs "$OUT/docs"; cp -r examples "$OUT/examples"
cp packaging/verify-and-load.sh "$OUT/verify-and-load.sh"; chmod +x "$OUT/verify-and-load.sh"
printf 'image: %s\nimage_id: %s\nversion: %s\nrevision: %s\ncreated: %s\nscreening: %s\nsigned: %s\n' \
  "$REF" "$IMAGE_ID" "$VERSION" "$(git rev-parse HEAD 2>/dev/null || echo unknown)" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  "$RESULT" "$([ $UNSIGNED -eq 0 ] && echo yes || echo NO)" > "$OUT/BUNDLE-INFO.txt"

( cd "$OUT" && find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.sig ! -name cosign.pub -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )

if [ $UNSIGNED -eq 0 ]; then
  log "Signing SHA256SUMS"
  cosign sign-blob --yes --key "$COSIGN_KEY" --tlog-upload=false --output-signature "$OUT/SHA256SUMS.sig" "$OUT/SHA256SUMS" >/dev/null 2>"$OUT/.sign.log" \
    || { cat "$OUT/.sign.log" >&2; die "Signing failed."; }
  rm -f "$OUT/.sign.log"
  cosign public-key --key "$COSIGN_KEY" > "$OUT/cosign.pub"
  cosign verify-blob --key "$OUT/cosign.pub" --signature "$OUT/SHA256SUMS.sig" --insecure-ignore-tlog=true "$OUT/SHA256SUMS" >/dev/null 2>&1 \
    || die "The fresh signature does not verify; do not ship this bundle."
  log "Public key fingerprint (SHA-256): $(sha256sum "$OUT/cosign.pub" | cut -d' ' -f1)"
  log "Send that fingerprint to the receiving site through a separate channel."
else
  log "WARNING: unsigned bundle. Checksums detect corruption, not tampering."
fi

tar -C dist -cf "$OUT.tar" "$NAME-bundle"
( cd dist && sha256sum "$NAME-bundle.tar" > "$NAME-bundle.tar.sha256" )
log "Bundle: $OUT.tar ($(du -h "$OUT.tar" | cut -f1))"
log "Transfer the .tar and the .tar.sha256, then on the air-gapped side:"
log "  sha256sum -c $NAME-bundle.tar.sha256 && tar -xf $NAME-bundle.tar && cd $NAME-bundle && ./verify-and-load.sh"
