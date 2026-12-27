"""Exercise the same allowlisted worktree requests on disposable Git repositories."""

import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from gitgraph.worktree import dispatch, WRITE


@unittest.skipUnless(shutil.which("git"), "requires Git")
class Worktree(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo).decode().strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.base = {"path": str(self.repo)}
        self.path = "--all 中文.md"
        (self.repo / self.path).write_text("alpha\n")

    def snap(self):
        return dispatch(dict(self.base, action="status"))

    def act(self, action, **kwargs):
        return dispatch(
            dict(
                self.base,
                action=action,
                stamp=self.snap()["stamp"],
                writable=True,
                **kwargs
            )
        )

    def test_default_deny(self):
        for action in list(WRITE) + ["run", "shell", "git"]:
            with self.assertRaisesRegex(ValueError, "只读"):
                dispatch(dict(self.base, action=action))
        with self.assertRaises(ValueError):
            self.act("run", name="log")
        with self.assertRaises(ValueError):
            self.act("stage", paths=["../other"])
        with self.assertRaises(ValueError):
            self.act("tag", name="--help")
        self.assertEqual(self.snap()["files"], [["??", self.path]])

    def test_stage_commit_switch_merge_rollback(self):
        self.assertIn(
            "+alpha", self.act("diff", paths=[self.path], untracked=True)["diff"]
        )
        self.act("stage", paths=[self.path])
        self.assertIn("+alpha", self.act("staged-diff", paths=[self.path])["diff"])
        self.act("unstage", paths=[self.path])
        self.act("stage", paths=[self.path])
        self.act("commit", message="first")
        self.assertEqual(self.snap()["files"], [])
        self.act("branch", name="new/v1")
        self.act("switch", name="new/v1")
        (self.repo / self.path).write_text("next\n")
        self.act("stage", paths=[self.path])
        self.act("unstage", paths=[self.path])
        self.act("stash", message="experiment")
        self.assertEqual(len(self.snap()["stashes"]), 1)
        self.act("pop", stash=0)
        self.act("stage", paths=[self.path])
        self.act("commit", message="next")
        sha = self.snap()["head"]
        self.act("tag", name="t1", oid=sha)
        self.act("switch", name="main")
        self.act("merge", name="new/v1")
        self.assertEqual(self.snap()["head"], sha)
        self.act("rename-branch", name="new/v1", new="stable")
        self.act("delete-branch", name="stable")
        self.act("delete-tag", name="t1")
        self.act("revert", oid=sha)
        self.assertEqual((self.repo / self.path).read_text(), "alpha\n")

    def test_further_external_changes_invalidate_confirmation(self):
        stamp = self.snap()["stamp"]
        (self.repo / self.path).write_text("new external changes\n")
        with self.assertRaisesRegex(ValueError, "工作区已变化"):
            dispatch(
                dict(
                    self.base,
                    action="stage",
                    paths=[self.path],
                    stamp=stamp,
                    writable=True,
                )
            )
