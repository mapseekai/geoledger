#!/bin/sh
set -eu

mode=$1
shift
set -- 'busybox>=1.37.0-r35' 'busybox-binsh>=1.37.0-r35' 'ssl_client>=1.37.0-r35' 'sqlite-libs>=3.54.1-r1' "$@"

case "$mode" in
    prepare)
        # Prefer signed Alpine binaries as soon as the stable mirror catches up.
        [ "$(apk --print-arch)" = aarch64 ] || exit 0
        if apk add --no-cache --simulate "$@"; then
            exit 0
        fi
        apk add --no-cache alpine-sdk curl su-exec perl linux-headers openssl-dev utmps-dev utmps-static zip readline-dev
        revision=3a3fc8624730292cb9879162b402d4e7c6dca663
        curl -fSL --retry 3 "https://codeload.github.com/alpinelinux/aports/tar.gz/$revision" -o /tmp/aports.tar.gz
        echo 'd00abe528a74978ab01cbf2b4b005c82fbe2112a7037dabfd9d72b13673d66c1  /tmp/aports.tar.gz' | sha256sum -c -
        tar -C /tmp -xzf /tmp/aports.tar.gz "aports-$revision/main/busybox" "aports-$revision/main/sqlite"
        adduser -D -H -h /keys builder
        addgroup builder abuild
        chown -R builder /keys /packages "/tmp/aports-$revision"
        # HOME is a tmpfs. Only the public key and signed repository leave this stage.
        export HOME=/keys
        su-exec builder abuild-keygen -an
        cp /keys/.abuild/*.rsa.pub /etc/apk/keys/
        cp /keys/.abuild/*.rsa.pub /packages/
        for port in busybox sqlite; do
            su-exec builder abuild -C "/tmp/aports-$revision/main/$port" -P /packages
        done
        ;;
    install)
        if [ -d /packages/main ]; then
            cp -R /etc/apk/keys /tmp/build-keys
            cp /packages/*.rsa.pub /tmp/build-keys/
            set -- --keys-dir /tmp/build-keys --repository /packages/main "$@"
        fi
        apk upgrade --no-cache
        apk add --no-cache --upgrade "$@"
        rm -rf /tmp/build-keys
        ;;
    *) exit 1 ;;
esac
