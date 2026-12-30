"""The setup that GUIDE.md asks people to paste has to work as printed."""
import re
import textwrap
import unittest
from pathlib import Path

from fixlog.model import validated_config
from fixlog.workflow_settings import SETTING_PARSERS

GUIDE = (Path(__file__).resolve().parents[1] / "GUIDE.md").read_text(encoding="utf-8")


def code_blocks(language):
    """The guide's code blocks in this language, without the indentation of the list they stand in."""
    return [textwrap.dedent(block) for block in re.findall(rf"(?ms)^ *```{language}\n(.*?)^ *```$", GUIDE)]


class Guide(unittest.TestCase):
    def setUp(self):
        self.whole_workflow, self.job_with_own_steps = code_blocks("yaml")

    def test_the_workflow_is_one_short_file_that_only_calls_fixlog(self):
        self.assertLessEqual(len(self.whole_workflow.splitlines()), 20)
        self.assertIn("permissions:\n  contents: write\n", self.whole_workflow)
        self.assertRegex(self.whole_workflow, r"    uses: jguida941/FixLog/\.github/workflows/fixlog\.yml@[0-9a-f]{40}\n    with:\n")
        self.assertNotIn("steps:", self.whole_workflow)

    def test_the_workflow_shows_every_setting_with_a_value_that_works(self):
        shown_values = dict(re.findall(r"(?m)^      (?:# )?(\w+): (.+)$", self.whole_workflow))
        self.assertEqual(set(shown_values), set(SETTING_PARSERS))
        validated_config({"version": 1, "entries": [], "exclude": [],
                          **{name: SETTING_PARSERS[name](text) for name, text in shown_values.items()}})

    def test_the_table_explains_every_setting(self):
        self.assertEqual(set(re.findall(r"(?m)^\| `(\w+)` \|", GUIDE)), set(SETTING_PARSERS))

    def test_a_job_with_own_steps_lets_the_action_commit(self):
        self.assertIn("if: github.ref_name == github.event.repository.default_branch", self.job_with_own_steps)
        self.assertRegex(self.job_with_own_steps, r"uses: jguida941/FixLog@[0-9a-f]{40}\n +with:\n +commit: true\n")

    def test_the_workflows_and_the_command_use_the_same_revision(self):
        revisions = re.findall(r"jguida941/FixLog\S*@([0-9a-f]{40})", GUIDE)
        self.assertEqual((len(revisions), len(set(revisions))), (3, 1))


if __name__ == "__main__":
    unittest.main()
