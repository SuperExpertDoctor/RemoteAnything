"""Assemble platform installers from the tested PyInstaller directory."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request

here = Path(__file__).resolve().parent
runtime_digest = "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46"


def desktop(path, command):
    path.write_text(f"""[Desktop Entry]
Type=Application
Name=RemoteAnything
Comment=SSH and TensorBoard workspace
Exec={command}
Icon=remoteanything
Terminal=false
Categories=Development;Network;
""")


def linux(dist, version):
    from PySide6.QtGui import QImage

    with tempfile.TemporaryDirectory(dir=dist) as tmp:
        base = Path(tmp)
        deb = base / "deb"
        app = deb / "opt/remoteanything"
        shutil.copytree(
            dist / "fast",
            app,
            symlinks=True,
            ignore=shutil.ignore_patterns("portable.flag", "archive", "logs"),
        )
        (app / "installed.flag").touch()
        (app / "RemoteAnything").chmod(0o755)
        (deb / "usr/bin").mkdir(parents=True)
        (deb / "usr/bin/remoteanything").symlink_to(
            "/opt/remoteanything/RemoteAnything"
        )
        entries = deb / "usr/share/applications"
        entries.mkdir(parents=True)
        desktop(
            entries / "remoteanything.desktop", "/opt/remoteanything/RemoteAnything"
        )
        icons = deb / "usr/share/icons/hicolor/256x256/apps"
        icons.mkdir(parents=True)
        png = icons / "remoteanything.png"
        image = QImage(str(here.parents[1] / "ico/ico.png"))
        if not image.scaled(256, 256).save(str(png)):
            raise RuntimeError("missing icon")
        (deb / "DEBIAN").mkdir()
        (deb / "DEBIAN/control").write_text(f"""Package: remoteanything
Version: {version}
Architecture: amd64
Section: utils
Priority: optional
Maintainer: RemoteAnything <SuperExpertDoctor@users.noreply.github.com>
Depends: libc6 (>= 2.35), libegl1, libgl1, libnss3, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-xinerama0, libxcb-shape0, libxcb-render-util0, libasound2, libxcomposite1, libxdamage1, libxtst6, libxrandr2, libdbus-1-3, libgbm1
Recommends: gnome-keyring
Description: RemoteAnything SSH server and TensorBoard desktop workspace
""")
        subprocess.run(
            [
                "dpkg-deb",
                "--root-owner-group",
                "-Zgzip",
                "-z3",
                "--build",
                deb,
                dist / "RemoteAnything-amd64.deb",
            ],
            check=True,
        )
        tree = base / "AppDir"
        tree.mkdir()
        shutil.copyfile(png, tree / "remoteanything.png")
        (tree / ".DirIcon").symlink_to("remoteanything.png")
        desktop(tree / "remoteanything.desktop", "RemoteAnything")
        (app / "installed.flag").unlink()
        app.rename(tree / "usr")
        launcher = tree / "AppRun"
        launcher.write_text(
            '#!/bin/sh\nexport APPDIR="$(dirname "$(readlink -f "$0")")"\nexec "$APPDIR/usr/RemoteAnything" "$@"\n'
        )
        launcher.chmod(0o755)
        runtime = os.getenv("APPIMAGE_RUNTIME")
        if runtime:
            data = Path(runtime).read_bytes()
        else:
            url = "https://api.github.com/repos/AppImage/type2-runtime/releases/assets/657374641"
            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/octet-stream",
                    "User-Agent": "RemoteAnything-build",
                },
            )
            with urllib.request.urlopen(req, timeout=60) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != runtime_digest:
            raise RuntimeError("AppImage runtime digest mismatch")
        target = dist / "RemoteAnything-x86_64.AppImage"
        subprocess.run(
            [
                "mksquashfs",
                tree,
                target,
                "-offset",
                str(len(data)),
                "-noappend",
                "-all-root",
                "-no-progress",
                "-comp",
                "zstd",
                "-Xcompression-level",
                "5",
                "-processors",
                "2",
            ],
            check=True,
        )
        # mksquashfs truncates an existing target with -noappend.
        with target.open("r+b") as f:
            f.write(data)
            f.seek(0)
            if f.read(len(data)) != data or f.read(4) != b"hsqs":
                raise RuntimeError("AppImage header")
        target.chmod(0o755)


def main():
    dist = Path(sys.argv[1]).resolve()
    version = next(
        line.split('"')[1]
        for line in (here.parent / "preferences.py")
        .read_text(encoding="utf8")
        .splitlines()
        if line.startswith("VERSION = ")
    )
    if sys.platform == "win32":
        compiler = (
            os.getenv("ISCC")
            or shutil.which("ISCC")
            or str(Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe")
        )
        subprocess.run(
            [
                compiler,
                "/Qp",
                f"/DAppVersion={version}",
                f"/DPackageDir={dist}",
                str(here / "windows.iss"),
            ],
            check=True,
        )
    else:
        linux(dist, version)


if __name__ == "__main__":
    main()
