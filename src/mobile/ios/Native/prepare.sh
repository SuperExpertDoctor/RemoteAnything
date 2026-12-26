#!/bin/bash
# Build static SSH.xcframework from the pinned upstream distributions. Run on macOS.
set -euo pipefail
native=$(cd "$(dirname "$0")" && pwd)
cd "$native"
openssl_version=3.5.10
libssh2_version=1.11.1
openssl_sha256=809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03
libssh2_sha256=d9ec76cbe34db98eec3539fe2c899d26b0c837cb3eb466a56b0f109cabf658f7
jobs=${JOBS:-4}
target=${IPHONEOS_DEPLOYMENT_TARGET:-16.0}
mkdir -p build vendor
work=$(mktemp -d "$native/build/native.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

download() {
    if ! echo "$1  $2" | shasum -a 256 -c - >/dev/null 2>&1; then
        curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 "$3" -o "$work/source.tar.gz"
        echo "$1  $work/source.tar.gz" | shasum -a 256 -c -
        mv "$work/source.tar.gz" "$2"
    fi
}
download "$openssl_sha256" build/openssl.tar.gz \
    "https://github.com/openssl/openssl/releases/download/openssl-$openssl_version/openssl-$openssl_version.tar.gz"
download "$libssh2_sha256" build/libssh2.tar.gz \
    "https://libssh2.org/download/libssh2-$libssh2_version.tar.gz"

tar -xzf build/libssh2.tar.gz -C "$work"
ssh_src="$work/libssh2-$libssh2_version"
build_slice() {
    local sdk=$1 arch=$2 conf=$3 minflag=$4
    local root="$work/$sdk-$arch"
    local ssl="$root/openssl-$openssl_version"
    mkdir -p "$root"
    tar -xzf build/openssl.tar.gz -C "$root"
    (
        cd "$ssl"
        unset CC CXX CFLAGS CXXFLAGS SDKROOT
        ./Configure "$conf" "$minflag" no-shared no-tests no-module no-apps no-engine no-dso no-ui-console
        make -s -j"$jobs" build_generated
        make -s -j"$jobs" libcrypto.a
    )
    cmake -S "$ssh_src" -B "$root/ssh" -G "Unix Makefiles" \
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
        -DCMAKE_SYSTEM_NAME=iOS -DCMAKE_OSX_ARCHITECTURES="$arch" \
        -DCMAKE_OSX_SYSROOT="$(xcrun --sdk "$sdk" --show-sdk-path)" \
        -DCMAKE_OSX_DEPLOYMENT_TARGET="$target" -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_EXAMPLES=OFF -DBUILD_TESTING=OFF -DBUILD_SHARED_LIBS=OFF \
        -DBUILD_STATIC_LIBS=ON -DCRYPTO_BACKEND=OpenSSL -DOPENSSL_USE_STATIC_LIBS=ON \
        -DOPENSSL_INCLUDE_DIR="$ssl/include" -DOPENSSL_CRYPTO_LIBRARY="$ssl/libcrypto.a"
    cmake --build "$root/ssh" --parallel "$jobs"
    xcrun libtool -static -o "$root/libSSH.a" "$root/ssh/src/libssh2.a" "$ssl/libcrypto.a"
}

build_slice iphoneos arm64 ios64-xcrun "-miphoneos-version-min=$target"
build_slice iphonesimulator arm64 iossimulator-arm64-xcrun "-mios-simulator-version-min=$target"
mkdir "$work/simulator"
if [[ ${SIM_ARM64_ONLY:-0} == 1 ]]; then
    cp "$work/iphonesimulator-arm64/libSSH.a" "$work/simulator/libSSH.a"
else
    build_slice iphonesimulator x86_64 iossimulator-x86_64-xcrun "-mios-simulator-version-min=$target"
    xcrun lipo -create "$work"/iphonesimulator-*/libSSH.a -output "$work/simulator/libSSH.a"
fi
xcodebuild -create-xcframework \
    -library "$work/iphoneos-arm64/libSSH.a" -headers "$ssh_src/include" \
    -library "$work/simulator/libSSH.a" -headers "$ssh_src/include" \
    -output "$work/SSH.xcframework"
mkdir -p vendor/include
cp "$ssh_src"/include/libssh2*.h vendor/include/
cp "$ssh_src/COPYING" vendor/libssh2-LICENSE.txt
cp "$work/iphoneos-arm64/openssl-$openssl_version/LICENSE.txt" vendor/openssl-LICENSE.txt
rm -rf -- "$native/vendor/SSH.xcframework"
mv "$work/SSH.xcframework" vendor/
