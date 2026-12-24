"""Build one desktop executable with the Qt WebEngine helper and offline terminal assets."""

import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = Path(
    os.getenv("REMOTEANYTHING_BUILD", root / "tests" / "work" / "build")
).resolve()
out.mkdir(parents=True, exist_ok=True)
flags = [
    sys.executable,
    "-m",
    "PyInstaller",
    "--onefile",
    "--windowed",
    "--noconfirm",
    "--name",
    "RemoteAnything",
    "--distpath",
    str(out / "dist"),
    "--specpath",
    str(out),
    "--workpath",
    str(out / "temp"),
    "--icon",
    str(root / "src/app.ico"),
    "--exclude-module",
    "tkinter",
    "--exclude-module",
    "PIL",
]
for file in ("app.ico", "arrow.svg", "assets"):
    flags.extend(
        [
            "--add-data",
            str(root / "src" / file) + (":assets" if file == "assets" else ":."),
        ]
    )
if __name__ == "__main__":
    subprocess.run(flags + [str(root / "src/app.py")], cwd=root, check=True)
