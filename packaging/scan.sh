#!/usr/bin/env bash
# Security screening gate for the vks-validator image. Run on the CONNECTED side after build.sh.
#
#   packaging/scan.sh                 # scans vks-validator:<version>
#   IMAGE=registry.example/vks/vks-validator packaging/scan.sh
#
# Gates (the script exits non-zero when any gate fails or could not run):
#   1 hadolint   Containerfile lint, threshold: warning
#   2 sbom       CycloneDX and SPDX SBOM of the image (syft)
#   3 vulns      no Critical or High CVE (grype and/or trivy; at least one must complete)
#   4 dockle     CIS Docker image benchmark, threshold: warn
#   5 secrets    no secret in the image or in the source tree (trivy)
#   6 licences   licence inventory from the SBOM (informational; review evidence/licenses.csv)
#
# Tools are taken from PATH: hadolint, syft, grype, trivy, dockle. A missing tool fails its gate;
# set ALLOW_NOT_RUN=1 to continue anyway (the summary then says NOT RUN, never PASS).
# Everything written to build/evidence/ is shipped in the bundle by export.sh.
set -uo pipefail
cd "$(dirname "$0")/.."

ENGINE="${ENGINE:-docker}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/vks_validator/__init__.py)"
IMAGE="${IMAGE:-vks-validator}"
REF="$IMAGE:$VERSION"
EVIDENCE="build/evidence"
ARCHIVE="build/image-scan.tar"
FAIL_ON="${FAIL_ON:-high}"                # grype: fail on this severity or higher
TRIVY_SEVERITY="${TRIVY_SEVERITY:-CRITICAL,HIGH}"
IGNORE_UNFIXED="${IGNORE_UNFIXED:-0}"     # 1 = do not fail on CVEs that have no fix yet (record the decision)

log() { printf '%s  %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

declare -A RESULT DETAIL
gate() { RESULT[$1]="$2"; DETAIL[$1]="$3"; log "gate $1: $2 - $3"; }

rm -rf "$EVIDENCE"; mkdir -p "$EVIDENCE"
"$ENGINE" image inspect "$REF" >/dev/null 2>&1 || { echo "ERROR  image $REF not found; run packaging/build.sh first." >&2; exit 2; }
IMAGE_ID="$("$ENGINE" image inspect "$REF" --format '{{.Id}}')"
log "Scanning $REF ($IMAGE_ID)"
"$ENGINE" save -o "$ARCHIVE" "$REF" || { echo "ERROR  cannot export $REF" >&2; exit 2; }

{
  echo "image: $REF"; echo "image_id: $IMAGE_ID"; echo "scanned: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "base: $(cat build/base-image.txt 2>/dev/null || echo unknown)"
  for tool in hadolint syft grype trivy dockle; do
    if have "$tool"; then echo "$tool: $( ("$tool" --version 2>/dev/null || "$tool" version 2>/dev/null) | head -1)"; else echo "$tool: not installed"; fi
  done
} > "$EVIDENCE/tool-versions.txt"

# 1 hadolint ------------------------------------------------------------------------------------
if have hadolint; then
  if hadolint --no-color --failure-threshold warning Containerfile > "$EVIDENCE/hadolint.txt" 2>&1; then
    gate hadolint PASS "no finding at warning or above"
  else gate hadolint FAIL "see evidence/hadolint.txt"; fi
else gate hadolint "NOT RUN" "hadolint is not installed"; fi

# 2 sbom ----------------------------------------------------------------------------------------
if have syft; then
  if syft scan "docker-archive:$ARCHIVE" -q -o "cyclonedx-json=$EVIDENCE/sbom.cdx.json" -o "spdx-json=$EVIDENCE/sbom.spdx.json" 2> "$EVIDENCE/syft.log"; then
    count="$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1])).get("components", [])))' "$EVIDENCE/sbom.cdx.json")"
    gate sbom PASS "$count components in sbom.cdx.json"
  else gate sbom FAIL "syft failed; see evidence/syft.log"; fi
else gate sbom "NOT RUN" "syft is not installed"; fi

# 3 vulnerabilities -----------------------------------------------------------------------------
ran=0; bad=0; notes=""
if have grype; then
  target="docker-archive:$ARCHIVE"; [ -s "$EVIDENCE/sbom.cdx.json" ] && target="sbom:$EVIDENCE/sbom.cdx.json"
  extra=(); [ "$IGNORE_UNFIXED" = 1 ] && extra+=(--only-fixed)
  grype "$target" -o json --file "$EVIDENCE/grype.json" --fail-on "$FAIL_ON" "${extra[@]}" 2> "$EVIDENCE/grype.log"; rc=$?
  if [ -s "$EVIDENCE/grype.json" ]; then
    ran=1
    summary="$(python3 - "$EVIDENCE/grype.json" <<'PY'
import collections, json, sys
doc = json.load(open(sys.argv[1]))
c = collections.Counter(m["vulnerability"]["severity"] for m in doc.get("matches", []))
print(", ".join(f"{k} {c[k]}" for k in ("Critical", "High", "Medium", "Low", "Negligible", "Unknown") if c[k]) or "no match")
PY
)"
    notes+="grype: $summary (db $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("descriptor",{}).get("db",{}).get("status",{}).get("built","unknown"))' "$EVIDENCE/grype.json" 2>/dev/null)). "
    [ $rc -ne 0 ] && bad=1
  else notes+="grype: NOT RUN ($(grep -i "error\|fail" "$EVIDENCE/grype.log" | tail -1 | sed "s/\x1b\[[0-9;]*m//g" | cut -c1-160)). "; fi
fi
if have trivy; then
  extra=(); [ "$IGNORE_UNFIXED" = 1 ] && extra+=(--ignore-unfixed)
  trivy image --input "$ARCHIVE" --scanners vuln --severity "$TRIVY_SEVERITY" --exit-code 1 --quiet \
        --format json --output "$EVIDENCE/trivy-vuln.json" "${extra[@]}" 2> "$EVIDENCE/trivy-vuln.log"; rc=$?
  if [ -s "$EVIDENCE/trivy-vuln.json" ]; then
    ran=1
    summary="$(python3 - "$EVIDENCE/trivy-vuln.json" <<'PY'
import collections, json, sys
doc = json.load(open(sys.argv[1]))
c = collections.Counter(v["Severity"] for r in doc.get("Results") or [] for v in r.get("Vulnerabilities") or [])
family = (doc.get("Metadata", {}).get("OS") or {}).get("Family") or "none"
print(family + "|" + (", ".join(f"{k.title()} {c[k]}" for k in ("CRITICAL", "HIGH") if c[k]) or "no Critical or High"))
PY
)"
    if [ "${summary%%|*}" = "none" ]; then
      notes+="trivy: NOT VALID (operating system not recognised, OS packages were not checked). "; bad=1
    else notes+="trivy: ${summary#*|} on ${summary%%|*}. "; fi
    [ $rc -ne 0 ] && bad=1
  else notes+="trivy: NOT RUN ($(tail -1 "$EVIDENCE/trivy-vuln.log" | cut -c1-160)). "; fi
fi
if [ $ran -eq 0 ]; then gate vulns "NOT RUN" "${notes:-neither grype nor trivy is installed}"
elif [ $bad -eq 1 ]; then gate vulns FAIL "$notes"
else gate vulns PASS "$notes"; fi

# 4 dockle --------------------------------------------------------------------------------------
if have dockle; then
  dockle --input "$ARCHIVE" --exit-code 1 --exit-level warn --format json --output "$EVIDENCE/dockle.json" > "$EVIDENCE/dockle.log" 2>&1; rc=$?
  if [ -s "$EVIDENCE/dockle.json" ]; then
    summary="$(python3 -c 'import json,sys; s=json.load(open(sys.argv[1]))["summary"]; print(", ".join(f"{k} {v}" for k, v in s.items()))' "$EVIDENCE/dockle.json")"
    if [ $rc -eq 0 ]; then gate dockle PASS "$summary"; else gate dockle FAIL "$summary; see evidence/dockle.json"; fi
  else gate dockle "NOT RUN" "$(tail -1 "$EVIDENCE/dockle.log" | cut -c1-160)"; fi
else gate dockle "NOT RUN" "dockle is not installed"; fi

# 5 secrets -------------------------------------------------------------------------------------
if have trivy; then
  trivy image --input "$ARCHIVE" --scanners secret --exit-code 1 --quiet --format json --output "$EVIDENCE/trivy-secret-image.json" 2> "$EVIDENCE/trivy-secret.log"; rc1=$?
  trivy fs --scanners secret --exit-code 1 --quiet --skip-dirs build --skip-dirs dist --format json --output "$EVIDENCE/trivy-secret-source.json" . 2>> "$EVIDENCE/trivy-secret.log"; rc2=$?
  if [ ! -s "$EVIDENCE/trivy-secret-image.json" ] || [ ! -s "$EVIDENCE/trivy-secret-source.json" ]; then
    gate secrets "NOT RUN" "$(tail -1 "$EVIDENCE/trivy-secret.log" | cut -c1-160)"
  elif [ $rc1 -eq 0 ] && [ $rc2 -eq 0 ]; then gate secrets PASS "no secret in the image or the source tree"
  else gate secrets FAIL "see evidence/trivy-secret-*.json"; fi
else gate secrets "NOT RUN" "trivy is not installed"; fi

# 6 licences ------------------------------------------------------------------------------------
if [ -s "$EVIDENCE/sbom.cdx.json" ]; then
  summary="$(python3 - "$EVIDENCE/sbom.cdx.json" "$EVIDENCE/licenses.csv" <<'PY'
import collections, csv, json, sys
doc = json.load(open(sys.argv[1]))
rows, seen, tally = [], set(), collections.Counter()
for c in doc.get("components", []):
    if c.get("type") not in ("library", "application", "operating-system"):
        continue
    names = []
    for entry in c.get("licenses", []):
        lic = entry.get("license", {})
        names.append(entry.get("expression") or lic.get("id") or lic.get("name") or "")
    key = (c.get("name"), c.get("version"))
    if key in seen:
        continue
    seen.add(key)
    text = " AND ".join(sorted({n for n in names if n})) or "UNKNOWN"
    tally[text] += 1
    rows.append((c.get("name"), c.get("version", ""), c.get("purl", "").split(":")[1].split("/")[0] if c.get("purl") else c.get("type"), text))
with open(sys.argv[2], "w", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(("component", "version", "ecosystem", "licences"))
    writer.writerows(sorted(rows))
print(f"{len(rows)} components, {tally['UNKNOWN']} without a declared licence")
PY
)"
  gate licences INFO "$summary; review evidence/licenses.csv"
else gate licences "NOT RUN" "no SBOM"; fi

rm -f "$ARCHIVE"

# summary ---------------------------------------------------------------------------------------
overall=PASS
{
  echo "# Security screening summary"; echo
  echo "Image \`$REF\` (\`$IMAGE_ID\`), scanned $(date -u +%Y-%m-%dT%H:%M:%SZ)."
  echo "A clean result is true for the vulnerability data of this date only; rebuild and rescan on your patch cadence."; echo
  echo "| Gate | Result | Detail |"; echo "|---|---|---|"
  for name in hadolint sbom vulns dockle secrets licences; do echo "| $name | ${RESULT[$name]} | ${DETAIL[$name]} |"; done
} > "$EVIDENCE/SCAN-SUMMARY.md"
for name in hadolint sbom vulns dockle secrets licences; do
  case "${RESULT[$name]}" in
    FAIL) overall=FAIL ;;
    "NOT RUN") [ "$overall" = PASS ] && overall="INCOMPLETE" ;;
  esac
done
printf '\nOverall: **%s**\n' "$overall" >> "$EVIDENCE/SCAN-SUMMARY.md"
echo "$overall" > "$EVIDENCE/RESULT"
echo; cat "$EVIDENCE/SCAN-SUMMARY.md"; echo
case "$overall" in
  PASS) exit 0 ;;
  INCOMPLETE) [ "${ALLOW_NOT_RUN:-0}" = 1 ] && exit 0; echo "ERROR  at least one gate did not run. Install the tool, or set ALLOW_NOT_RUN=1 and record why." >&2; exit 3 ;;
  *) echo "ERROR  the screening gate failed. Fix the findings (usually: rebuild on a newer base, bump requirements.lock) and scan again." >&2; exit 1 ;;
esac
