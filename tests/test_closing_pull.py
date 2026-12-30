"""GitHub's own record of a closing names the pull request whose merge closed the issue. Nothing else counts as that."""

from contextlib import redirect_stderr
from email.message import Message
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixlog.github import GitHub
from fixlog.model import NotPublicOnGitHub, Problem
from tests import test_cli as fixture
from tests.fake_github import FakeGitHub
from tests.test_waiting import failure

COMPASS = "friend/compass"
MERGE_MESSAGE = "Merge pull request #9 from octo/needle"


class FixesInCompass(unittest.TestCase):
    """octo sends pull requests to a project of friend, who reported issue 4 there."""

    save = fixture.Run.save
    cli = fixture.Run.cli
    outputs = fixture.Run.outputs

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.github = FakeGitHub()
        for login in ("octo", "friend"):
            self.github.add_account(login)
        self.github.add_repository(COMPASS)
        self.github.add_issue(COMPASS, 4, by="friend")
        self.config = {
            "version": 1,
            "user": "octo",
            "repositories": [COMPASS],
            "entries": [],
            "exclude": [],
        }
        self.save()
        github_patch = patch("fixlog.cli.GitHub", return_value=self.github)
        github_patch.start()
        self.addCleanup(github_patch.stop)

    def merge_fix(self, number=9, **changes):
        self.github.merge_pull(
            COMPASS,
            number,
            **{"by": "octo", "body": "Fixes #4", "message": MERGE_MESSAGE, **changes},
        )

    def closing_record(self, number=4):
        """GitHub's GraphQL record of the latest closing of an issue. A test can change it."""
        closings = [
            event
            for event in self.github.issues[COMPASS, number]["timeline"]
            if event["event"] == "closed"
        ]
        return self.github.closing_records[closings[-1]["node_id"]]

    def records(self):
        return json.loads(self.outputs()[0])

    def credited_changes(self):
        return {issue: credit["ref"] for issue, credit in self.records().get("auto", {}).items()}


class ClosingPull(FixesInCompass):
    def test_a_pull_request_counts_if_github_says_that_its_merge_closed_the_issue(self):
        self.merge_fix()
        (closing,) = self.github.issues[COMPASS, 4]["timeline"]
        self.assertIsNone(closing["commit_id"])
        self.assertIn(f"Added: https://github.com/{COMPASS}/issues/4", self.cli("sync"))
        self.assertEqual(
            self.records()["auto"],
            {
                f"{COMPASS}#4": {
                    "ref": f"{COMPASS}!9",
                    "revision": self.github.pulls[COMPASS, 9]["merge_commit_sha"],
                    "event_id": closing["id"],
                    "bug_label": "bug",
                }
            },
        )
        self.assertNotIn("suggestions", self.records())
        self.assertIn(f"[PR #9](https://github.com/{COMPASS}/pull/9)", self.outputs()[1].decode())
        before = self.outputs()
        self.cli("check")
        self.cli("sync")
        self.assertEqual(self.outputs(), before)
        self.assertEqual(self.github.requested_closings, [f"{COMPASS}/issues/4"] * 2)

    def test_the_pull_request_that_github_names_counts_among_several(self):
        self.merge_fix(8, at="2026-01-09T12:00:00Z")
        self.github.reopen_issue(COMPASS, 4, by="friend", at="2026-01-09T13:00:00Z")
        self.merge_fix(9)
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_upper_case_letters_in_githubs_addresses_make_no_difference(self):
        self.merge_fix()
        self.closing_record().update(
            closable={"url": "https://github.com/Friend/Compass/issues/4"},
            closer={"__typename": "PullRequest", "url": "https://github.com/Friend/Compass/pull/9"},
        )
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_the_closing_words_can_come_after_the_merge(self):
        self.merge_fix()
        pull = self.github.pulls[COMPASS, 9]
        pull["body"] = "Linked in the sidebar"
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {})
        self.assertEqual(self.github.requested_closings, [])
        pull["body"] = "Fixes #4"
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_it_counts_whoever_merged_it(self):
        self.merge_fix()
        for event in self.github.issues[COMPASS, 4]["timeline"]:
            event["actor"] = self.github.accounts["friend"]
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_another_answer_from_github_leaves_a_suggestion(self):
        for name, closer in (
            ("closed by hand", None),
            ("a commit", {"__typename": "Commit"}),
            ("a project", {"__typename": "ProjectV2"}),
            ("something new", {"__typename": "Robot"}),
            (
                "another pull request",
                {"__typename": "PullRequest", "url": f"https://github.com/{COMPASS}/pull/10"},
            ),
            (
                "a pull request of another repository",
                {"__typename": "PullRequest", "url": "https://github.com/friend/lamp/pull/9"},
            ),
        ):
            with self.subTest(name):
                self.setUp()
                self.merge_fix()
                self.cli("sync")
                self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})
                self.closing_record()["closer"] = closer
                self.assertIn("No longer counted", self.cli("sync"))
                self.assertEqual(self.credited_changes(), {})
                self.assertEqual(
                    self.records()["suggestions"],
                    [{"issue": f"{COMPASS}#4", "ref": f"{COMPASS}!9"}],
                )

    def test_the_other_conditions_still_hold(self):
        def not_the_users(github):
            github.pulls[COMPASS, 9]["user"] = github.accounts["friend"]

        def no_longer_on_the_default_branch(github):
            github.commits_off_main[COMPASS, github.pulls[COMPASS, 9]["merge_commit_sha"]] = "old"

        def another_label(github):
            github.issues[COMPASS, 4]["labels"] = [{"name": "question"}]

        def not_planned(github):
            github.issues[COMPASS, 4]["state_reason"] = "not_planned"

        def closing_times_apart(github):
            github.issues[COMPASS, 4]["closed_at"] = "2026-01-10T12:00:06Z"

        def reopened(github):
            github.reopen_issue(COMPASS, 4, by="friend", at="2026-01-11T12:00:00Z")

        for change in (
            not_the_users,
            no_longer_on_the_default_branch,
            another_label,
            not_planned,
            closing_times_apart,
            reopened,
        ):
            with self.subTest(change.__name__):
                self.setUp()
                self.merge_fix()
                self.cli("sync")
                self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})
                change(self.github)
                self.cli("sync")
                self.assertEqual(self.credited_changes(), {})

    def test_github_is_asked_only_if_the_answer_can_make_a_fix_count(self):
        self.github.add_issue(COMPASS, 5, by="friend")
        self.github.add_issue(COMPASS, 6, by="friend", labels=("question",))
        self.github.add_issue(COMPASS, 7, by="friend")
        self.github.add_issue(COMPASS, 8, by="friend")
        # A commit closes issue 5, issue 6 is no bug, only a commit names issue 7, and nothing closes issue 8.
        self.github.add_commit(COMPASS, "octo", "Fixes #5")
        self.merge_fix(9, body="Fixes #6")
        self.github.add_commit(COMPASS, "octo", "Fixes #7", branch="needle")
        self.github.close_issue(COMPASS, 7, by="friend", at="2026-01-10T12:00:00Z")
        self.merge_fix(10, body="Fixes #8", base="needle")
        self.cli("sync")
        self.assertEqual(self.github.requested_closings, [])

    def test_a_malformed_answer_stops_the_sync_and_keeps_the_saved_fix(self):
        self.merge_fix()
        self.cli("sync")
        before = self.outputs()
        sound = {
            "closable": {"url": f"https://github.com/{COMPASS}/issues/4"},
            "closer": {"__typename": "PullRequest", "url": f"https://github.com/{COMPASS}/pull/9"},
        }
        without_closer = {"closable": sound["closable"]}
        for record in (
            None,
            {},
            [],
            "x",
            without_closer,
            {"closer": sound["closer"]},
            {**sound, "closable": None},
            {**sound, "closable": {}},
            {**sound, "closable": {"url": f"https://github.com/{COMPASS}/issues/5"}},
            {**sound, "closer": {}},
            {**sound, "closer": []},
            {**sound, "closer": False},
            {**sound, "closer": "PullRequest"},
            {**sound, "closer": {"__typename": None}},
            {**sound, "closer": {"__typename": ""}},
            {**sound, "closer": {"url": f"https://github.com/{COMPASS}/pull/9"}},
            {**sound, "closer": {"__typename": "PullRequest"}},
            {**sound, "closer": {"__typename": "PullRequest", "url": None}},
            {**sound, "closer": {"__typename": "PullRequest", "url": ""}},
            {**sound, "closer": {"__typename": "PullRequest", "url": 9}},
        ):
            with (
                self.subTest(record=record),
                patch.object(self.github, "graphql", return_value={"node": record}),
            ):
                self.assertIn("history was not replaced", self.cli("sync", rc=2))
                self.assertEqual(self.outputs(), before)
        with patch.object(self.github, "graphql", return_value={}):
            self.assertIn("history was not replaced", self.cli("sync", rc=2))
        (closing,) = self.github.issues[COMPASS, 4]["timeline"]
        for node_id in (None, "", 4):
            with self.subTest(node_id=node_id):
                closing["node_id"] = node_id
                self.assertIn("history was not replaced", self.cli("sync", rc=2))
        del closing["node_id"]
        self.assertIn("history was not replaced", self.cli("sync", rc=2))
        self.assertEqual(self.outputs(), before)


class WithoutToken(FixesInCompass):
    """GitHub answers GraphQL requests only with a token."""

    def test_a_saved_fix_stays_and_a_new_one_waits(self):
        self.github.add_issue(COMPASS, 5, by="friend")
        self.merge_fix()
        self.cli("sync")
        self.merge_fix(10, body="Fixes #5")
        self.github.token = None
        said = self.cli("sync")
        self.assertIn("FIXLOG_GITHUB_TOKEN", said)
        self.assertIn("1 closed issue may have a fix to count", said)
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})
        self.assertEqual(
            self.records()["suggestions"], [{"issue": f"{COMPASS}#5", "ref": f"{COMPASS}!10"}]
        )
        self.github.token = "token"
        self.assertNotIn("FIXLOG_GITHUB_TOKEN", self.cli("sync"))
        self.assertEqual(
            self.credited_changes(),
            {f"{COMPASS}#4": f"{COMPASS}!9", f"{COMPASS}#5": f"{COMPASS}!10"},
        )

    def test_a_saved_fix_goes_when_its_proof_does(self):
        def closed_again_by_hand(github):
            github.reopen_issue(COMPASS, 4, by="friend", at="2026-01-11T12:00:00Z")
            github.close_issue(COMPASS, 4, by="octo", at="2026-01-12T12:00:00Z")

        def no_longer_on_the_default_branch(github):
            github.commits_off_main[COMPASS, github.pulls[COMPASS, 9]["merge_commit_sha"]] = "old"

        for change in (closed_again_by_hand, no_longer_on_the_default_branch):
            with self.subTest(change.__name__):
                self.setUp()
                self.merge_fix()
                self.cli("sync")
                self.github.token = None
                change(self.github)
                self.cli("sync")
                self.assertEqual(self.credited_changes(), {})

    def test_nothing_is_said_if_no_closing_needs_a_token(self):
        self.github.token = None
        self.github.add_commit(COMPASS, "octo", "Fixes #4")
        self.assertNotIn("FIXLOG_GITHUB_TOKEN", self.cli("sync"))


class BranchesOfPullRequests(FixesInCompass):
    """A merged pull request counts once the default branch has its merge commit, whatever branch it went into first."""

    def test_a_squashed_fix_counts_when_dev_reaches_the_default_branch(self):
        self.merge_fix(message="Point north (#9)\n\nFixes #4", base="dev")
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {})
        self.merge_fix(10, body="Release", head="dev", at="2026-01-20T12:00:00Z")
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_a_pull_request_from_dev_to_the_default_branch_counts_for_the_issues_it_names(self):
        self.merge_fix(body="For #4", base="dev")
        self.merge_fix(10, body="Fixes #4", head="dev", at="2026-01-20T12:00:00Z")
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!10"})

    def test_a_fix_from_before_the_default_branch_was_renamed_counts(self):
        self.merge_fix()
        self.github.pulls[COMPASS, 9]["base"]["ref"] = "master"
        self.cli("sync")
        self.assertEqual(self.credited_changes(), {f"{COMPASS}#4": f"{COMPASS}!9"})

    def test_a_branch_without_a_common_commit_is_another_branch(self):
        """GitHub answers 404 if it is asked to compare such a branch, or a commit that it no longer has."""
        self.merge_fix(base="gh-pages")
        self.github.close_issue(
            COMPASS,
            4,
            by="friend",
            at="2026-01-10T12:00:00Z",
            pull_url=f"https://github.com/{COMPASS}/pull/9",
        )
        self.config["entries"] = [{"issue": f"{COMPASS}#4", "title": "The needle pointed south"}]
        self.config["entries"][0]["implementations"] = [{"ref": f"{COMPASS}!9", "relation": "full"}]
        self.save()
        answer = self.github.get

        def answer_without(missing):
            def get(path):
                if missing in path:
                    raise NotPublicOnGitHub("GitHub returned HTTP 404.")
                return answer(path)

            return patch.object(self.github, "get", side_effect=get)

        with answer_without("/compare/"):
            self.cli("sync")
        self.assertEqual(self.records()["items"][f"{COMPASS}!9"]["state"], "merged-other")
        with answer_without("/commits/main"):
            self.cli("sync", rc=2)
        self.github.pulls[COMPASS, 9]["base"]["ref"] = "main"
        with answer_without("/compare/"):
            self.cli("sync", rc=2)

    def test_a_linked_pull_request_shows_whether_the_default_branch_has_it(self):
        self.merge_fix(base="dev")
        self.config["entries"] = [
            {
                "issue": f"{COMPASS}#4",
                "title": "The needle pointed south",
                "implementations": [{"ref": f"{COMPASS}!9", "relation": "full"}],
            }
        ]
        self.save()
        self.cli("sync")
        self.assertIn(b"**Merged into another branch**", self.outputs()[1])
        self.merge_fix(10, body="Release", head="dev", at="2026-01-20T12:00:00Z")
        self.cli("sync")
        self.assertNotIn(b"**Merged into another branch**", self.outputs()[1])
        self.assertIn(b"**Merged**", self.outputs()[1])


class LongHistory(FixesInCompass):
    def test_a_first_sync_takes_more_than_200_fixes(self):
        for number in range(1000, 1210):
            self.github.add_issue(COMPASS, number, by="friend")
            self.merge_fix(number + 1000, body=f"Fixes #{number}")
        self.cli("sync")
        self.assertEqual(len(self.credited_changes()), 210)

    def test_a_sync_that_uses_up_the_request_limit_writes_nothing(self):
        self.merge_fix()
        self.cli("sync")
        before = self.outputs()
        self.github.add_issue(COMPASS, 5, by="friend")
        self.merge_fix(10, body="Fixes #5")
        used_up = GitHub().request_limit_problem(f"{COMPASS}/issues/5")
        for method in ("get", "graphql"):
            with self.subTest(method), patch.object(self.github, method, side_effect=used_up):
                self.assertIn("set a later 'since'", self.cli("sync", rc=2))
                self.assertEqual(self.outputs(), before)


def graphql_response(answer, **headers):
    response = io.BytesIO(json.dumps(answer).encode())
    response.headers = Message()
    for name, value in headers.items():
        response.headers[name.replace("_", "-")] = value
    return response


class GraphqlRequest(unittest.TestCase):
    def ask(self, *responses, token="secret-token"):
        """Ask for one closing. The result has the data or the message, and the requests that were sent."""
        api, stderr = GitHub(), io.StringIO()
        with (
            patch.dict("os.environ", FIXLOG_GITHUB_TOKEN=token),
            patch.object(api._client, "open", side_effect=responses) as opened,
            patch("fixlog.github.time.sleep"),
            redirect_stderr(stderr),
        ):
            try:
                result = api.graphql("query", {"closing": "CE_1"}, f"{COMPASS}/issues/4")
            except Problem as problem:
                result = str(problem)
        self.assertNotIn("do-not-print", f"{result}{stderr.getvalue()}")
        self.assertNotIn("secret-token", f"{result}{stderr.getvalue()}")
        return result, [call.args[0] for call in opened.call_args_list]

    def test_it_sends_the_query_with_the_token(self):
        result, (request,) = self.ask(graphql_response({"data": {"node": None}}))
        self.assertEqual(result, {"node": None})
        self.assertEqual(
            (request.get_method(), request.full_url), ("POST", "https://api.github.com/graphql")
        )
        self.assertEqual(
            json.loads(request.data), {"query": "query", "variables": {"closing": "CE_1"}}
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(request.get_header("Content-type"), "application/json")

    def test_a_brief_outage_is_waited_out(self):
        result, requests = self.ask(failure(502), graphql_response({"data": {"node": None}}))
        self.assertEqual((result, len(requests)), ({"node": None}, 2))

    def test_errors_beside_the_data_stop_the_sync(self):
        errors = [{"type": "NOT_FOUND", "message": "do-not-print"}]
        for answer in (
            {"data": {"node": None}, "errors": errors},
            {"data": {"node": {"closer": None}}, "errors": errors},
            {"errors": errors},
        ):
            with self.subTest(answer=answer):
                result, _ = self.ask(graphql_response(answer))
                self.assertIn(f"GitHub returned an error for {COMPASS}/issues/4", result)

    def test_an_answer_without_data_stops_the_sync(self):
        for answer in ({"data": None}, {"data": []}, {}, [], None):
            with self.subTest(answer=answer):
                result, _ = self.ask(graphql_response(answer))
                self.assertIn(f"complete GitHub response for {COMPASS}/issues/4", result)

    def test_a_used_up_limit_is_named(self):
        # GitHub's documentation: the status is still 200, with an error message and no requests remaining.
        errors = [{"type": "RATE_LIMITED", "message": "do-not-print"}]
        for response in (
            graphql_response({"errors": errors}, X_RateLimit_Remaining="0"),
            failure(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Resource": "graphql"}),
        ):
            with self.subTest(response=response):
                result, _ = self.ask(response)
                self.assertIn(f"request limit is used up (reading {COMPASS}/issues/4)", result)
        result, _ = self.ask(graphql_response({"data": {"node": None}}, X_RateLimit_Remaining="0"))
        self.assertEqual(result, {"node": None})

    def test_the_message_about_the_limit_says_what_helps(self):
        for token, expected in (("secret-token", False), ("", True)):
            api = GitHub()
            used_up = failure(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Resource": "core"})
            with (
                self.subTest(token=token),
                patch.dict("os.environ", FIXLOG_GITHUB_TOKEN=token),
                patch.object(api._client, "open", side_effect=used_up),
                self.assertRaises(Problem) as stopped,
            ):
                api.get(f"/repos/{COMPASS}")
            message = str(stopped.exception)
            self.assertIn("Nothing was written", message)
            self.assertIn("'since'", message)
            self.assertEqual("FIXLOG_GITHUB_TOKEN" in message, expected)


if __name__ == "__main__":
    unittest.main()
