"""Exercise the Actions Bash steps against an isolated local Git remote."""

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/sync.yml"


def inline_run(workflow, name):
    """Read the literal Bash run field of these known steps, not general YAML."""
    match = re.search(rf"(?m)^      - name: {re.escape(name)}\n((?:^        .+\n)+)", workflow)
    if match is None:
        return None
    block = match[1]
    command = re.search(r"(?m)^        run: (.*)$", block)
    if command is None:
        raise AssertionError(f"No run field in {name}.")
    if command[1] == "|":
        return textwrap.dedent(block[command.end() + 1:])
    return command[1]


class LocalRefresh:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.origin, self.writer, self.job = [self.root / name for name in ("origin.git", "writer", "job")]
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update({
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file", "LC_ALL": "C",
            "GITHUB_REF": "refs/heads/main", "FIXLOG_DEFAULT_BRANCH": "main",
        })
        self.git("init", "--bare", "--initial-branch=main", str(self.origin))
        self.git("clone", str(self.origin), str(self.writer))
        self.git("config", "user.name", "Fixture maintainer", cwd=self.writer)
        self.git("config", "user.email", "maintainer@example.invalid", cwd=self.writer)
        (self.writer / "data").mkdir()
        (self.writer / "README.md").write_text("Earlier view\n")
        (self.writer / "data/records.json").write_text("{}\n")
        self.git("add", "--all", cwd=self.writer)
        self.git("commit", "-m", "Initial journal", cwd=self.writer)
        self.git("push", cwd=self.writer)
        self.git("clone", str(self.origin), str(self.job))
        self.original = self.remote_head()
        self.workflow = WORKFLOW.read_text()
        guard = re.search(r"(?m)^          FIXLOG_CHECK_HEAD: &head_check \|\n((?:^            .+\n)+)", self.workflow)
        self.env["FIXLOG_CHECK_HEAD"] = textwrap.dedent(guard[1]) if guard else ""

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.root, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def remote_head(self):
        return self.git("--git-dir", str(self.origin), "rev-parse", "HEAD")

    def step(self, name, **overrides):
        bash = inline_run(self.workflow, name)
        if bash is None:
            raise AssertionError(f"Missing workflow step {name}.")
        return subprocess.run(["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", bash],
                              cwd=self.job, env={**self.env, **overrides}, capture_output=True, text=True)

    def early(self, **overrides):
        return self.step("Check current default head before generation", **overrides)

    def final(self, **overrides):
        return self.step("Commit completed refresh only if changed", **overrides)

    def advance(self, *, push=True):
        (self.writer / "human-change.txt").write_text("Intentional new work\n")
        self.git("add", "human-change.txt", cwd=self.writer)
        self.git("commit", "-m", "Advance default branch", cwd=self.writer)
        if push:
            self.git("push", cwd=self.writer)
        return self.git("rev-parse", "HEAD", cwd=self.writer)

    def generate(self):
        (self.job / "data/records.json").write_text('{"changed": true}\n')
        (self.job / "README.md").write_text("Refreshed view\n")


@unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("git"),
                     "workflow checks require Bash and Git")
class WorkflowRefresh(LocalRefresh, unittest.TestCase):
    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_stale(self, result, remote):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Stale refresh", result.stderr)
        self.assertIn(self.original, result.stderr)
        self.assertIn(remote, result.stderr)
        self.assertIn("Run workflow", result.stderr)
        self.assertNotIn("No generated changes", result.stdout)
        self.assertEqual(self.remote_head(), remote)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.job), self.original)

    def test_preflight_and_publish_use_the_same_guard_as_documented(self):
        guide = (WORKFLOW.parents[2] / "GUIDE.md").read_text()
        self.assertIn("FIXLOG_CHECK_HEAD: *head_check", self.workflow)
        command = 'bash -euo pipefail -c "$FIXLOG_CHECK_HEAD"'
        self.assertEqual(inline_run(self.workflow, "Check current default head before generation"), command)
        self.assertTrue(inline_run(self.workflow, "Commit completed refresh only if changed").startswith(command))
        self.assertLess(self.workflow.index("Check current default head before generation"),
                        self.workflow.index("Check the tool"))
        self.assertLess(self.workflow.index("Sync and verify"), self.workflow.index("FIXLOG_CHECK_HEAD: *head_check"))
        for line in self.env["FIXLOG_CHECK_HEAD"].splitlines():
            self.assertIn("               " + line, guide)

    def test_refresh_push_paths_cover_source_but_not_generated_outputs(self):
        block = re.search(r"(?m)^    paths:\n((?:^      - [^\n]+\n)+)", self.workflow)
        self.assertIsNotNone(block)
        paths = [item.strip("'\"") for item in re.findall(r"(?m)^      - ([^\n]+)", block[1])]
        self.assertEqual(paths, ["fixlog.json", ".github/workflows/sync.yml", "fixlog/**", "action.yml"])

    def test_current_noop_does_not_create_a_commit(self):
        self.assert_ok(self.early())
        result = self.final()
        self.assert_ok(result)
        self.assertIn("No generated changes to publish", result.stdout)
        self.assertEqual(self.remote_head(), self.original)

    def test_fresh_changed_refresh_only_commits_generated_files(self):
        self.assert_ok(self.early())
        self.generate()
        (self.job / "unrelated").write_text("Keep this local\n")
        self.assert_ok(self.final())
        self.assertNotEqual(self.remote_head(), self.original)
        self.assertEqual(self.git("rev-parse", "HEAD^", cwd=self.job), self.original)
        self.assertEqual(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD",
                                  cwd=self.job).splitlines(), ["README.md", "data/records.json"])
        self.assertFalse(self.git("ls-files", "--", "unrelated", cwd=self.job))

    def test_refresh_commit_keeps_the_successful_sync_summary(self):
        self.assert_ok(self.early())
        self.generate()
        lines = "Added: https://github.com/octo/one/issues/4\nNo longer counted: https://github.com/octo/two/issues/42"
        self.assert_ok(self.final(FIXLOG_SUMMARY=lines))
        self.assertEqual(self.git("log", "-1", "--format=%b", cwd=self.job), lines)

    def test_stale_at_start(self):
        remote = self.advance()
        self.assert_stale(self.early(), remote)

    def test_changed_remote_after_generation_is_not_a_noop(self):
        self.assert_ok(self.early())
        remote = self.advance()
        self.assert_stale(self.final(), remote)

    def test_changed_remote_after_generation_is_not_published(self):
        self.assert_ok(self.early())
        self.generate()
        remote = self.advance()
        self.assert_stale(self.final(), remote)
        self.assertFalse(self.git("diff", "--cached", "--name-only", cwd=self.job))

    def test_wrong_case_or_tag_ref_is_not_the_default_branch(self):
        for ref in ("refs/heads/Main", "refs/tags/main"):
            with self.subTest(ref=ref):
                result = self.early(GITHUB_REF=ref)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("not the exact default branch", result.stderr)
                self.assertNotIn("Stale refresh", result.stderr)

    def test_origin_can_change_default_branch_without_changing_the_sha(self):
        self.git("--git-dir", str(self.origin), "update-ref", "refs/heads/new-default", self.original)
        self.git("--git-dir", str(self.origin), "symbolic-ref", "HEAD", "refs/heads/new-default")
        result = self.early()
        self.assert_stale(result, self.original)
        self.assertIn("refs/heads/new-default", result.stderr)

    def test_failed_or_missing_head_lookup_is_not_staleness_or_success(self):
        self.git("--git-dir", str(self.origin), "symbolic-ref", "HEAD", "refs/heads/missing")
        for mode in ("missing", "unreachable"):
            with self.subTest(mode=mode):
                if mode == "unreachable":
                    self.git("remote", "set-url", "origin", str(self.root / "does-not-exist"), cwd=self.job)
                for step in (self.early, self.final):
                    result = step()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Could not verify origin's default head", result.stderr)
                    self.assertNotIn("Stale refresh", result.stderr)
                    self.assertNotIn("No generated changes", result.stdout)

    def test_normal_competing_push_after_the_check_is_not_overwritten(self):
        self.assert_ok(self.early())
        self.generate()
        competing = self.advance(push=False)
        wrapper = self.root / "commands"
        wrapper.mkdir()
        git, other = [shlex.quote(str(p)) for p in (shutil.which("git"), self.writer)]
        command = wrapper / "git"
        command.write_text(f'#!/bin/bash\nset -eu\nif [[ "$1" == push ]]; then\n'
                           f'  {git} -C {other} push origin main\nfi\nexec {git} "$@"\n')
        command.chmod(0o755)
        result = self.final(PATH=f"{wrapper}{os.pathsep}{self.env['PATH']}")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rejected", result.stderr)
        self.assertIn("Publication was not confirmed", result.stderr)
        self.assertIn("Run workflow", result.stderr)
        self.assertEqual(self.remote_head(), competing)
        self.assertNotEqual(self.git("rev-parse", "HEAD", cwd=self.job), competing)
