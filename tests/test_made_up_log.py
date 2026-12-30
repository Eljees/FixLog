"""A made-up log with every kind of record keeps its README, to the byte."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import re
import unittest

from fixlog.cli import main
from fixlog.model import CHANGE_STATES
from fixlog.render import RELATION_TEXTS

MADE_UP_LOG = Path(__file__).resolve().parent / "made_up_log"


class MadeUpLog(unittest.TestCase):
    def test_its_readme_is_the_one_that_fixlog_writes(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--root", str(MADE_UP_LOG), "check"]), 0)

    def test_no_link_leads_to_a_real_person(self):
        """GitHub refuses a user name with two hyphens in a row, so nobody can have these names."""
        readme = (MADE_UP_LOG / "README.md").read_text(encoding="utf-8")
        owners = set(re.findall(r"https://github\.com/([\w-]+)", readme)) - {"jguida941"}
        self.assertEqual([owner for owner in owners if "--" not in owner], [])

    def test_it_has_a_change_in_every_state_and_with_every_kind_of_link(self):
        readme = (MADE_UP_LOG / "README.md").read_text(encoding="utf-8")
        for text in [
            *RELATION_TEXTS.values(),
            *(state.description for state in CHANGE_STATES.values()),
        ]:
            with self.subTest(text=text):
                self.assertRegex(readme, rf"[:;] {text}[;.]")


if __name__ == "__main__":
    unittest.main()
