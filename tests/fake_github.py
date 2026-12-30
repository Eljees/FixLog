"""A small GitHub in memory. It answers what FixLog reads and applies the terms of a search."""

import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

from fixlog.model import NotPublicOnGitHub

RESULTS_PER_PAGE = 100
SEARCH_RESULT_CAP = 1000


class FakeGitHub:
    """Accounts own repositories, which hold issues, pull requests and commits. requested_paths keeps every read."""

    def __init__(self):
        self.accounts, self.repositories, self.issues, self.pulls, self.commits = {}, {}, {}, {}, {}
        self.commits_off_main, self.commits_of_pulls, self.closing_records = {}, {}, {}
        self.requested_paths, self.requested_closings = [], []
        self.token = "token"
        self.last_id = 100
        self.token_reads_private = False

    def new_id(self):
        self.last_id += 1
        return self.last_id

    # What a test puts on this GitHub.

    def add_account(self, login, account_type="User"):
        self.accounts[login] = {"login": login, "id": self.new_id(), "type": account_type}

    def add_repository(self, name, *, fork=False, public=True):
        self.repositories[name] = {
            "id": self.new_id(),
            "full_name": name,
            "fork": fork,
            "default_branch": "main",
        }
        self.set_public(name, public)
        self.add_commit(name, name.split("/")[0], "First commit", at="2020-01-01T00:00:00Z")

    def set_public(self, name, public):
        self.repositories[name].update(
            private=not public, visibility="public" if public else "private"
        )

    def add_issue(self, repository, number, *, by, labels=("bug",), at="2026-01-01T12:00:00Z"):
        self.issues[repository, number] = {
            "number": number,
            "title": f"DO-NOT-EXPORT: title of issue {number}",
            "html_url": f"https://github.com/{repository}/issues/{number}",
            "user": self.accounts[by],
            "state": "open",
            "state_reason": None,
            "labels": [{"name": label} for label in labels],
            "created_at": at,
            "closed_at": None,
            "timeline": [],
        }

    def add_commit(
        self,
        repository,
        by,
        message,
        *,
        at="2026-01-10T12:00:00Z",
        committer=None,
        branch="main",
        is_merge=False,
    ):
        """Push a commit. As on GitHub, "Fixes #4" in its message closes issue 4 once the default branch has it.
        by is None for an author whose email belongs to no account."""
        sha = hashlib.sha1(
            f"{repository} {by} {message} {at} {len(self.commits)}".encode()
        ).hexdigest()
        self.commits[repository, sha] = {
            "sha": sha,
            "html_url": f"https://github.com/{repository}/commit/{sha}",
            "author": self.accounts.get(by),
            "committer": self.accounts[committer or by],
            "commit": {"message": message, "author": {"date": at}, "committer": {"date": at}},
            "parents": [{"sha": "0" * 40}, {"sha": "1" * 40}][: 2 if is_merge else 1],
            "repository": {"full_name": repository},
        }
        if branch == "main":
            self.close_named_issues(repository, message, by=committer or by, at=at, commit_sha=sha)
        else:
            self.commits_off_main[repository, sha] = branch
        return sha

    def close_named_issues(self, repository, text, *, by, at, **closer):
        for number in re.findall(r"\bFixes #(\d+)", text):
            if self.issues[repository, int(number)]["state"] == "open":
                self.close_issue(repository, int(number), by=by, at=at, **closer)

    def merge_pull(
        self,
        repository,
        number,
        *,
        by,
        body,
        at="2026-01-10T12:00:00Z",
        message=None,
        base="main",
        head=None,
        title="A change",
        merged_by=None,
    ):
        """Merge a pull request into base, with a commit that has the same text unless message is another one.
        With merged_by, that account pressed the button for a merge commit. GitHub makes it the commit's author.
        With head, it brings the commits of that branch along. Into main, it closes the issues that its text names.
        """
        url = f"https://github.com/{repository}/pull/{number}"
        commits_of_pull = self.commits_of_pulls[repository, number] = set()
        for (name, sha), branch in list(self.commits_off_main.items()):
            if (name, branch) == (repository, head):
                del self.commits_off_main[name, sha]
                commits_of_pull.add(sha)
                commit = self.commits[name, sha]["commit"]
                self.close_named_issues(repository, commit["message"], by=by, at=at, commit_sha=sha)
        if merged_by and message is None:
            message = f"Merge pull request #{number} from {by}/fix\n\n{title}"
        merge_sha = self.add_commit(
            repository,
            merged_by or by,
            body if message is None else message,
            at=at,
            branch=base,
            is_merge=bool(merged_by),
        )
        if base == "main":
            self.close_named_issues(repository, body, by=by, at=at, pull_url=url)
        self.pulls[repository, number] = {
            "number": number,
            "title": title,
            "html_url": url,
            "user": self.accounts[by],
            "state": "closed",
            "merged": True,
            "merged_at": at,
            "closed_at": at,
            "created_at": at,
            "updated_at": at,
            "merge_commit_sha": merge_sha,
            "body": body,
            "pull_request": {},
            "base": {"ref": base, "repo": self.repositories[repository]},
        }

    def close_issue(self, repository, number, *, by, at, commit_sha=None, pull_url=None):
        """Close an issue. The timeline names only a commit, the GraphQL record of the closing also a pull request."""
        issue = self.issues[repository, number]
        issue.update(state="closed", state_reason="completed", closed_at=at)
        event_id = self.new_id()
        closer = None
        if commit_sha:
            closer = {"__typename": "Commit"}
        elif pull_url:
            closer = {"__typename": "PullRequest", "url": pull_url}
        self.closing_records[f"CE_{event_id}"] = {
            "closable": {"url": issue["html_url"]},
            "closer": closer,
        }
        issue["timeline"].append(
            {
                "event": "closed",
                "id": event_id,
                "node_id": f"CE_{event_id}",
                "created_at": at,
                "actor": self.accounts[by],
                "commit_id": commit_sha,
                "commit_url": commit_sha
                and f"https://api.github.com/repos/{repository}/commits/{commit_sha}",
            }
        )

    def reopen_issue(self, repository, number, *, by, at):
        issue = self.issues[repository, number]
        issue.update(state="open", state_reason="reopened", closed_at=None)
        issue["timeline"].append(
            {
                "event": "reopened",
                "id": self.new_id(),
                "created_at": at,
                "actor": self.accounts[by],
            }
        )

    # What FixLog reads.

    def has_token(self):
        return bool(self.token)

    def graphql(self, query, variables, request_description):
        assert self.token, "GitHub answers no GraphQL request without a token."
        self.requested_closings.append(request_description)
        return {"node": json.loads(json.dumps(self.closing_records[variables["closing"]]))}

    def get(self, path):
        self.requested_paths.append(path)
        url_parts = urlsplit(path)
        if url_parts.path in ("/search/issues", "/search/commits"):
            query = {name: values[0] for name, values in parse_qs(url_parts.query).items()}
            response_body, has_next_page = self.search_page(url_parts.path.rsplit("/", 1)[1], query)
        else:
            response_body, has_next_page = self.read_one(url_parts.path), False
        return json.loads(json.dumps(response_body)), has_next_page

    def read_one(self, path):
        collection, *names = path.strip("/").split("/")
        if collection == "users" and names[0] in self.accounts:
            return self.accounts[names[0]]
        repository_name, below_repository = "/".join(names[:2]), names[2:]
        repository = self.repositories.get(repository_name)
        if (
            collection != "repos"
            or repository is None
            or repository["private"]
            and not self.token_reads_private
        ):
            raise NotPublicOnGitHub(f"GitHub returned HTTP 404 for {repository_name}.")
        if not below_repository:
            return repository
        artifact_type, ident = below_repository[:2]
        if artifact_type == "commits":
            newest_sha = [
                sha
                for name, sha in self.commits
                if name == repository_name and (name, sha) not in self.commits_off_main
            ][-1]
            if ident != "main" and (repository_name, ident) not in self.commits:
                raise NotPublicOnGitHub(
                    f"GitHub returned HTTP 422 for {repository_name}/commits/{ident}."
                )
            if below_repository[2:] == ["pulls"]:
                return [
                    pull
                    for (name, number), pull in self.pulls.items()
                    if name == repository_name
                    and ident in {pull["merge_commit_sha"], *self.commits_of_pulls[name, number]}
                ]
            return self.commits[repository_name, newest_sha if ident == "main" else ident]
        if artifact_type == "compare":
            sha = ident.split("...")[0]
            on_main = (repository_name, sha) not in self.commits_off_main
            return {
                "status": "ahead" if on_main else "diverged",
                "base_commit": {"sha": sha},
                "merge_base_commit": {"sha": sha if on_main else "f" * 40},
            }
        artifacts = {"issues": self.issues, "pulls": self.pulls}[artifact_type]
        if (repository_name, int(ident)) not in artifacts:
            raise NotPublicOnGitHub(
                f"GitHub returned HTTP 404 for {repository_name}/{artifact_type}/{ident}."
            )
        artifact = artifacts[repository_name, int(ident)]
        return artifact["timeline"] if below_repository[2:] == ["timeline"] else artifact

    def search_page(self, endpoint, query):
        terms = re.findall(r'(\S+?):((?:"[^"]*",?)+|\S+)', query["q"])
        artifacts = self.commits if endpoint == "commits" else {**self.issues, **self.pulls}
        matches = [
            artifact
            for (repository_name, _), artifact in artifacts.items()
            if all(self.fits(repository_name, artifact, name, value) for name, value in terms)
        ]
        end = min(int(query["page"]) * RESULTS_PER_PAGE, SEARCH_RESULT_CAP)
        return (
            {
                "total_count": len(matches),
                "incomplete_results": False,
                "items": matches[int(query["page"]) * RESULTS_PER_PAGE - RESULTS_PER_PAGE : end],
            },
            end < min(len(matches), SEARCH_RESULT_CAP),
        )

    def fits(self, repository_name, artifact, term, value):
        repository = self.repositories[repository_name]
        if term == "repo":
            return not repository["private"] and repository_name == value
        if term == "user":
            return (
                not repository["private"]
                and not repository["fork"]
                and repository_name.split("/")[0] == value
            )
        if term == "author":
            account = artifact.get("author") or artifact.get("user")
            return account is not None and account["login"] == value
        if term == "is":
            return {
                "public": not repository["private"],
                "issue": "timeline" in artifact,
                "pr": "pull_request" in artifact,
                "closed": artifact.get("state") == "closed",
            }[value]
        if term == "reason":
            return artifact["state_reason"] == value
        if term == "label":
            return any(
                f'"{label["name"].lower()}"' in value.lower().split(",")
                for label in artifact["labels"]
            )
        date = (
            artifact["commit"]["author"]["date"]
            if term == "author-date"
            else artifact[f"{term}_at"]
        )
        return date is not None and date[:10] >= value.removeprefix(">=")
