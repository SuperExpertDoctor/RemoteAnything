"""Remote picker and path entry behavior with a small SFTP directory tree."""

import posixpath
import stat
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

from app import application
from files import complete_folders
from gitgraph.panel import Directory
from path_completion import RemoteFolders


class Folders:
    def __init__(self):
        self.requests = []
        self.entries = {
            "/home/train": ["Projects", "模型 训练", ".config", "tmp"],
            "/home/train/Projects": ["GeoOPSD", "example"],
            "/home/train/Projects/GeoOPSD": [],
            "/home": ["train", "guest"],
            "/": ["home", "tmp"],
        }

    def normalize(self, path):
        return posixpath.normpath(posixpath.join("/home/train", path))

    def listdir_iter(self, path, read_aheads):
        path = self.normalize(path)
        self.requests.append(path)
        if path not in self.entries:
            raise FileNotFoundError(2, "No such file")
        for name in self.entries[path]:
            yield SimpleNamespace(
                filename=name, st_mode=stat.S_IFDIR, st_size=0, st_mtime=0
            )
        yield SimpleNamespace(
            filename="project.txt", st_mode=stat.S_IFREG, st_size=1, st_mtime=0
        )

    def __enter__(self):
        return self

    def close(self):
        pass

    def __exit__(self, *args):
        self.close()


class PathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.fs = Folders()
        client = patch("files.sftp", return_value=self.fs)
        client.start()
        self.addCleanup(client.stop)

    def wait(self, condition):
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            QTest.qWait(10)
        self.assertTrue(condition(), self.fs.requests)

    def picker(self):
        dialog = Directory(None, object(), ".")
        dialog.show()
        dialog.activateWindow()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        self.wait(dialog.use.isEnabled)
        dialog.pane.address.setFocus()
        self.wait(dialog.pane.address.hasFocus)
        return dialog

    def type_path(self, edit, text):
        edit.selectAll()
        QTest.keyClicks(edit, text)

    def test_picker_tab_enter_and_mouse(self):
        dialog = self.picker()
        pane = dialog.pane
        edit = pane.address
        popup = pane.folders.popup()
        self.assertFalse(edit.toolTip())
        self.assertFalse(dialog.selection.toolTip())
        self.type_path(edit, "/home/train/pr")
        self.assertFalse(dialog.use.isEnabled())
        self.wait(popup.isVisible)
        self.assertEqual(pane.folders.model().stringList(), ["Projects/"])
        self.assertEqual(self.fs.requests, ["/home/train"])
        QTest.keyClick(edit, Qt.Key_Tab)
        self.wait(dialog.use.isEnabled)
        self.assertEqual(edit.text(), "/home/train/Projects/")
        self.assertEqual(dialog.chosen(), "/home/train/Projects")
        QTest.keyClicks(edit, "Geo")
        self.wait(popup.isVisible)
        QTest.keyClick(edit, Qt.Key_Down)
        QTest.keyClick(edit, Qt.Key_Return)
        self.wait(dialog.use.isEnabled)
        self.assertEqual(dialog.chosen(), "/home/train/Projects/GeoOPSD")
        self.assertTrue(dialog.isVisible())
        self.type_path(edit, "~/")
        self.wait(popup.isVisible)
        names = pane.folders.model().stringList()
        self.assertIn("模型 训练/", names)
        self.assertNotIn("project.txt/", names)
        index = popup.model().index(names.index("Projects/"), 0)
        QTest.mouseClick(
            popup.viewport(), Qt.LeftButton, pos=popup.visualRect(index).center()
        )
        self.wait(dialog.use.isEnabled)
        self.assertEqual(dialog.chosen(), "/home/train/Projects")

    def test_failed_load_retains_text_and_can_retry(self):
        dialog = self.picker()
        pane = dialog.pane
        self.type_path(pane.address, "/home/typo")
        QTest.keyClick(pane.address, Qt.Key_Return)
        self.wait(lambda: "不存在" in pane.status.text())
        self.assertEqual(pane.address.text(), "/home/typo")
        self.assertFalse(dialog.use.isEnabled())
        self.type_path(pane.address, "/home/tr")
        self.wait(pane.folders.popup().isVisible)
        self.assertEqual(pane.folders.model().stringList(), ["train/"])
        QTest.keyClick(pane.address, Qt.Key_Escape)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(pane.folders.popup().isVisible())
        QTest.keyClicks(pane.address, "ain/")
        self.wait(pane.folders.popup().isVisible)
        QTest.keyClick(pane.address, Qt.Key_Return)
        self.wait(dialog.use.isEnabled)
        self.assertEqual(dialog.chosen(), "/home/train")

    def test_server_preserving_trailing_slash(self):
        canonical = self.fs.normalize
        self.fs.normalize = lambda path: (
            canonical(path) + ("/" if path.endswith("/") else "")
        )
        dialog = self.picker()
        edit = dialog.pane.address
        self.type_path(edit, "/home/train/Projects/")
        QTest.keyClick(edit, Qt.Key_Return)
        self.wait(dialog.use.isEnabled)
        self.assertEqual(dialog.chosen(), "/home/train/Projects")
        self.assertEqual(edit.text(), "/home/train/Projects/")

    def test_editable_history_keeps_entries_and_completes_relative_paths(self):
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItem("/saved")
        combo.setInsertPolicy(QComboBox.NoInsert)
        combo.setCompleter(None)
        edit = combo.lineEdit()
        folders = complete_folders(edit, object())
        combo.show()
        combo.activateWindow()
        combo.setFocus()
        self.addCleanup(combo.deleteLater)
        self.addCleanup(combo.close)
        self.addCleanup(folders.stop)
        self.wait(edit.hasFocus)
        self.type_path(edit, "Projects/g")
        self.wait(folders.popup().isVisible)
        QTest.keyClick(edit, Qt.Key_Tab)
        self.assertEqual(combo.currentText(), "Projects/GeoOPSD/")
        self.assertEqual(combo.itemText(0), "/saved")
        self.assertEqual(combo.count(), 1)

    def test_slow_response_cannot_replace_newer_matches(self):
        started, resume = threading.Event(), threading.Event()
        requests = []

        def read(parent):
            requests.append(parent)
            if parent == "/slow":
                started.set()
                resume.wait(3)
                return ["old"]
            return ["new"]

        edit = QLineEdit()
        folders = RemoteFolders(edit, read)
        self.addCleanup(edit.deleteLater)
        self.addCleanup(edit.close)
        self.addCleanup(folders.stop)
        self.addCleanup(resume.set)
        edit.show()
        edit.activateWindow()
        edit.setFocus()
        self.wait(edit.hasFocus)
        self.type_path(edit, "/slow/")
        self.wait(started.is_set)
        self.type_path(edit, "/fast/")
        QTest.qWait(200)
        resume.set()
        self.wait(folders.popup().isVisible)
        self.assertEqual(folders.model().stringList(), ["new/"])
        self.assertEqual(requests, ["/slow", "/fast"])
        folders.stop()
        self.assertFalse(folders.popup().isVisible())
