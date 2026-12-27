#!/usr/bin/env bash
# Reproducible ARM64 development HAP with the HarmonyOS 5.1 Linux command line tools.
set -euo pipefail
cd "$(dirname "$0")"
: "${DEVECO_SDK_HOME:?Set DEVECO_SDK_HOME to command-line-tools/sdk}"
export PATH="$DEVECO_SDK_HOME/../bin:$DEVECO_SDK_HOME/../tool/node/bin:$PATH"
out=${RA_HAP_OUT:-"$PWD/build/api18"}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d "$out/project.XXXXXX")
mkdir -p "$work/mobile/harmony" "$work/mobile/shared" "$work/training"
# The regular DevEco project keeps its newer target and any local signing data.
cp -r AppScope hvigor hvigorfile.ts build-profile.json5 oh-package.json5 build-ssh.sh "$work/mobile/harmony/"
tar --exclude=vendor --exclude=rawfile --exclude=build --exclude=.hvigor --exclude=oh_modules \
    -cf - entry/src entry/build-profile.json5 entry/hvigorfile.ts entry/oh-package.json5 |
    tar -C "$work/mobile/harmony" -xf -
cp -r ../shared/. "$work/mobile/shared/"
cp ../../training/events.py "$work/training/"
cd "$work/mobile/harmony"
sed -i 's/"26.0.0"/"5.1.0"/g' hvigor/hvigor-config.json5 oh-package.json5
sed -i 's/"26.0.0"/"5.1.0(18)"/g;s/"6.1.0(23)"/"5.1.0(18)"/g' build-profile.json5
export RA_NATIVE_BUILD="${RA_NATIVE_BUILD:-$out/native}"
bash build-ssh.sh
ohpm install --registry https://ohpm.openharmony.cn/ohpm/
hvigorw --mode module -p product=default -p module=entry@default -p buildMode=release assembleHap --no-daemon
archive="$out/RemoteAnything-HarmonyOS-arm64-unsigned.hap"
cp entry/build/default/outputs/default/entry-default-unsigned.hap "$archive"
python3 - "$archive" <<'PY'
import json,sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as hap:
    assert not hap.testzip()
    for path in ("libs/arm64-v8a/libmetrics.so","ets/modules.abc","resources/rawfile/probe.py",
                 "resources/rawfile/events.py","resources/rawfile/libssh2-COPYING","resources/rawfile/OpenSSL-LICENSE.txt"):
        assert hap.getinfo(path).file_size > 0,path
    app = json.loads(hap.read("module.json"))["app"]
    print(app["bundleName"], app["versionName"], app["minAPIVersion"])
PY
sha256sum "$archive"
