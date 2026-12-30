"""What README.md and GUIDE.md ask people to paste has to work as printed, and their links have to lead somewhere."""

import re
import textwrap
import unittest
from pathlib import Path

from fixlog.model import validated_config
from fixlog.workflow_settings import SETTING_PARSERS

ROOT = Path(__file__).resolve().parents[1]
README, GUIDE = [(ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "GUIDE.md")]


def code_blocks(language, markdown):
    """The code blocks in this language, without the indentation of the list they stand in."""
    return [
        textwrap.dedent(block)
        for block in re.findall(rf"(?ms)^ *```{language}\n(.*?)^ *```$", markdown)
    ]


def heading_anchors(markdown):
    """The anchors that GitHub gives to the headings."""
    text = re.sub(r"(?ms)^ *```.*?^ *```$", "", markdown)
    return {
        re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        for heading in re.findall(r"(?m)^#+ (.+)$", text)
    }


class Guide(unittest.TestCase):
    def setUp(self):
        [self.whole_workflow] = code_blocks("yaml", README)
        [self.every_setting, self.job_with_own_steps] = code_blocks("yaml", GUIDE)

    def test_the_workflow_is_one_short_file_that_only_calls_fixlog(self):
        self.assertLessEqual(len(self.whole_workflow.splitlines()), 20)
        self.assertIn("permissions:\n  contents: write\n", self.whole_workflow)
        self.assertRegex(
            self.whole_workflow,
            r"    uses: jguida941/FixLog/\.github/workflows/fixlog\.yml@[0-9a-f]{40}\n    with:\n",
        )
        self.assertNotIn("steps:", self.whole_workflow)

    def test_the_workflow_runs_after_a_changed_setting_but_not_after_its_own_commit(self):
        [paths] = re.findall(r"(?m)^    paths: \[(.+)\]$", self.whole_workflow)
        self.assertEqual(paths.split(", "), ["fixlog.json", ".github/workflows/fixlog.yml"])

    def test_the_example_shows_every_setting_with_a_value_that_works(self):
        shown_values = dict(re.findall(r"(?m)^  (\w+): (.+)$", self.every_setting))
        self.assertEqual(set(shown_values), set(SETTING_PARSERS))
        validated_config(
            {
                "version": 1,
                "entries": [],
                "exclude": [],
                **{name: SETTING_PARSERS[name](text) for name, text in shown_values.items()},
            }
        )

    def test_a_setting_of_the_workflow_is_one_that_the_example_shows_too(self):
        [setting] = re.findall(r"(?m)^    with:\n  ( +\w+: .+)\n\Z", self.whole_workflow)
        self.assertIn(f"\n  {setting.strip()}\n", self.every_setting)

    def test_the_table_explains_every_setting(self):
        self.assertEqual(set(re.findall(r"(?m)^\| `(\w+)` \|", GUIDE)), set(SETTING_PARSERS))

    def test_a_job_with_own_steps_lets_the_action_commit(self):
        self.assertIn(
            "if: github.ref_name == github.event.repository.default_branch", self.job_with_own_steps
        )
        self.assertRegex(
            self.job_with_own_steps,
            r"uses: jguida941/FixLog@[0-9a-f]{40}\n +with:\n +commit: true\n",
        )

    def test_the_workflows_and_the_command_use_the_same_revision(self):
        revisions = re.findall(r"jguida941/FixLog\S*@([0-9a-f]{40})", README + GUIDE)
        self.assertEqual((len(revisions), len(set(revisions))), (3, 1))

    def test_links_between_the_two_files_lead_to_a_heading(self):
        links = re.findall(r"\]\((README\.md|GUIDE\.md)#([^)]+)\)", README + GUIDE)
        self.assertGreater(len(links), 6)
        anchors = {"README.md": heading_anchors(README), "GUIDE.md": heading_anchors(GUIDE)}
        for file, anchor in links:
            with self.subTest(file=file, anchor=anchor):
                self.assertIn(anchor, anchors[file])

    def test_the_example_table_has_the_columns_that_fixlog_writes(self):
        [columns] = re.findall(r"(?m)^\| Date \|.+\n\| --- .+\n", README)
        self.assertIn(columns, (ROOT / "tests/made_up_log/README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
