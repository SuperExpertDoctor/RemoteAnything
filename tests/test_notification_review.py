"""Exercise desktop delivery and incident review without a tray, SSH or user settings."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QPlainTextEdit, QPushButton

from app import Node, Window, application
from desktop import Tray
from fleet import Server
from i18n import select_language
from notifications import Event, GitStatus, SSHStatus, alert, git_alert, notify
from ops import domain, store
from ops.engine import Engine, State
from ops.overview import RuleToggle
from preferences import Preferences


class DesktopIncidents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        w = self.w = Window(self.root, self.root)
        w.timer.stop()
        w.clock.stop()
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.resize(1290, 870)
        self.n = Node(Server("Lab 7", "192.0.2.71", "trainer"))
        w.nodes.append(self.n)
        w.tray = Mock()
        w.show()
        self.app.processEvents()
        self.addCleanup(self.close)
        tray = patch(
            "notifications.QSystemTrayIcon.supportsMessages", return_value=True
        )
        tray.start()
        self.addCleanup(tray.stop)

    def close(self):
        self.w.tray = None
        self.w.exit_app()
        self.w.deleteLater()
        self.app.processEvents()
        select_language("zh")

    def drain(self):
        until = time.monotonic() + 4
        while self.w.ops.busy and time.monotonic() < until:
            self.app.processEvents()
            self.w.ops.drain()
            QTest.qWait(5)
        self.assertFalse(self.w.ops.busy)
        for _ in range(3):
            self.app.processEvents()

    def incident(self, rid="a", status="待复核"):
        rule = dict(domain.rule(), enabled=True)
        now = time.time()
        event = dict(
            id=rid,
            status=status,
            stamp=now,
            since=now - 120,
            pid=17,
            uid=1001,
            start=123,
            boot="boot",
            member="member",
            scope="job",
            title=rule["name"],
            task="experiment.py",
            rules=[rule],
            data={"rss": 36.4},
            trend=[[now - 120, 33], [now, 36.4]],
        )
        store.record(self.w.ops.db(self.n), rid, "异常触发", event=event)
        return event

    def tray_click(self):
        Tray.open_notifications(
            SimpleNamespace(w=self.w, restore=self.w.restore_window)
        )
        self.drain()

    def test_legacy_switch_is_migrated_and_new_settings_are_independent(self):
        self.w.ops.save("config", {"popup": False})
        after = Engine(self.w, self.root)
        try:
            self.assertFalse(after.config["system_popup"])
            self.assertFalse(after.config["popup"])
        finally:
            after.shutdown()
        dialog = Preferences(self.w)
        for key in ("popup", "system_private"):
            dialog.findChild(QCheckBox, "ops/" + key).click()
        dialog.deleteLater()
        after = Engine(self.w, self.root)
        try:
            self.assertFalse(after.config["popup"])
            self.assertTrue(after.config["system_popup"])
            self.assertTrue(after.config["system_private"])
        finally:
            after.shutdown()

    def test_foreground_minimized_and_tray_delivery_is_exclusive(self):
        w, n = self.w, self.n
        notify(w, n, Event.GPU, "GPU 1", "idle")
        toast = w.notice.toast
        self.assertTrue(toast.isVisible())
        self.assertEqual(toast.progress.maximum(), 5000)
        self.assertEqual(w.width() - toast.geometry().right(), 17)
        w.showMinimized()
        self.app.processEvents()
        self.assertIsNone(w.notice.toast)
        w.tray.showMessage.assert_not_called()
        w.ops.configure(popup=False, system_private=True)
        git_alert(w, n, GitStatus.PUSH, "secret-project", "private-branch")
        w.tray.showMessage.assert_called_once()
        title, body, _ = w.tray.showMessage.call_args.args
        self.assertIn("推送成功", title)
        self.assertNotIn(n.server.name, title + body)
        self.assertNotIn("secret-project", title + body)
        self.assertNotIn("private-branch", title + body)
        self.assertIn("secret-project", w.notice.entries[0].text())
        w.hide()
        alert(w, "ssh", ["ok"], n, status=SSHStatus.CONNECTED)
        self.assertEqual(w.tray.showMessage.call_count, 2)
        self.assertNotIn(n.server.host, str(w.tray.showMessage.call_args))
        w.ops.configure(system_popup=False)
        notify(w, n, Event.DISK, "/", "disk")
        w.showNormal()
        notify(w, n, Event.EXIT, "process", "exit")
        self.assertEqual(w.tray.showMessage.call_count, 2)
        self.assertIsNone(w.notice.toast)
        self.assertEqual(w.notice.unread, 5)
        self.tray_click()
        self.assertTrue(w.notice.panel.isVisible())
        self.assertEqual(w.notice.unread, 5)

    def test_hover_dismiss_and_click_leave_review_independent_of_read(self):
        w, n = self.w, self.n
        self.incident()
        notify(w, n, Event.POLICY, "rule", "first", "a")
        card = w.notice.toast
        self.app.sendEvent(card, QEnterEvent(QPointF(1, 1), QPointF(), QPointF()))
        self.assertTrue(card.paused)
        before = card.remaining
        card.last -= 7
        card.count()
        self.assertEqual(card.remaining, before)
        self.app.sendEvent(card, QEvent(QEvent.Leave))
        self.assertFalse(card.paused)
        next(
            b for b in card.findChildren(QPushButton) if b.accessibleName() == "关闭"
        ).click()
        self.assertIsNone(w.notice.toast)
        self.assertEqual(w.notice.unread, 1)
        notify(w, n, Event.POLICY, "rule", "updated", "a")
        card = w.notice.toast
        QTest.mouseClick(card.body, Qt.LeftButton)
        self.drain()
        self.assertEqual(w.notice.unread, 0)
        self.assertEqual(w.page, 13)
        self.assertEqual(w.ops.view.current["id"], "a")
        self.assertEqual(w.ops.view.current["status"], "待复核")

    def test_exact_tray_target_and_dedup_per_event_kind_and_endpoint(self):
        w, n = self.w, self.n
        self.incident("a")
        self.incident("b")
        w.hide()
        for _ in range(2):
            notify(w, n, Event.POLICY, "rule", "evidence", "a")
        notify(w, n, Event.ANALYSIS, "AI", "result", "a")
        self.assertEqual(w.notice.unread, 2)
        w.tray.showMessage.assert_called_once()
        self.tray_click()
        self.assertFalse(w.isMinimized())
        self.assertTrue(w.isVisible())
        self.assertEqual(w.ops.view.current["id"], "a")
        self.assertEqual(w.ops.view.current["status"], "待复核")
        self.assertEqual(w.notice.unread, 1)
        notify(w, n, Event.POLICY, "rule", "evidence", "a")
        self.assertIsNone(w.notice.toast)
        self.assertEqual(w.notice.unread, 1)
        w.notice.entries[-1].created -= 601
        w.notice.open()
        notify(w, n, Event.POLICY, "rule", "evidence", "a")
        self.assertEqual(w.notice.panel.listing.count(), 2)
        self.assertEqual(w.notice.unread, 2)
        other = Node(Server("Lab 8", "192.0.2.72", "trainer"))
        w.nodes.append(other)
        notify(w, other, Event.POLICY, "rule", "evidence", "a")
        self.assertEqual(w.notice.unread, 3)
        self.assertEqual(w.notice.panel.listing.count(), 3)

    def test_ai_requires_category_ai_and_current_channel(self):
        w, n = self.w, self.n
        w.hide()
        w.ops.configure(ai_popup=True, system_popup=False)
        notify(w, n, Event.ANALYSIS, "AI", "result", "a")
        w.ops.configure(ai_popup=False, system_popup=True)
        notify(w, n, Event.ANALYSIS, "AI", "result", "b")
        w.ops.configure(ai_popup=True)
        w.preferences.setValue("notify/ANALYSIS", False)
        notify(w, n, Event.ANALYSIS, "AI", "result", "c")
        self.assertEqual(w.notice.unread, 2)
        w.tray.showMessage.assert_not_called()
        w.preferences.setValue("notify/ANALYSIS", True)
        notify(w, n, Event.ANALYSIS, "AI", "result", "d")
        w.tray.showMessage.assert_called_once()

    def test_overview_uses_real_rule_scope_and_fresh_complete_samples(self):
        w, n = self.w, self.n
        rules = [domain.rule(), dict(domain.rule(), server="elsewhere", enabled=True)]
        w.ops.set_rules(rules)
        w.activate(n, 13)
        self.drain()
        page = w.ops.view
        self.assertFalse(page.split.isVisible())
        overview = page.overview
        self.assertEqual(overview.title.text(), "尚未启用监测规则")
        self.assertEqual(overview.totals[0].text(), "0 / 1")
        switch = next(b for b in overview.findChildren(RuleToggle) if b.isVisible())
        switch.click()
        self.assertEqual(overview.title.text(), "未连接")
        n.state = "在线"
        state = w.ops.states[n] = State(w.log_key(n), generation=n.generation)
        overview.refresh()
        self.assertEqual(overview.title.text(), "等待服务器采样")
        state.touched = time.time()
        state.frame = dict(complete=True, boot="boot")
        item = dict(key="job", rss=1024)
        state.groups = {"job": [item], "pid": [item]}

        def sample():
            list(
                state.policy.evaluate(
                    state.groups, w.ops.rules_for(n), [], time.time(), 5
                )
            )
            page.update_target()

        sample()
        self.assertEqual(overview.title.text(), "暂未发现异常")
        self.assertEqual(overview.valid.text(), "1 / 1")
        item["rss"] = None
        sample()
        self.assertEqual(overview.title.text(), "采样覆盖不完整")
        state.groups["job"] = []
        sample()
        self.assertEqual(overview.title.text(), "等待匹配对象")
        state.touched -= 100
        overview.refresh()
        self.assertEqual(overview.title.text(), "样本已过期")
        state.error = "connection lost"
        state.frame = {}
        overview.refresh()
        self.assertEqual(overview.title.text(), "采样失败")
        self.assertEqual(overview.counts.text(), "—")

    def test_toggle_never_skips_stop_opt_in(self):
        w, n = self.w, self.n
        w.ops.set_rules([domain.rule(action="stop")])
        w.activate(n, 13)
        self.drain()
        switch = next(
            b for b in w.ops.view.overview.findChildren(RuleToggle) if b.isVisible()
        )
        with patch.object(w, "ask", return_value=False) as confirm:
            switch.click()
        confirm.assert_called_once()
        self.assertFalse(switch.isChecked())
        self.assertFalse(w.ops.rules[0]["enabled"])

    def test_narrow_overview_and_long_notifications_keep_actions_in_bounds(self):
        w, n = self.w, self.n
        select_language("en")
        w.resize(880, 620)
        title = "x" * 80
        w.ops.set_rules([domain.rule(name=title)])
        w.activate(n, 13)
        self.drain()
        overview = w.ops.view.overview
        self.assertEqual(overview.horizontalScrollBar().maximum(), 0)
        switch = next(b for b in overview.findChildren(RuleToggle) if b.isVisible())
        self.assertIn(title, switch.accessibleName())
        self.assertLess(
            switch.mapTo(overview, switch.rect().topRight()).x(), overview.width()
        )
        notify(w, n, Event.POLICY, title, "🔬" * 100, "a")
        self.drain()
        toast = w.notice.toast
        self.assertLessEqual(toast.width(), 390)
        self.assertEqual(toast.title.accessibleName(), title)
        self.assertNotEqual(toast.title.text(), title)
        self.assertLessEqual(len(toast.body.text().splitlines()), 2)
        self.assertEqual(w.width() - toast.geometry().right(), 17)

    def test_real_policy_notification_is_published_after_evidence_commit(self):
        w, n = self.w, self.n
        n.state = "在线"
        state = w.ops.states[n] = State(w.log_key(n), generation=n.generation)
        rule = dict(domain.rule(hold=5), enabled=True)
        job = dict(key="target", name="task", member="person", pid=15, rss=40 * 1024)
        for t in (100, 105):
            events = state.policy.evaluate({"job": [job]}, [rule], [], t, 5)
            w.ops.apply_rules(n, state, events)
        self.assertFalse(w.notice.entries)
        self.drain()
        item = w.notice.entries[0]
        self.assertEqual(item.repository, rule["name"])
        self.assertIn("40.00 GiB", item.detail)
        self.assertIn("32 GiB", item.detail)
        self.assertEqual(item.event_id, store.investigate(w.ops.db(n))[0][0]["id"])

    def test_review_note_persists_and_filters_do_not_show_an_unrelated_case(self):
        w, n = self.w, self.n
        self.incident()
        w.resize(880, 620)
        n.review_selected = "removed"
        w.activate(n, 13)
        self.drain()
        v = w.ops.view
        self.assertIsNone(v.current)
        self.assertFalse(v.panel.isVisible())
        self.assertIn("清理", v.note.text())
        v.update_rows()
        self.drain()
        self.assertIsNone(v.current)
        v.open_item(v.rows.item(0))
        self.drain()
        self.assertTrue(v.panel.isVisible())
        self.assertFalse(v.note.isVisible())
        self.assertFalse(v.master.isVisible())

        def submit():
            p = self.app.activeModalWidget()
            p.findChild(QPlainTextEdit).setPlainText("Checked locally.")
            next(
                b for b in p.findChildren(QPushButton) if b.text() == "确认复核"
            ).click()

        QTimer.singleShot(25, submit)
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(lambda: self.app.activeModalWidget().reject())
        timeout.start(3500)
        with patch.object(w.ops, "finish") as stop:
            v.review(v.current)
            stop.assert_not_called()
        timeout.stop()
        self.drain()
        self.assertEqual(v.current["status"], "已复核")
        path = w.ops.db(n)
        self.assertEqual(store.case_log(path, "a")[0]["outcome"], "Checked locally.")
        self.assertFalse(store.claim(path, "a", False, 17))
        store.record(path, "a", "条件已解除", status="已恢复")
        self.assertEqual(store.investigate(path)[0][0]["status"], "已复核")
        v.back_to_list()
        v.filter(1)
        self.drain()
        self.assertTrue(v.clear_filter.isVisible())
        self.assertFalse(v.panel.isVisible())
        self.assertIsNone(v.current)
        v.unfilter()
        self.drain()
        self.assertEqual(v.rows.count(), 1)

    def test_review_refuses_stale_evidence_pending_exit_and_deleted_events(self):
        path = self.w.ops.db(self.n)
        event = self.incident()
        store.record(path, "a", "规则命中变化", event=dict(event, data={"rss": 80}))
        self.assertFalse(store.mark_reviewed(path, event, "stale"))
        self.assertFalse(store.mark_reviewed(path, dict(event, id="missing"), "gone"))
        for status in ("等待退出", "核验中", "已恢复", "已结束"):
            item = self.incident(status, status)
            self.assertFalse(store.mark_reviewed(path, item, "ineligible"))
        self.assertTrue(store.claim(path, "a", False, 17))
        self.assertFalse(
            store.mark_reviewed(path, dict(event, data={"rss": 80}), "too late")
        )
