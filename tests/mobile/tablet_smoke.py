"""Opt-in Android smoke checks. Run on a dedicated USB test device, not a personal session.

Open the Servers page with one connected Demo-USB fixture and two simulated GPUs,
one idle. Set ADB to the path of adb if necessary, then run this file directly.
The script only navigates RemoteAnything and restores it from picture-in-picture.
"""
import os
import re
import subprocess
import time
import unittest
from xml.etree import ElementTree


PACKAGE = "io.remoteanything.mobile"


def shell(*args, transport="shell"):
    return subprocess.check_output(
        [os.environ.get("ADB", "adb"), "-d", transport, *map(str, args)], timeout=15
    ).decode("utf-8", "replace")


def check_focus():
    active = [s for s in shell("dumpsys", "window").splitlines() if "mCurrentFocus=" in s]
    if not any(PACKAGE + "/" in s for s in active):
        raise RuntimeError("RemoteAnything must have input focus")


def page():
    check_focus()
    xml = shell("uiautomator", "dump", "/dev/tty", transport="exec-out")
    start, end = xml.index("<?xml"), xml.index("</hierarchy>")
    tree = ElementTree.fromstring(xml[start : end + len("</hierarchy>")])
    return [n for n in tree.iter("node") if n.get("package") == PACKAGE]


def bounds(node):
    return tuple(map(int, re.findall(r"-?\d+", node.attrib["bounds"])))


def tap(nodes, name):
    matches = [n for n in nodes if name in (n.get("text"), n.get("content-desc"))]
    if len(matches) != 1:
        raise AssertionError(f"Expected one visible {name} control")
    l, t, r, b = bounds(matches[0])
    check_focus()
    shell("input", "tap", (l + r) // 2, (t + b) // 2)


def wait_for_mode(mode):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if any(PACKAGE in s and f"mode={mode}" in s
               for s in shell("dumpsys", "activity", "activities").splitlines()):
            return
        time.sleep(.18)
    raise AssertionError(f"Did not enter {mode}")


class TabletSmoke(unittest.TestCase):
    def setUp(self):
        self.home = page()
        names = [n.get("text") for n in self.home]
        if "Demo-USB" not in names or "1 / 1 台" not in names:
            self.fail("Start from the server list with only the Demo-USB fixture connected")

    def test_filter_count(self):
        tap(self.home, "GPU 雷达")
        try:
            tap(page(), "空闲")
            filtered = page()
            labels = [n.get("text", "") for n in filtered]
            rows = [s for s in labels if re.match(r"GPU \d+\s+·", s)]
            self.assertEqual(len(rows), 1)
            summary = next(s for s in labels if s.startswith("匹配"))
            self.assertRegex(summary, r"匹配\s+1\b")
        finally:
            tap(page(), "全部")
            tap(page(), "服务器")

    def test_picture_in_picture_roundtrip(self):
        tap(self.home, "Demo-USB")
        try:
            tap(page(), "小窗")
            try:
                wait_for_mode("pinned")
            finally:
                shell("am", "start", "-W", "-n", PACKAGE + "/.MainActivity")
            wait_for_mode("fullscreen")
            restored = page()
            self.assertIn("在线", [n.get("text") for n in restored])
            root = next(n for n in restored if n.get("resource-id") == "android:id/content")
            # Before edge-to-edge enforcement the app already sits inside the system bars.
            if int(shell("getprop", "ro.build.version.sdk")) < 35:
                left, top, right, bottom = bounds(root)
                self.assertEqual(bounds(root[0][0])[:3], (left, top, right))
                self.assertEqual(bounds(root[0][-1])[3], bottom)
        finally:
            tap(page(), "返回服务器列表")


if __name__ == "__main__":
    unittest.main(verbosity=2)
