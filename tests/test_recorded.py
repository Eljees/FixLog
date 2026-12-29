"""Compare the fake GitHub in these tests with answers that GitHub really gave (recorded.json)."""

import json
from pathlib import Path
import unittest

from tests import test_closing as fixture
from tests.test_cli import REPO
from tests.test_maintainer_link import MaintainerAPI

RECORDED = json.loads((Path(__file__).parent/"recorded.json").read_text(encoding="utf-8"))


class Recorded(unittest.TestCase):
    save = fixture.Closure.save
    cli = fixture.Closure.cli
    outputs = fixture.Closure.outputs
    setUp = fixture.Closure.setUp

    def assert_same_shape(self, real, fake, where):
        if isinstance(real, dict):
            self.assertIsInstance(fake, dict, where)
            for key, value in real.items():
                self.assertIn(key, fake, where)
                self.assert_same_shape(value, fake[key], f"{where}.{key}")
        elif real is not None and fake is not None:
            self.assertIs(type(fake), type(real), where)

    def test_the_fake_answers_have_the_recorded_fields_and_types(self):
        fake = MaintainerAPI()
        events = {event["event"]: event for event in fake.events}
        crossed = dict(events["cross-referenced"], created_at=events["closed"]["created_at"])
        for name, answer in (("issue", fake.issues[4]), ("pull", fake.pulls[9]),
                             ("closed", events["closed"]), ("cross-referenced", crossed)):
            with self.subTest(name):
                self.assert_same_shape(RECORDED[name], answer, name)

    def test_a_commit_closing_counts_with_the_two_times_github_recorded(self):
        # GitHub stamped this issue at 20:19:23 and its closing event at 20:19:24.
        issue, closed = RECORDED["issue"], RECORDED["closed"]
        self.assertNotEqual(issue["closed_at"], closed["created_at"])
        self.api.issues[4].update(closed_at=issue["closed_at"], created_at=issue["created_at"])
        self.api.pulls[9].update(merged_at=RECORDED["pull"]["merged_at"])
        self.api.events = [self.api.event(when=closed["created_at"])]
        self.cli("sync")
        self.assertEqual(json.loads(self.outputs()[0])["auto"][REPO+"#4"]["ref"], REPO+"!9")
