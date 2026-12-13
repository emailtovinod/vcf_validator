# syntax=docker/dockerfile:1
# VKS Validator image: VMware Photon OS 5, multi-stage, slim runtime (Python + validator only).
#
# The runtime stage starts FROM scratch and receives a root filesystem that holds nothing but
# the Photon packages Python needs: no package manager, no pip, no compiler, no third-party binary.
# Build with packaging/build.sh, which pins BASE by digest and passes the labels.

ARG BASE=photon:5.0

# ---- build stage: has network access; nothing from here ships except /rootfs --------------------
FROM ${BASE} AS build
ARG PHOTON_RELEASE=5.0
# Python package index; point it at an internal mirror when pypi.org is not reachable.
ARG PIP_INDEX_URL=https://pypi.org/simple

# Optional corporate CA for a TLS-inspecting proxy: --secret id=build_ca,src=<pem bundle>.
# It is mounted for single RUN steps only and never stored in a layer.
RUN --mount=type=secret,id=build_ca,target=/etc/pki/tls/certs/ca-bundle.crt,required=false \
    tdnf install -y python3 python3-pip && \
    tdnf install -y --installroot /rootfs --releasever "${PHOTON_RELEASE}" --setopt=install_weak_deps=0 photon-release python3 python3-xml && \
    tdnf clean all --installroot /rootfs --releasever "${PHOTON_RELEASE}" && \
    rm -rf /rootfs/var/cache/tdnf /rootfs/var/log/* /rootfs/usr/share/doc /rootfs/usr/share/man /rootfs/tmp/*

WORKDIR /src
COPY requirements.lock pyproject.toml README.md ./
COPY src ./src

# 1. download the locked wheels, verified by hash, into a wheelhouse (binary wheels only);
# 2. install from the wheelhouse with the index switched off, exactly as an air-gapped rebuild would;
# 3. byte-compile, because the runtime filesystem is read-only.
RUN --mount=type=secret,id=build_ca,target=/etc/pki/tls/certs/ca-bundle.crt,required=false \
    export PIP_INDEX_URL="${PIP_INDEX_URL}" PIP_CERT=/etc/pki/tls/certs/ca-bundle.crt PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore && \
    pip3 download --require-hashes --only-binary :all: -r requirements.lock -d /wheelhouse && \
    pip3 wheel --no-deps -w /wheelhouse . && \
    pip3 install --no-cache-dir --no-index --find-links /wheelhouse --no-compile --target /rootfs/opt/vks-validator/lib \
         --require-hashes -r requirements.lock && \
    pip3 install --no-cache-dir --no-index --no-compile --no-deps --target /rootfs/opt/vks-validator/lib /wheelhouse/vks_validator-*.whl && \
    rm -rf /rootfs/opt/vks-validator/lib/bin \
           /rootfs/usr/lib/python3*/test /rootfs/usr/lib/python3*/idlelib /rootfs/usr/lib/python3*/ensurepip \
           /rootfs/usr/lib/python3*/turtledemo /rootfs/usr/lib/python3*/pydoc_data && \
    python3 -m compileall -q -j 0 /rootfs/opt/vks-validator/lib

COPY packaging/vks-validator.py /rootfs/usr/local/bin/vks-validator
COPY docs /rootfs/usr/share/doc/vks-validator
COPY examples /rootfs/usr/share/doc/vks-validator/examples

# Unprivileged account, no shell, no home; remove every setuid/setgid bit; make the tree read-only.
RUN echo 'vks:x:10001:10001:VKS Validator:/nonexistent:/sbin/nologin' >> /rootfs/etc/passwd && \
    echo 'vks:x:10001:' >> /rootfs/etc/group && \
    mkdir -p /rootfs/out /rootfs/config /rootfs/policy && chown 10001:10001 /rootfs/out && \
    chmod 0755 /rootfs/usr/local/bin/vks-validator && \
    find /rootfs -xdev -type f -perm /6000 -exec chmod a-s {} + && \
    chmod -R go-w /rootfs/opt /rootfs/usr

# ---- runtime stage ------------------------------------------------------------------------------
FROM scratch
ARG VERSION=0.1.0
ARG REVISION=unknown
ARG CREATED=unknown
ARG BASE_DIGEST=unknown
LABEL org.opencontainers.image.title="vks-validator" \
      org.opencontainers.image.description="Read-only production-promotion validation for VKS clusters on VCF. Runs air-gapped." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.base.name="photon:5.0" \
      org.opencontainers.image.base.digest="${BASE_DIGEST}"
COPY --from=build /rootfs /
ENV PATH=/usr/local/bin:/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8
USER 10001:10001
WORKDIR /out
VOLUME ["/out"]
ENTRYPOINT ["/usr/local/bin/vks-validator"]
CMD ["--help"]
