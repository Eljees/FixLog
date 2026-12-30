"""Compare the fake GitHub in these tests with answers that GitHub really gave (recorded.json)."""

from email.message import Message
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from fixlog.closing import read_closing_pull_url
from fixlog.model import NotPublicOnGitHub
from fixlog.github import GitHub, user_id_of, public_repository
from fixlog.model import Problem
from tests import test_closing as fixture
from tests.fake_github import FakeGitHub
from tests.test_cli import REPO
from tests.test_maintainer_link import MaintainerAPI

RECORDED = json.loads((Path(__file__).parent / "recorded.json").read_text(encoding="utf-8"))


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
        for name, fake_answer in (
            ("issue", fake.issues[4]),
            ("pull", fake.pulls[9]),
            ("closed", events["closed"]),
            ("cross-referenced", crossed),
        ):
            with self.subTest(name):
                self.assert_same_shape(RECORDED[name], fake_answer, name)

    def test_a_used_up_anonymous_limit_does_not_stop_a_refresh_that_has_a_token(self):
        # GitHub's runners share their addresses. One runner of twelve had none of its 60 anonymous requests left.
        api, used_up_limit = GitHub(), RECORDED["anonymous limit used up"]
        headers = Message()
        for name, value in used_up_limit["headers"].items():
            headers[name] = value

        def answer_like_github(request, timeout):
            if not request.has_header("Authorization"):
                raise HTTPError(
                    request.full_url, used_up_limit["status"], "rate limit exceeded", headers, None
                )
            fields = (
                {"login": "octo", "id": 7, "type": "User"}
                if "/users/" in request.full_url
                else fixture.API().repo
            )
            response = io.BytesIO(json.dumps(fields).encode())
            response.headers = Message()
            return response

        with patch.object(api._client, "open", side_effect=answer_like_github):
            with patch.dict("os.environ", FIXLOG_GITHUB_TOKEN="token"):
                self.assertEqual(
                    (user_id_of(api, "octo"), public_repository(api, REPO)["id"]), (7, 23)
                )
            with (
                patch.dict("os.environ", FIXLOG_GITHUB_TOKEN=""),
                self.assertRaises(Problem) as stopped,
            ):
                public_repository(api, REPO)
        self.assertIn("request limit is used up", str(stopped.exception))
        self.assertIn("FIXLOG_GITHUB_TOKEN", str(stopped.exception))
        # GitHub's documentation allows 429 for the same limit.
        too_many = HTTPError("https://api.github.com/x", 429, "Too Many Requests", headers, None)
        with (
            patch.object(api._client, "open", side_effect=too_many),
            self.assertRaises(Problem) as stopped,
        ):
            public_repository(api, REPO)
        self.assertIn("request limit is used up", str(stopped.exception))

    def test_a_commit_that_is_gone_is_a_missing_artifact(self):
        api, gone = GitHub(), RECORDED["commit that is gone"]
        for path, expected in (
            (f"/repos/{REPO}/commits/{'a' * 40}", NotPublicOnGitHub),
            ("/search/issues?q=x", Problem),
        ):
            failure = HTTPError(
                "https://api.github.com" + path, gone["status"], gone["message"], Message(), None
            )
            with self.subTest(path=path), patch.object(api._client, "open", side_effect=failure):
                with self.assertRaises(Problem) as stopped:
                    api.get(path)
                self.assertIs(type(stopped.exception), expected)

    def test_a_commit_closing_counts_with_the_two_times_github_recorded(self):
        # GitHub stamped this issue at 20:19:23 and its closing event at 20:19:24.
        issue, closed = RECORDED["issue"], RECORDED["closed"]
        self.assertNotEqual(issue["closed_at"], closed["created_at"])
        self.api.issues[4].update(closed_at=issue["closed_at"], created_at=issue["created_at"])
        self.api.pulls[9].update(merged_at=RECORDED["pull"]["merged_at"])
        self.api.events = [self.api.event(when=closed["created_at"])]
        self.cli("sync")
        self.assertEqual(json.loads(self.outputs()[0])["auto"][REPO + "#4"]["ref"], REPO + "!9")

    def test_github_names_the_pull_request_that_closed_an_issue(self):
        pull_url = "https://github.com/python/mypy/pull/2132"
        for name, issue, expected in (
            ("closed by the merge of a pull request", "python/mypy#287", pull_url),
            ("closed by a commit", "jguida941/fixlog#2", None),
            ("closed by hand", "python/mypy#2213", None),
        ):
            closing = RECORDED["GraphQL records of closings"][name]
            answer = io.BytesIO(json.dumps({"data": {"node": closing["node"]}}).encode())
            answer.headers, api = Message(), GitHub()
            with (
                self.subTest(name),
                patch.dict("os.environ", FIXLOG_GITHUB_TOKEN="token"),
                patch.object(api._client, "open", return_value=answer),
            ):
                self.assertEqual(read_closing_pull_url(api, issue, closing), expected)

    def test_the_fake_closings_have_the_recorded_fields_and_values(
        self,
    ):
        pull_url = f"https://github.com/{REPO}/pull/9"
        github = FakeGitHub()
        github.add_account("octo")
        github.add_repository(REPO)
        for number, (name, closer) in enumerate(
            (
                ("closed by the merge of a pull request", {"pull_url": pull_url}),
                ("closed by a commit", {"commit_sha": "a" * 40}),
                ("closed by hand", {}),
            ),
            1,
        ):
            github.add_issue(REPO, number, by="octo")
            github.close_issue(REPO, number, by="octo", at="2026-01-10T12:00:00Z", **closer)
            (event,) = github.issues[REPO, number]["timeline"]
            expected = json.loads(json.dumps(RECORDED["GraphQL records of closings"][name]["node"]))
            expected["closable"]["url"] = f"https://github.com/{REPO}/issues/{number}"
            if expected["closer"] and "url" in expected["closer"]:
                expected["closer"]["url"] = pull_url
            with self.subTest(name):
                self.assertEqual(github.closing_records[event["node_id"]], expected)
