"""Build a fast folder and a portable single file from the same module analysis."""

from pathlib import Path

src = Path(SPECPATH)
a = Analysis(
    [str(src / "app.py")],
    pathex=[str(src)],
    datas=[(str(src / file), ".") for file in ("app.ico", "arrow.svg")]
    + [
        (str(src / "tasks" / "agent.py"), "tasks"),
        (str(src / "mobile" / "shared" / "artifacts.py"), "mobile/shared"),
        (str(src / "assets"), "assets"),
        (str(src / "gitgraph" / "reader.py"), "gitgraph"),
        (str(src / "gitgraph" / "worktree.py"), "gitgraph"),
        (str(src / "training" / "events.py"), "training"),
        (str(src / "boards" / "worker.py"), "boards"),
        (str(src / "boards" / "related_agent.py"), "boards"),
        (str(src / "research" / "reader.py"), "research"),
    ],
    excludes=["tkinter", "PIL"],
)
pyz = PYZ(a.pure)
opts = dict(console=False, upx=False, icon=str(src / "app.ico"))
desktop = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="RemoteAnything",
    contents_directory="_runtime",
    **opts,
)
fast = COLLECT(desktop, a.binaries, a.datas, upx=False, name="fast")
portable = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name="RemoteAnything-portable", **opts
)
