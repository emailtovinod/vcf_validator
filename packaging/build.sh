#!/usr/bin/env bash
# Build the vks-validator image on the CONNECTED side.
#
#   packaging/build.sh                     # builds vks-validator:<version>
#   IMAGE=registry.example/vks/vks-validator packaging/build.sh
#   BUILD_CA=/path/to/proxy-ca-bundle.pem packaging/build.sh     # behind a TLS-inspecting proxy
#   ENGINE=podman packaging/build.sh
#
# The base image is resolved to a digest first, so the build is pinned and the digest is recorded
# in the image labels and in build/base-image.txt for the evidence bundle.
set -euo pipefail
cd "$(dirname "$0")/.."

ENGINE="${ENGINE:-docker}"
BASE_TAG="${BASE_TAG:-photon:5.0}"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/vks_validator/__init__.py)"
IMAGE="${IMAGE:-vks-validator}"
REVISION="$(git rev-parse --short=12 HEAD 2>/dev/null || echo unknown)"
CREATED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

log() { printf '%s  %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
die() { printf 'ERROR  %s\n' "$*" >&2; exit 1; }

command -v "$ENGINE" >/dev/null || die "$ENGINE is not installed. Set ENGINE=podman or install Docker."
[ -n "$VERSION" ] || die "Cannot read the version from src/vks_validator/__init__.py."

log "Resolving $BASE_TAG to a digest"
"$ENGINE" pull -q "$BASE_TAG" >/dev/null || die "Cannot pull $BASE_TAG. Check registry access from this host."
BASE_REF="$("$ENGINE" image inspect "$BASE_TAG" --format '{{index .RepoDigests 0}}')"
[ -n "$BASE_REF" ] || die "No repository digest for $BASE_TAG."
BASE_DIGEST="${BASE_REF##*@}"
mkdir -p build
printf '%s\n' "$BASE_REF" > build/base-image.txt

args=(
  --file Containerfile
  --build-arg "BASE=$BASE_REF"
  --build-arg "VERSION=$VERSION" --build-arg "REVISION=$REVISION"
  --build-arg "CREATED=$CREATED" --build-arg "BASE_DIGEST=$BASE_DIGEST"
  --tag "$IMAGE:$VERSION"
)
# Proxy settings of this shell are passed to the build steps only; they are not stored in the image.
for var in HTTPS_PROXY https_proxy HTTP_PROXY http_proxy NO_PROXY no_proxy; do
  [ -n "${!var:-}" ] && args+=(--build-arg "$var=${!var}")
done
# A proxy on localhost is only reachable from the build with host networking.
case "${HTTPS_PROXY:-${https_proxy:-}}" in *127.0.0.1*|*localhost*) args+=(--network host) ;; esac
[ -n "${PIP_INDEX_URL:-}" ] && args+=(--build-arg "PIP_INDEX_URL=$PIP_INDEX_URL")
if [ -n "${BUILD_CA:-}" ]; then
  [ -r "$BUILD_CA" ] || die "BUILD_CA=$BUILD_CA is not readable."
  args+=(--secret "id=build_ca,src=$BUILD_CA")
fi

log "Building $IMAGE:$VERSION (base $BASE_DIGEST, revision $REVISION)"
DOCKER_BUILDKIT=1 "$ENGINE" build "${args[@]}" .

log "Smoke test: self-test with the hardened run flags and no network"
"$ENGINE" run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=16m "$IMAGE:$VERSION" self-test

log "Built $IMAGE:$VERSION"
log "Next: packaging/scan.sh, then packaging/export.sh"
