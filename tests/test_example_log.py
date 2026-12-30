"""A made-up log with every kind of record keeps its README, to the byte."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import unittest

from fixlog.cli import main
from fixlog.model import CHANGE_STATES
from fixlog.render import RELATION_TEXTS

EXAMPLE_LOG = Path(__file__).resolve().parent / "example_log"


class ExampleLog(unittest.TestCase):
    def test_its_readme_is_the_one_that_fixlog_writes(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--root", str(EXAMPLE_LOG), "check"]), 0)

    def test_it_has_a_change_in_every_state_and_with_every_kind_of_link(self):
        readme = (EXAMPLE_LOG / "README.md").read_text(encoding="utf-8")
        for text in [
            *RELATION_TEXTS.values(),
            *(state.description for state in CHANGE_STATES.values()),
        ]:
            with self.subTest(text=text):
                self.assertRegex(readme, rf"[:;] {text}[;.]")


if __name__ == "__main__":
    unittest.main()
