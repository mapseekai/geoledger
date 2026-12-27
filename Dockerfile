# syntax=docker/dockerfile:1
# Both services share musl; retain APK inventories for native dependency scans.
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS alpine-packages
COPY scripts/alpine-packages.sh /packages/install.sh
RUN --mount=type=tmpfs,target=/keys sh /packages/install.sh prepare

FROM rust:1.100-alpine3.24@sha256:8d0e82abfdf9a38071e07cabc5afba4ddbe077631a80e4e742a760c38beadc33 AS server-build
COPY --from=alpine-packages /packages /packages
RUN sh /packages/install.sh install build-base cmake pkgconf openssl-dev protobuf-dev protobuf libspatialite 'brotli-libs>=1.2.1-r0'
# Dynamic CRT is required for SpatiaLite extension loading.
ENV CARGO_BUILD_JOBS=2 RUSTFLAGS="-C target-feature=-crt-static" GL_SPATIALITE_EXTENSION=/usr/lib/mod_spatialite.so.8
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates ./crates
COPY vendor ./vendor
COPY sdk/rust ./sdk/rust
COPY proto ./proto
RUN cargo build --release --locked --bins
RUN mkdir -p /src/build-evidence && \
    cargo build --release --locked --offline --bins --message-format=json > /src/build-evidence/cargo-artifacts.jsonl && \
    rustc -vV > /src/build-evidence/rustc.txt && \
    rm -rf /usr/local/cargo/registry /usr/local/cargo/git
# Node 22.23.4 backports CVE-2026-111497; its bundled Brotli still reports 1.1.0.
FROM node:22.23.4-alpine3.24@sha256:fe4f6d74e20370acb04ad889077d14d0f64a9c8ea6a42bc60cddf1e844699914 AS node-runtime
RUN node -e 'require("node:assert/strict").equal(process.versions.node, "22.23.4")'
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS toolchain
RUN apk upgrade --no-cache && apk add --no-cache ca-certificates libstdc++
COPY --from=node-runtime /usr/local/bin/node /nodejs/bin/node
SHELL ["/bin/sh", "-ec"]
ENV PATH=/opt/pnpm:/nodejs/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# Keep pnpm's JavaScript support packages and its native dependency inventory.
ARG TARGETARCH
ADD --checksum=sha256:2824a6f869598d8b1eb81bf41d99718bd12d8e4497970262832c502bfbc7b5f6 https://registry.npmjs.org/pnpm/-/pnpm-12.28.0.tgz /tmp/pnpm-pnpm.tgz
ADD --checksum=sha256:4e2542270946f62e0cdc5208389d61df39e24abf363fdbde7af5d7d1e9678aed https://registry.npmjs.org/@pnpm/exe.linux-x64-musl/-/exe.linux-x64-musl-12.28.0.tgz /tmp/pnpm-amd64.tgz
ADD --checksum=sha256:bb65b4e4279267772ca9f8db50abdd1d552fa1c47c85ec5b1864538d9f2ab0f7 https://registry.npmjs.org/@pnpm/exe.linux-arm64-musl/-/exe.linux-arm64-musl-12.28.0.tgz /tmp/pnpm-arm64.tgz
ADD --checksum=sha256:2c555d5c83c4ab1b2a3c01105710ca85422f433b9e6aa0c65a85cae8b2c39716 https://raw.githubusercontent.com/pnpm/pnpm/cb96b2d49cf10cef666a7b0e83b28ee8d2a82889/Cargo.lock /opt/pnpm/Cargo.lock
COPY .security/node-build.lock.json scripts/verify-node-build.cjs /opt/build-policy/
RUN case "$TARGETARCH" in amd64|arm64) ;; *) exit 1 ;; esac && \
    mkdir -p /opt/pnpm && \
    tar -xzf /tmp/pnpm-pnpm.tgz -C /opt/pnpm --strip-components=1 && \
    tar -xOzf "/tmp/pnpm-$TARGETARCH.tgz" package/pnpm > /opt/pnpm/pnpm && \
    chmod +x /opt/pnpm/pnpm && \
    rm /tmp/pnpm-*.tgz && \
    node /opt/build-policy/verify-node-build.cjs
FROM scratch AS compiler-archives
FROM toolchain AS console-build
# Keep the native TypeScript source/version, but rebuild its embedded Go runtime.
# Compiler tools and their full inventories remain in this separately audited stage.
COPY .security/typescript-build.lock.json .security/typescript-go.mod .security/typescript-go.sum scripts/rebuild-typescript.cjs /opt/build-policy/
RUN --mount=from=compiler-archives,target=/run/compiler-archives,ro \
    node /opt/build-policy/rebuild-typescript.cjs build
WORKDIR /app
COPY sdk/ts ./sdk/ts
COPY web ./web
ENV NEXT_TELEMETRY_DISABLED=1 PNPM_CONFIG_VERIFY_DEPS_BEFORE_RUN=error PNPM_CONFIG_IGNORE_SCRIPTS=true PNPM_CONFIG_NODE_LINKER=hoisted
# Build-stage inventories remain available to the gate; only /output enters runtime.
# Lifecycle scripts stay disabled; the verified compiler replaces the shipped binary.
# proxy_ca is optional for ordinary builds and supplies managed-cloud CA trust.
RUN --mount=type=secret,id=proxy_ca \
    if [ -f /run/secrets/proxy_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca; fi; \
    pnpm --dir sdk/ts install --frozen-lockfile --ignore-scripts --config.node-linker=hoisted && \
    node /opt/build-policy/rebuild-typescript.cjs install /app/sdk/ts && \
    pnpm --dir sdk/ts run build && \
    pnpm --dir web install --frozen-lockfile --ignore-scripts --config.node-linker=hoisted && \
    node /opt/build-policy/rebuild-typescript.cjs install /app/web && \
    pnpm --dir web run build && \
    mkdir /output && \
    cp -a web/.next/standalone/. /output/ && \
    mv web/.next/static /output/web/.next/static && \
    cp -a web/public /output/web/public

# One complete build inventory is scanned before the runtime is assembled.
FROM server-build AS build
COPY --from=console-build /opt /opt
COPY --from=console-build /app /app
COPY --from=console-build /output /output
# A standalone lock avoids scanner workspace-resolution gaps in build images.
COPY Cargo.lock /usr/share/geoledger/Cargo.lock
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS runtime
RUN --mount=from=build,source=/packages,target=/packages \
    sh /packages/install.sh install ca-certificates libssl3 libcrypto3 libgcc libstdc++ libspatialite tini 'brotli-libs>=1.2.1-r0' && \
    addgroup -g 10001 geoledger && adduser -D -u 10001 -G geoledger geoledger && \
    mkdir /data && chown 10001:10001 /data
COPY --from=node-runtime /usr/local/bin/node /nodejs/bin/node
COPY --from=build /src/target/release/geoledger-server /src/target/release/gl /usr/local/bin/
COPY --from=build --chown=10001:10001 /output /app
COPY Cargo.lock /usr/share/geoledger/Cargo.lock
COPY vendor/rstar-0.12.2/LICENSE-* /usr/share/licenses/geoledger/rstar/
COPY vendor/geo-types-0.7.20/LICENSE-* /usr/share/licenses/geoledger/geo-types/
COPY deploy/container.cjs /app/container.cjs
WORKDIR /app
USER 10001:10001
VOLUME /data
ENV GL_DATA_DIR=/data GL_HTTP_LISTEN=0.0.0.0:7881 GL_GRPC_LISTEN=0.0.0.0:7882 \
    GL_SPATIALITE_EXTENSION=/usr/lib/mod_spatialite.so.8 GL_WEB_ENDPOINT=http://127.0.0.1:7881 \
    NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
EXPOSE 3000 7881 7882
HEALTHCHECK --interval=15s --timeout=8s --start-period=30s --retries=3 CMD ["/nodejs/bin/node", "/app/container.cjs", "probe"]
ENTRYPOINT ["/sbin/tini", "--", "/nodejs/bin/node", "/app/container.cjs"]
