"""The setup that GUIDE.md asks people to paste has to work as printed."""
import json
import re
import textwrap
import unittest
from pathlib import Path

from fixlog.model import configuration

GUIDE = (Path(__file__).resolve().parents[1] / "GUIDE.md").read_text(encoding="utf-8")


def code_block(language):
    return textwrap.dedent(re.search(rf"(?ms)^ *```{language}\n(.*?)^ *```$", GUIDE)[1])


class Guide(unittest.TestCase):
    def test_the_settings_file_is_accepted(self):
        self.assertEqual(configuration(json.loads(code_block("json")))["user"], "your-login")

    def test_the_workflow_is_short_and_lets_the_action_do_the_work(self):
        workflow = code_block("yaml")
        self.assertLessEqual(len(workflow.splitlines()), 22)
        self.assertIn("contents: write", workflow)
        self.assertIn("if: github.ref_name == github.event.repository.default_branch", workflow)
        self.assertRegex(workflow, r"uses: jguida941/FixLog@[0-9a-f]{40}\n +with:\n +commit: true\n")
        self.assertNotIn("run:", workflow)

    def test_the_command_and_the_workflow_use_the_same_revision(self):
        pins = re.findall(r"jguida941/FixLog(?:\.git)?@([0-9a-f]{40})", GUIDE)
        self.assertEqual((len(pins), len(set(pins))), (2, 1))


if __name__ == "__main__":
    unittest.main()
