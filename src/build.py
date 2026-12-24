"""Build the fast desktop folder, its distribution archive and a standalone copy."""

import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = Path(
    os.getenv("REMOTEANYTHING_BUILD", root / "tests" / "work" / "build")
).resolve()
dist = out / "dist"
fast = dist / "fast"
win = sys.platform == "win32"
binary = "RemoteAnything.exe" if win else "RemoteAnything"


def main():
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            str(dist),
            "--workpath",
            str(out / "temp"),
            str(root / "src" / "desktop.spec"),
        ],
        cwd=root,
        check=True,
    )
    (dist / ("RemoteAnything-portable" + (".exe" if win else ""))).replace(
        dist / binary
    )
    (fast/"portable.flag").touch()
    if win:
        package = dist / "RemoteAnything-Portable-x64.zip"
        with zipfile.ZipFile(
            package, "w", zipfile.ZIP_DEFLATED, compresslevel=3
        ) as archive:
            for path in fast.rglob("*"):
                if path.is_file():
                    archive.write(path, Path("RemoteAnything") / path.relative_to(fast))
    else:
        package = dist / "RemoteAnything-Portable-x64.tar.gz"
        with tarfile.open(package, "w:gz", compresslevel=3) as archive:
            archive.add(fast, arcname="RemoteAnything")
    print("Desktop package", package, flush=True)
    if "--installers" in sys.argv:
        subprocess.run([sys.executable,str(root/"src/packaging/assemble.py"),str(dist)],check=True)


if __name__ == "__main__":
    main()
