import unittest

from fixlog.model import (
    CHANGE_STATES,
    STATES_COMPARED_WITH_DEFAULT_BRANCH,
    STATES_ON_DEFAULT_BRANCH,
    label_and_date,
)


class Rules(unittest.TestCase):
    def setUp(self):
        self.issue = "example/app#4"
        self.pr = "example/app!9"
        self.entry = {
            "issue": self.issue,
            "title": "Wrong total",
            "implementations": [{"ref": self.pr, "relation": "full"}],
        }
        self.state = {
            "repos": {"example/app": {"id": 23, "fork": False}},
            "items": {
                self.issue: {"own": True, "state": "closed", "date": "2026-01-01"},
                self.pr: {
                    "own": True,
                    "state": "merged-default",
                    "date": "2026-01-02",
                    "sha": "a" * 40,
                },
            },
        }

    def answer(self):
        return label_and_date(self.entry, self.state)[0]

    def test_other_authors_merge(self):
        self.state["items"][self.pr]["own"] = False
        self.assertEqual(self.answer(), "Reported")
        self.state["items"][self.pr]["own"] = True
        self.assertEqual(self.answer(), "Merged")

    def test_which_states_are_on_the_default_branch(self):
        # Which changes count as a fix is a separate choice, so a new rank must not move any of these.
        self.assertEqual(
            {state: meaning.on_default_branch for state, meaning in CHANGE_STATES.items()},
            {
                "merged-default": True,
                "default": True,
                "merged-not-contained": False,
                "other": False,
                "open": None,
                "closed-unmerged": None,
                "merged-other": None,
            },
        )
        self.assertEqual(STATES_ON_DEFAULT_BRANCH, {"merged-default", "default"})
        self.assertEqual(
            STATES_COMPARED_WITH_DEFAULT_BRANCH,
            {"merged-default", "default", "merged-not-contained", "other"},
        )

    def test_unrelated_merge(self):
        self.entry["implementations"][0]["relation"] = "reference"
        self.assertEqual(self.answer(), "Reported")

    def test_partial_and_fork(self):
        self.entry["implementations"][0]["relation"] = "partial"
        self.assertEqual(self.answer(), "Partial contribution")
        self.state["repos"]["example/app"]["fork"] = True
        self.assertEqual(self.answer(), "In fork")

    def test_revert_is_not_another_authors_fix(self):
        rev = "example/app!14"
        self.entry["implementations"][0]["reverted_by"] = rev
        self.state["items"][rev] = {
            "own": False,
            "state": "merged-default",
            "date": "2026-02-02",
            "sha": "b" * 40,
        }
        self.assertEqual(self.answer(), "Reverted")
        self.state["items"][rev]["state"] = "closed-unmerged"
        self.assertEqual(self.answer(), "Merged")

    def test_a_commit_on_the_default_branch_can_revert_a_fix(self):
        revert = "example/app@" + "b" * 40
        self.entry["implementations"][0]["reverted_by"] = revert
        self.state["items"][revert] = {
            "own": False,
            "state": "default",
            "date": "2026-02-02",
            "sha": "b" * 40,
        }
        self.assertEqual(self.answer(), "Reverted")

    def test_the_date_is_that_of_the_latest_full_fix(self):
        commit = "example/app@" + "b" * 40
        self.entry["implementations"].append({"ref": commit, "relation": "full"})
        self.state["items"][commit] = {
            "own": True,
            "state": "default",
            "date": "2026-01-01",
            "sha": "b" * 40,
        }
        self.assertEqual(label_and_date(self.entry, self.state), ("Merged", "2026-01-02"))
