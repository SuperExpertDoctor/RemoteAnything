#!/usr/bin/env bash
# Build against the Linux HarmonyOS SDK's ARM64 sysroot for the API 18 target.
set -euo pipefail
cd "$(dirname "$0")"
sdk="$DEVECO_SDK_HOME/default/openharmony/native"
export PATH="$sdk/llvm/bin:$sdk/build-tools/cmake/bin:$PATH"
jobs=${JOBS:-4}
work=${RA_NATIVE_BUILD:-"$PWD/build/native"}
mkdir -p "$work"
work=$(cd "$work" && pwd)
ssl="$work/openssl-3.5.10"
ssh_source="$work/libssh2-1.11.1"
main="$PWD/entry/src/main"
download(){
    if [[ ! -f "$work/$2.tar.gz" ]] || ! echo "$1  $work/$2.tar.gz" | sha256sum --check --status; then
        curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --speed-limit 256 --speed-time 45 "$3" -o "$work/$2.tar.gz.part"
        echo "$1  $work/$2.tar.gz.part" | sha256sum -c -
        mv "$work/$2.tar.gz.part" "$work/$2.tar.gz"
    fi
    tar -xzf "$work/$2.tar.gz" -C "$work"
}
download 809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03 openssl \
    https://github.com/openssl/openssl/releases/download/openssl-3.5.10/openssl-3.5.10.tar.gz
download d9ec76cbe34db98eec3539fe2c899d26b0c837cb3eb466a56b0f109cabf658f7 libssh2 \
    https://libssh2.org/download/libssh2-1.11.1.tar.gz
(
    cd "$ssl"
    export CC=clang CXX=clang++ AR=llvm-ar RANLIB=llvm-ranlib
    export CFLAGS="--target=aarch64-linux-ohos --sysroot=$sdk/sysroot -fPIC -O2"
    ./Configure linux-aarch64 no-shared no-tests no-module no-apps no-engine no-dso no-ui-console
    make -s -j"$jobs" build_generated
    make -s -j"$jobs" libcrypto.a
)
cmake -S "$ssh_source" -B "$work/ssh" -G "Unix Makefiles" \
    -DCMAKE_TOOLCHAIN_FILE="$sdk/build/cmake/ohos.toolchain.cmake" -DOHOS_ARCH=arm64-v8a \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_BUILD_TYPE=Release -DBUILD_EXAMPLES=OFF \
    -DBUILD_TESTING=OFF -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON \
    -DCRYPTO_BACKEND=OpenSSL -DOPENSSL_USE_STATIC_LIBS=ON \
    -DOPENSSL_INCLUDE_DIR="$ssl/include" -DOPENSSL_CRYPTO_LIBRARY="$ssl/libcrypto.a"
cmake --build "$work/ssh" --parallel "$jobs"
vendor="$main/cpp/vendor"
raw="$main/resources/rawfile"
mkdir -p "$vendor/include" "$vendor/libs/arm64-v8a" "$raw"
cp "$work/ssh/src/libssh2.a" "$ssl/libcrypto.a" "$vendor/libs/arm64-v8a/"
cp "$ssh_source"/include/*.h "$vendor/include/"
cp "$ssh_source/COPYING" "$raw/libssh2-COPYING"
cp "$ssl/LICENSE.txt" "$raw/OpenSSL-LICENSE.txt"
cp ../shared/{probe.py,mobile_rpc.py,mobile_board.py,artifacts.py,workbench.html} ../../boards/worker.py ../../boards/related_agent.py ../../training/events.py \
    ../../tasks/agent.py ../../gitgraph/{worktree.py,reader.py} "$raw/"
