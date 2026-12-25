"""Exercise the SSH command boundary against throwaway Git repositories."""

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app import Node, Window, application
from fleet import Server, load_profiles
from gitgraph.client import SOURCE, query
from gitgraph.graph import layout_rows
from gitgraph.reader import PAGE
from i18n import change_language, select_language


def git(root, *args, stdin=None):
    return subprocess.run(
        [
            "git",
            "-c",
            "user.email=demo@example.test",
            "-c",
            "user.name=Demo",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        input=stdin,
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout


def build_repo(root):
    git(root, "init", "-b", "main")
    (root / "sub").mkdir()
    (root / "sub/hello.py").write_bytes(b"print(1)\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "initial")
    git(root, "tag", "-a", "v1", "-m", "release")
    git(root, "switch", "-c", "feature")
    (root / "sub/hello.py").write_bytes(b"print(2)\n")
    git(root, "commit", "-am", "改进训练")
    git(root, "switch", "main")
    (root / "other.txt").write_bytes(b"other\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "other")
    git(root, "merge", "--no-ff", "feature", "-m", "merge feature")


class Channel:
    """Execute only the bundled reader. No shell, user SSH access or external network."""

    def __init__(self, transport):
        self.transport = transport
        self.data = b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def set_combine_stderr(self, enabled):
        pass

    def settimeout(self, timeout):
        pass

    def exec_command(self, command):
        args = shlex.split(command)
        if args[:4] != ["python3", "-I", "-c", SOURCE] or len(args) != 5:
            raise AssertionError("Unexpected SSH command")
        req = json.loads(args[-1])
        self.transport.requests.append(req)
        proc = subprocess.run(
            [sys.executable, *args[1:]], capture_output=True, timeout=20, check=True
        )
        self.data = b"banner\n" + proc.stdout

    def recv_ready(self):
        return bool(self.data)

    def recv(self, size):
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk

    def exit_status_ready(self):
        return not self.data


class Transport:
    def __init__(self):
        self.requests = []

    def open_session(self, timeout):
        return Channel(self)


@unittest.skipUnless(shutil.which("git"), "Git is required")
class GitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo 测试 ' $()"
        self.root.mkdir()
        self.transport = Transport()

    def read(self, action="page", **kwargs):
        kwargs.setdefault("path", str(self.root))
        return query(self.transport, {"action": action, **kwargs}, threading.Event())

    def test_empty_missing_directory_and_non_repo(self):
        self.assertEqual(self.read()["error"], "repository")
        self.assertEqual(
            self.read(path=str(self.root / "missing"))["error"], "directory"
        )
        git(self.root, "init", "-b", "main")
        self.assertEqual(self.read()["rows"], [])

    def test_graph_and_merge_diff_are_read_only(self):
        build_repo(self.root)
        (self.root / "other.txt").write_bytes(b"uncommitted\n")
        index = self.root / ".git/index"
        index_time = index.stat().st_mtime_ns
        page = self.read(path=str(self.root / "sub"))
        self.assertEqual(Path(page["root"]), self.root.resolve())
        rows = page["rows"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(page["refs"]["refs/tags/v1"], rows[-1][0])
        self.assertEqual(page["current"], "refs/heads/main")
        sha, parents = rows[0][:2]
        self.assertEqual(len(parents), 2)
        graph, tail = layout_rows(rows)
        self.assertEqual(len(graph[0][2]), 2)
        self.assertFalse(tail)
        self.assertEqual(
            self.read("files", commit=sha, parent=parents[0])["files"],
            [["sub/hello.py", "M", 1, 1]],
        )
        self.assertEqual(
            self.read("files", commit=sha, parent=parents[1])["files"],
            [["other.txt", "A", 1, 0]],
        )
        diff = self.read("diff", commit=sha, parent=parents[0], file="sub/hello.py")
        self.assertIn("+print(2)", diff["patch"])
        self.assertNotIn("uncommitted", diff["patch"])
        self.assertEqual(self.read("files", commit=rows[-1][0])["files"][0][1], "A")
        filtered = self.read(branch="refs/heads/feature", stamp=page["stamp"])
        self.assertEqual([r[4] for r in filtered["rows"]], ["改进训练", "initial"])
        self.assertEqual(index.stat().st_mtime_ns, index_time)
        self.assertEqual((self.root / "other.txt").read_bytes(), b"uncommitted\n")
        self.assertEqual(git(self.root, "rev-parse", "HEAD").decode().strip(), sha)
        git(self.root, "branch", "another")
        self.assertEqual(self.read(stamp=page["stamp"])["error"], "changed")

    def test_pagination_and_branch_edges(self):
        git(self.root, "init", "-b", "main")
        lines = []
        for i in range(PAGE + 3):
            lines.append(
                f"commit refs/heads/main\ncommitter Demo <d@example.test> {1600000000 + i} +0000\ndata 1\nx\n\n"
            )
        git(self.root, "fast-import", "--quiet", stdin="".join(lines).encode())
        first = self.read()
        self.assertTrue(first["more"])
        self.assertEqual(len(first["rows"]), PAGE)
        second = self.read(skip=PAGE, stamp=first["stamp"])
        self.assertFalse(second["more"])
        self.assertEqual(len(second["rows"]), 3)
        _, tail = layout_rows(first["rows"])
        self.assertEqual(tail[0][0], second["rows"][0][0])
        self.assertFalse(layout_rows(second["rows"], tail)[1])
        jump = self.read(lookup=[second["rows"][1][0][:12], 0, 1], stamp=first["stamp"])
        self.assertEqual((jump["skip"], jump["selected"]), (PAGE, 1))
        back = self.read(lookup=["Demo", PAGE, -1], stamp=first["stamp"])
        self.assertEqual((back["skip"], back["selected"]), (0, PAGE - 1))
        self.assertEqual(
            self.read(lookup=["not a real commit", 0, 1])["error"], "absent"
        )

    def test_binary_literal_names_and_preview_limit(self):
        git(self.root, "init", "-b", "main")
        (self.root / "blob.bin").write_bytes(b"\x00binary")
        (self.root / "[a].txt").write_bytes(b"literal\n")
        (self.root / "a.txt").write_bytes(b"should never match\n")
        (self.root / "big").write_bytes(b"hello\n" * 50000)
        git(self.root, "add", ".")
        git(self.root, "commit", "-m", "Create")
        sha = self.read()["head"]
        files = self.read("files", commit=sha)["files"]
        self.assertIn(["blob.bin", "A", None, None], files)
        patch = self.read("diff", commit=sha, file="[a].txt")["patch"]
        self.assertIn("+literal", patch)
        self.assertNotIn("should never match", patch)
        self.assertTrue(self.read("diff", commit=sha, file="big")["clipped"])
        self.assertEqual(
            self.read("diff", commit="--help", file="a.txt")["error"], "read"
        )

    def test_workspace_end_to_end(self):
        build_repo(self.root)
        app = QApplication.instance() or application()
        data = self.root.parent / "profiles"
        w = Window(data, data)
        node = Node(Server("Training A", "192.0.2.10", "train"))
        w.nodes.append(node)
        node.conn = Mock(transport=self.transport)
        node.state = "在线"
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.resize(1250, 820)
        w.show()

        def wait(ok):
            until = time.monotonic() + 12
            while not ok() and time.monotonic() < until:
                app.processEvents()
                time.sleep(0.01)
            self.assertTrue(
                ok(), panel.message.text() + panel.detail.diff.placeholderText()
            )

        try:
            w.activate(node, 9)
            panel = node.tools[9]
            for path, phrase in [
                (self.root / "missing", "不存在"),
                (self.root.parent, "没有找到 Git"),
                (self.root / "sub", "上级仓库"),
            ]:
                panel.path.setEditText(str(path))
                panel.open_button.click()
                wait(lambda: panel.warning is not None)
                self.assertIn(phrase, panel.warning.text())
                panel.warning.reject()
                app.processEvents()
                self.assertFalse(node.server.git_paths)
            panel.path.clearEditText()
            before = len(self.transport.requests)
            listing = (
                self.root.parent.as_posix(),
                [
                    (self.root.name, stat.S_IFDIR, 0, 0),
                    ("regular", stat.S_IFREG, 10, 0),
                ],
            )
            with patch("files.sftp"), patch("files.children", return_value=listing):
                panel.browse_button.click()
                browser = panel.directory
                wait(lambda: browser.use.isEnabled())
                tree = browser.pane.tree
                self.assertEqual(tree.topLevelItemCount(), 1)
                tree.setCurrentItem(tree.topLevelItem(0))
                self.assertEqual(browser.use.text(), "确定")
                browser.use.click()
                app.processEvents()
            self.assertEqual(panel.path.currentText(), self.root.as_posix())
            self.assertEqual(len(self.transport.requests), before)
            panel.open_button.click()
            wait(lambda: panel.detail.patch is not None)
            self.assertEqual(panel.detail.parents.count(), 2)
            panel.detail.fold.click()
            self.assertTrue(panel.detail.split.parentWidget().isHidden())
            panel.detail.fold.click()
            self.assertFalse(panel.detail.split.parentWidget().isHidden())
            self.assertIn("+print(2)", panel.detail.diff.toPlainText())
            panel.detail.parents.setCurrentIndex(1)
            wait(lambda: "+other" in panel.detail.diff.toPlainText())
            panel.find.setText("训练")
            wait(lambda: panel.detail.commit and panel.detail.commit[4] == "改进训练")
            panel.find.clear()
            panel.branches.setCurrentIndex(
                panel.branches.findData("refs/heads/feature")
            )
            panel.change_branch()
            wait(lambda: len(panel.table.history.rows) == 2)
            change_language(w, "en")
            self.assertEqual(panel.branches.itemText(0), "All branches")
            self.assertEqual(panel.table.history.headerData(0, Qt.Horizontal), "Graph")
            self.assertEqual(panel.table.history.rows[0][4], "改进训练")
            self.assertEqual(
                load_profiles(w.file)[0].git_paths, [str(self.root.resolve())]
            )
            w.view(0)
            w.view(9)
            self.assertIs(node.tools[9], panel)
            self.assertEqual(panel.split.count(), 2)
            w.release_tools(node)
            self.assertTrue(panel.reader.stopped)
        finally:
            node.conn = None
            w.exit_app()
            w.deleteLater()
            app.processEvents()
            select_language("zh")
