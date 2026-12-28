"""Export a self-contained, unsigned DevEco project from a validated staging build."""

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export(staging, output, packages):
    # Use a new directory to avoid ever touching an existing local signing setup.
    output.mkdir(parents=True, exist_ok=False)
    dest = output / "DevEcoProject"
    sources = (
        "AppScope",
        "hvigor",
        "hvigorfile.ts",
        "build-profile.json5",
        "oh-package.json5",
        "entry/build-profile.json5",
        "entry/hvigorfile.ts",
        "entry/oh-package.json5",
        "entry/src",
    )
    profile = json.loads((staging / "build-profile.json5").read_text("utf-8"))
    if profile["app"].get("signingConfigs") or any(
        p.get("signingConfig") for p in profile["app"]["products"]
    ):
        raise ValueError("Use the unsigned staging build only")
    meta = json.loads((staging / "AppScope/app.json5").read_text("utf-8"))["app"]
    for relative in sources:
        location = staging / relative
        files = location.rglob("*") if location.is_dir() else [location]
        for path in files:
            if path.is_symlink() or path.suffix.lower() in {
                ".p12",
                ".p7b",
                ".cer",
                ".key",
                ".pem",
                ".keystore",
                ".pfx",
                ".jks",
                ".crt",
                ".csr",
            }:
                raise ValueError(f"Unexpected private or linked file: {path.name}")
            if not path.is_file():
                continue
            new = dest / path.relative_to(staging)
            new.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, new)

    native = dest / "entry/src/main/cpp"
    shutil.copyfile(staging.parent / "shared/metrics.hpp", native / "metrics.hpp")
    cmake = native / "CMakeLists.txt"
    lines = cmake.read_text("utf-8").replace("../../../../../shared", ".")
    cmake.write_text(lines, encoding="utf-8")
    for suffix in ("app", "hap"):
        src = packages / ("RemoteAnything-HarmonyOS-arm64-unsigned." + suffix)
        with zipfile.ZipFile(src) as file:
            if file.testzip():
                raise ValueError("Damaged archive")
        shutil.copyfile(src, output / ("Harmony-RemoteAything-unsigned." + suffix))
    notes = Path(__file__).with_name("SIGNING.md").read_text("utf-8")
    product = profile["app"]["products"][0]
    notes = (
        notes.replace("@BUNDLE@", meta["bundleName"])
        .replace("@SDK@", product["targetSdkVersion"])
        .replace("@MIN_SDK@", product["compatibleSdkVersion"])
        .replace("@VERSION@", meta["versionName"])
        .replace("@CODE@", str(meta["versionCode"]))
    )
    (output / "README.md").write_text(notes, encoding="utf-8")
    files = sorted(p for p in output.rglob("*") if p.is_file())
    hashes = "".join(
        f"{digest(p)}  {p.relative_to(output).as_posix()}\n" for p in files
    )
    (output / "SHA256SUMS.txt").write_text(hashes, encoding="utf-8")
    with zipfile.ZipFile(
        output.with_suffix(".zip"), "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for p in [*files, output / "SHA256SUMS.txt"]:
            archive.write(p, p.relative_to(output.parent).as_posix())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("staging", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("packages", type=Path)
    args = parser.parse_args()
    export(args.staging, args.output, args.packages)
