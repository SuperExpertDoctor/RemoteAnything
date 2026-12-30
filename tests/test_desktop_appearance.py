"""Desktop rendering choices and bounded local animation without a real user profile."""

import base64
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import Qt, QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton, QSlider
from PySide6.QtTest import QTest

import app
from preferences import Preferences
from appearance import FrameStream, graphics_setup, read_frame

GIF = "R0lGODlhDAAIAIEAAABXqgAAAAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQADAAAACwAAAAADAAIAAAIEgABCBxIsKDBgwgTKlzIsGHBgAAh+QQBDAABACwAAAAADAAIAIHmeiMAAAAAAAAAAAAIEgABCBxIsKDBgwgTKlzIsGHBgAA7"
WEBP = "UklGRsgAAABXRUJQVlA4WAoAAAACAAAACwAABwAAQU5JTQYAAAAAAAAAAABBTk1GSgAAAAAAAAAAAAsAAAcAAHgAAAJWUDggMgAAADABAJ0BKgwACAABQCYloAADcAD+9L7v//qDP/9Js//pNnz2///n5n/+GH//hh/RIAAAQU5NRkoAAAAAAAAAAAALAAAHAAB4AAAAVlA4IDIAAAA0AQCdASoMAAgAAAAmJaAAA3AA/uJGv//r0f/+ej//z0f5KP//1wH//OA//5wH8NQAAA=="


class AnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or app.application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_decodes_next_frame_and_loops_without_caching_the_timeline(self):
        for ext, enc in [("gif", GIF), ("webp", WEBP)]:
            path = self.root / ("small." + ext)
            path.write_bytes(base64.b64decode(enc))
            reader = FrameStream(path)
            first, delay = reader.next()
            self.assertGreaterEqual(delay, 50)
            second, _ = reader.next()
            self.assertNotEqual(first.pixel(0, 0), second.pixel(0, 0))
            third, _ = reader.next()
            self.assertEqual(first.pixel(0, 0), third.pixel(0, 0))
            path.unlink()

    def test_invalid_huge_or_nonlocal_files_rejected(self):
        for name in (
            "https://example.invalid/a.gif",
            "//example.invalid/file.gif",
            r"\\server\file.gif",
            "a.gif",
        ):
            with self.assertRaises(ValueError):
                FrameStream(name)
        file = self.root / "bad.gif"
        for raw in (b"bad", b"GIF89a\xff\xff\xff\xff" + base64.b64decode(GIF)[10:]):
            file.write_bytes(raw)
            with self.assertRaises(ValueError):
                FrameStream(file).next()

    def test_software_override_platform_and_explicit_backend(self):
        prefs = QSettings(str(self.root / "prefs.ini"), QSettings.IniFormat)
        env = {}
        self.assertFalse(graphics_setup(prefs, env, [], "win32"))
        self.assertEqual(env, {})
        prefs.setValue("ui/gpu", True)
        for platform, backend in [
            ("win32", "d3d11"),
            ("linux", "opengl"),
            ("darwin", "metal"),
        ]:
            opts = {}
            self.assertEqual(graphics_setup(prefs, opts, [], platform), backend)
            self.assertEqual(opts["QT_WIDGETS_RHI"], "1")
            self.assertEqual(opts["QT_WIDGETS_RHI_BACKEND"], backend)
        for option in ("offscreen", "minimal"):
            self.assertFalse(
                graphics_setup(prefs, {"QT_QPA_PLATFORM": option}, [], "win32")
            )
        self.assertFalse(graphics_setup(prefs, env, ["--safe-graphics"], "win32"))
        self.assertFalse(graphics_setup(prefs, {"QT_WIDGETS_RHI": "0"}, [], "win32"))

    def test_static_file_has_no_active_tick(self):
        p = self.root / "still.png"
        frame = QImage(46, 22, QImage.Format_RGB32)
        frame.fill(Qt.red)
        self.assertTrue(frame.save(str(p)))
        image, delay = FrameStream(p).next()
        self.assertEqual(image.size(), frame.size())
        self.assertEqual(delay, 0)


class DesktopAppearance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or app.application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.w = w = app.Window(self.root, self.root)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        self.d = p = Preferences(w)
        p.setAttribute(Qt.WA_DontShowOnScreen)
        p.show()
        QTest.qWait(25)

    def tearDown(self):
        self.d.close()
        self.d.deleteLater()
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def wait_for(self, condition, message):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition(), message)

    def test_late_decode_cannot_overlap_or_replace_a_newer_choice(self):
        first, latest = (self.root / name for name in ("first.gif", "latest.gif"))
        for file in (first, latest):
            file.write_bytes(base64.b64decode(GIF))
        started = threading.Event()
        release = threading.Event()
        paper = self.w.paper

        def slow(source):
            if source == str(first):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Timed out waiting for test cancellation")
            return read_frame(source)

        with patch("appearance.read_frame", side_effect=slow):
            try:
                paper.load_file(str(first))
                self.assertTrue(started.wait(3))
                decoder = paper.pool
                paper.choose("tide")
                paper.load_file(str(latest))
                self.assertIs(paper.pool, decoder)
                self.assertFalse(self.w.preferences.contains("ui/paperFile"))
            finally:
                release.set()
            self.wait_for(lambda: not paper.request, "Final choice was not applied")
            self.assertEqual(self.w.preferences.value("ui/paperFile"), str(latest))
            self.assertIsNotNone(paper.stream)
            paper.remove()
            self.wait_for(lambda: paper.pool is None, "Idle decoder was retained")

    def test_general_switch_changes_only_next_boot_and_updates_live_wallpaper(self):
        gpu = self.d.findChild(QCheckBox, "ui/gpu")
        current = os.environ.get("QT_WIDGETS_RHI")
        gpu.click()
        self.assertEqual(os.environ.get("QT_WIDGETS_RHI"), current)
        self.assertTrue(self.w.preferences.value("ui/gpu", False, type=bool))
        style = self.d.findChild(QComboBox, "wallpaperKind")
        style.setCurrentIndex(style.findData("aurora"))
        self.assertEqual(self.w.preferences.value("ui/paper"), "aurora")
        alpha = self.d.findChild(QSlider, "wallpaperStrength")
        alpha.setValue(59)
        self.assertEqual(self.w.preferences.value("ui/paperStrength", type=int), 59)
        self.assertTrue(self.w.paper.tick.isActive())
        self.w.hide()
        QTest.qWait(35)
        self.assertFalse(self.w.paper.tick.isActive())
        self.w.show()
        QTest.qWait(40)
        self.assertTrue(self.w.paper.tick.isActive())
        style.setCurrentIndex(style.findData("off"))
        self.assertFalse(self.w.paper.tick.isActive())

    def test_file_change_commit_only_if_valid_and_drop_decoder_on_remove(self):
        p = self.root / "sample.gif"
        p.write_bytes(base64.b64decode(GIF))
        picker = self.d.findChild(QPushButton, "wallpaperFile")
        with patch(
            "appearance.QFileDialog.getOpenFileName", return_value=(str(p), "gif")
        ):
            picker.click()
        self.wait_for(lambda: not self.w.paper.request, "Initial image was not loaded")
        self.assertEqual(self.w.preferences.value("ui/paperFile"), str(p))
        self.assertEqual(self.w.paper.kind, "file")
        self.w.paper.load_file(str(self.root / "gone.gif"))
        self.wait_for(lambda: not self.w.paper.request, "Missing file was not handled")
        self.assertTrue(self.w.paper.issue)
        self.assertEqual(self.w.preferences.value("ui/paperFile"), str(p))
        self.assertEqual(self.w.paper.kind, "file")
        self.d.findChild(QPushButton, "wallpaperRemove").click()
        self.assertFalse(self.w.preferences.contains("ui/paperFile"))
        self.assertFalse(self.w.paper.tick.isActive())
        self.assertIsNone(self.w.paper.stream)

    def test_autonomy_requires_explicit_consent_and_is_saved(self):
        self.d.jump("AI 管理")
        choices = {
            b.property("reviewChoice"): b
            for b in self.d.findChildren(QPushButton)
            if b.property("reviewChoice")
        }
        self.assertTrue(choices["manual"].isChecked())
        with patch.object(self.w, "ask", return_value=False):
            choices["autonomous"].click()
        self.assertEqual(self.w.ops.config["review_mode"], "manual")
        with patch.object(self.w, "ask", return_value=True):
            choices["autonomous"].click()
        self.assertEqual(self.w.ops.load("config", {})["review_mode"], "autonomous")
        self.assertFalse(self.w.ops.config["ai"])
        choices["assisted"].click()
        self.assertTrue(choices["assisted"].isChecked())

    def test_racing_wallpaper_changes_never_restore_discarded_file(self):
        paper = self.w.paper
        file = self.root / "local.gif"
        file.write_bytes(base64.b64decode(GIF))
        for _ in range(8):
            paper.load_file(str(file))
            paper.choose("tide")
        QTest.qWait(120)
        self.assertIsNone(paper.future)
        self.assertIsNone(paper.stream)
        self.assertEqual(paper.kind, "tide")
        self.assertFalse(self.w.preferences.contains("ui/paperFile"))
        paper.load_file(str(file))
        self.wait_for(lambda: not paper.request, "Animation did not start")
        self.assertIsNotNone(paper.stream, paper.issue)
        self.w.showMinimized()
        self.wait_for(
            lambda: not paper.poll.isActive() and not paper.tick.isActive(),
            "Animation did not pause",
        )
        self.assertFalse(paper.tick.isActive())
        self.assertFalse(paper.poll.isActive())
        self.w.showNormal()
        QTest.qWait(80)
        self.assertTrue(paper.tick.isActive() or paper.poll.isActive())
        paper.remove()

    def test_recovery_after_interrupted_first_paint(self):
        from appearance import protect_startup, finish_startup

        prefs = self.w.preferences
        prefs.setValue("ui/gpu", True)
        protect_startup(prefs, "d3d11")
        self.assertFalse(graphics_setup(prefs, {}, [], "win32"))
        protect_startup(prefs, "")
        self.assertFalse(prefs.value("ui/gpu", type=bool))
        self.assertTrue(prefs.value("ui/gpuRecovery", type=bool))
        prefs.setValue("ui/gpu", True)
        protect_startup(prefs, "d3d11")
        finish_startup(prefs)
        self.assertEqual(graphics_setup(prefs, {}, [], "win32"), "d3d11")
