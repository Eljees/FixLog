"""GitHub REST reader. Only typed facts from explicitly public repositories survive."""

from collections import defaultdict
import contextlib
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .closing import closing_commit_sha, discover_links, hinted_issues, issue_timeline, mentioned_issues
from .model import (MissingArtifact, Problem, SHA, bug_labels, entry_refs, is_tracked, login, need, ref_parts, repo, subject,
                    url, utc_day, utc_moment, wildcard_owner)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_subject(path):
    """Name the public repository or artifact without printing query strings or server prose."""
    endpoint, _, query = path.partition("?")
    if endpoint.startswith("/repos/"):
        parts = endpoint.split("/", 4)
        scope = "/".join(parts[2:4])
        if repo(scope):
            tail = parts[4] if len(parts) > 4 else ""
            if re.fullmatch(r"(?:issues/(?:comments/)?[0-9]+(?:/timeline)?|pulls/[0-9]+|commits/[0-9a-f]{40})", tail):
                return f"{scope}/{tail}"
            return scope
    if endpoint in ("/search/issues", "/search/commits"):
        terms = urllib.parse.parse_qs(query).get("q", [""])[0].split()
        for term in terms:
            if term.startswith("repo:") and repo(term[5:]):
                return term[5:]
            if term.startswith("user:") and login(term[5:]):
                return f"{term[5:]}/*"
    if endpoint.startswith("/users/") and login(endpoint[7:]):
        return f"account @{endpoint[7:]}"
    return "the requested public object"


class GitHub:
    def __init__(self):
        self._client = urllib.request.build_opener(NoRedirect())

    def get(self, path):
        need(path.startswith("/") and not path.startswith("//"), "Invalid API path.")
        request_subject = read_subject(path)
        headers = {"User-Agent": "FixLog/0.1", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        token = os.getenv("FIXLOG_GITHUB_TOKEN")
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            req = urllib.request.Request("https://api.github.com" + path, headers=headers)
            with self._client.open(req, timeout=30) as resp:
                data = resp.read(16 * 1024 * 1024 + 1)
                need(len(data) <= 16 * 1024 * 1024,
                     f"GitHub response too large for {request_subject}; nothing was published.")
                nxt = any(re.search(r';\s*rel="next"(?:;|$)', part.strip())
                          for part in resp.headers.get("Link", "").split(","))
                return json.loads(data), nxt
        except urllib.error.HTTPError as exc:
            status_message = f"GitHub returned HTTP {exc.code} for {request_subject}"
            if exc.code in (301, 404, 410) or exc.code == 422 and "/commits/" in path:
                raise MissingArtifact(status_message + ".") from None
            if exc.code in (403, 429) and exc.headers.get("X-RateLimit-Remaining") == "0":
                raise Problem(f"GitHub's request limit is used up (reading {request_subject}). Nothing was written. "
                              "Try again later"
                              + ("." if token else ", or set FIXLOG_GITHUB_TOKEN for a higher limit.")) from None
            raise Problem(status_message + "; check public access, rate limit or configuration.") from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise Problem(f"Unable to read a complete GitHub response for {request_subject}.") from exc


def public_repo(api, r):
    """GitHub's own private and visibility fields decide, also when a token could read more."""
    data, _ = api.get("/repos/" + r)
    if isinstance(data, dict) and data.get("private") is True:
        raise MissingArtifact(f"{r} is private.")
    need(isinstance(data, dict) and data.get("private") is False and data.get("visibility") == "public"
         and str(data.get("full_name")).lower() == r and type(data.get("id")) is int
         and data["id"] > 0 and type(data.get("fork")) is bool and isinstance(data.get("default_branch"), str)
         and bool(data["default_branch"]), "Public repository identity or visibility could not be confirmed.")
    return data


def author_id(row):
    obj = row.get("user") if "user" in row else row.get("author")
    if not obj:
        return None  # Unlinked authors cannot get account attribution.
    need(isinstance(obj, dict) and type(obj.get("id")) is int and obj["id"] > 0,
         "Missing the GitHub numeric author identity.")
    return obj["id"]


def profile_id(api, user):
    obj, _ = api.get("/users/" + user)
    need(not isinstance(obj, dict) or obj.get("type") != "Organization",
         f'"{user}" is an organization, and FixLog lists one person\'s fixes. Set "user" to that person\'s login.')
    need(isinstance(obj, dict) and str(obj.get("login")).lower() == user and obj.get("type") == "User"
         and type(obj.get("id")) is int and obj["id"] > 0, "Unable to establish the profile account identity.")
    return obj["id"]


def complete_search(api, endpoint, query, sort):
    """Every item GitHub finds, once each. A search that GitHub cuts short is an error, not a smaller result."""
    items_by_url = {}
    total_count = None
    for page in range(1, 11):
        parameters = urllib.parse.urlencode({"q": query, "sort": sort, "order": "asc", "per_page": 100, "page": page})
        answer, has_next_page = api.get(f"/search/{endpoint}?{parameters}")
        need(isinstance(answer, dict) and answer.get("incomplete_results") is False
             and type(answer.get("total_count")) is int and 0 <= answer["total_count"] < 1000
             and isinstance(answer.get("items"), list) and len(answer["items"]) <= 100,
             "Search incomplete or at the API result cap; narrow 'since' and retry. History was not replaced.")
        if total_count is None:
            total_count = answer["total_count"]
        need(total_count == answer["total_count"], "Search changed during pagination; retry.")
        for item in answer["items"]:
            need(isinstance(item, dict), "Malformed search item.")
            items_by_url[str(item.get("html_url")).lower()] = item
        if not has_next_page:
            need(len(items_by_url) == total_count, "Incomplete search pagination; history was not replaced.")
            return items_by_url
        need(bool(answer["items"]), "Empty intermediate search page.")
    raise Problem("Search pagination exceeded the supported bound.")


def search_scope(source):
    """The search terms for one repository, or for all public ones of an owner."""
    owner = wildcard_owner(source)
    return f"user:{owner} is:public" if owner else f"repo:{source}"


def found_repository(artifact_url, source):
    """The repository in a found item's address, which has to be one that the search asked for."""
    repository = "/".join(artifact_url.removeprefix("https://github.com/").split("/")[:2])
    need(repo(repository) and is_tracked(repository, [source]), "Search returned a repository that wasn't asked for.")
    return repository


def search(api, source, user, uid, kind, since):
    """The user's issues, pull requests or commits in a source, each with its text or commit message."""
    searches_commits = kind == "@"
    extra_terms = "" if searches_commits else (" is:pr" if kind == "!" else " is:issue")
    date_term = {"@": "author-date", "#": "created", "!": "updated"}[kind]
    if since:
        extra_terms += f" {date_term}:>={since}"
    items_by_url = complete_search(api, "commits" if searches_commits else "issues",
                                   f"{search_scope(source)} author:{user}{extra_terms}", date_term)
    text_by_ref = {}
    for artifact_url, item in items_by_url.items():
        repository = found_repository(artifact_url, source)
        if searches_commits:
            sha_or_number = item.get("sha")
            need(isinstance(sha_or_number, str) and SHA.fullmatch(sha_or_number), "Invalid commit result.")
            commit_repository = item.get("repository")
            need(isinstance(commit_repository, dict) and str(commit_repository.get("full_name")).lower() == repository,
                 "Wrong repository in commit search.")
        else:
            number = item.get("number")
            need(type(number) is int and number > 0 and ("pull_request" in item) == (kind == "!"),
                 "Mismatched issue or pull request result.")
            sha_or_number = str(number)
        ref = repository + kind + sha_or_number
        need(artifact_url == url(ref) and author_id(item) == uid,
             "Search returned a different artifact or author; retry.")
        commit = item.get("commit")
        text_by_ref[ref] = item.get("body") if not searches_commits else (
            commit.get("message") if isinstance(commit, dict) else None)
    return text_by_ref


def commits_that_closed_bugs(api, source, uid, allowed_bug_labels, since):
    """The user's commits that GitHub names as closing a bug in a source, as pairs of the issue and the commit.

    An owner's repositories can hold more commits than a search returns, so this starts from the closed bugs.
    """
    if not allowed_bug_labels:
        return []
    labels = ",".join(f'"{label}"' for label in sorted(allowed_bug_labels))
    closed_since = f" closed:>={since}" if since else ""
    closed_bugs = complete_search(
        api, "issues", f"{search_scope(source)} is:issue is:closed reason:completed label:{labels}{closed_since}", "created")
    issues_and_commits = []
    for artifact_url, item in sorted(closed_bugs.items()):
        repository = found_repository(artifact_url, source)
        issue = f"{repository}#{item.get('number')}"
        need(artifact_url == url(issue), "Search returned a different artifact or author; retry.")
        try:
            latest_close, _, _ = issue_timeline(api, issue)
            closing_sha = latest_close and closing_commit_sha(repository, latest_close, utc_moment(item.get("closed_at")))
            if not closing_sha:
                continue
            commit, _ = api.get(f"/repos/{repository}/commits/{closing_sha}")
        except MissingArtifact:
            continue  # Moved, deleted or made private since GitHub built its search index.
        if author_id(commit) == uid and issue in hinted_issues(repository, commit["commit"].get("message")):
            issues_and_commits.append((issue, f"{repository}@{closing_sha}"))
    return issues_and_commits


def tip_of(api, r, info):
    tip, _ = api.get(f"/repos/{r}/commits/" + urllib.parse.quote(info["default_branch"], safe=""))
    need(isinstance(tip.get("sha"), str) and SHA.fullmatch(tip["sha"]), "Missing default branch tip.")
    return tip["sha"]


def on_default(api, r, info, sha, tips):
    if r not in tips:
        tips[r] = tip_of(api, r, info)
    tip = tips[r]
    if sha == tip:
        return True
    comp, _ = api.get(f"/repos/{r}/compare/{sha}...{tip}?per_page=1")
    need(comp["base_commit"]["sha"] == sha and comp.get("status") in ("ahead", "behind", "identical", "diverged"),
         "Unable to compare implementation with the default branch.")
    need(SHA.fullmatch(comp["merge_base_commit"]["sha"]) is not None, "Incomplete ancestry evidence.")
    included = comp["status"] in ("ahead", "identical")
    need(included == (comp["merge_base_commit"]["sha"] == sha), "Contradictory ancestry evidence.")
    return included


def read_artifact(api, ref, uid, repository_facts, tips, optional=False):
    """What GitHub says now about one issue, pull request or commit.

    Returns the facts that a snapshot saves, and the details that only this sync needs to judge a link.
    With optional, a number that belongs to a pull request instead of an issue gives (None, None).
    """
    repository, kind, number_or_sha = ref_parts(ref)
    endpoint = {"#": "issues", "!": "pulls", "@": "commits"}[kind]
    answer, _ = api.get(f"/repos/{repository}/{endpoint}/{number_or_sha}")
    if optional and kind == "#" and isinstance(answer, dict) and "pull_request" in answer:
        return None, None  # Issue and PR numbers share a namespace.
    need(isinstance(answer, dict) and str(answer.get("html_url")).lower() == url(ref), "Wrong or missing artifact.")
    need(("author" if kind == "@" else "user") in answer, "Missing artifact author field.")
    if kind == "#":
        facts, details = issue_facts(answer, int(number_or_sha))
    elif kind == "!":
        facts, details = pull_request_facts(api, answer, repository, int(number_or_sha), repository_facts, tips)
    else:
        facts, details = commit_facts(api, answer, repository, number_or_sha, repository_facts, tips), {}
    author = author_id(answer)
    return {"own": author == uid, "author_id": author, **facts}, details


def issue_facts(answer, number):
    state = answer.get("state")
    need(answer.get("number") == number and "pull_request" not in answer and state in ("open", "closed"),
         "Wrong issue identity or state.")
    if state == "open" and answer.get("state_reason") == "reopened":
        state = "reopened"
    date = utc_day(answer["closed_at"] if state == "closed" else answer["created_at"])
    return {"state": state, "date": date}, {
        "reason": answer.get("state_reason"), "closed_at": answer.get("closed_at"),
        "labels": {label["name"].casefold() for label in answer["labels"]}}


def commit_facts(api, answer, repository, sha, repository_facts, tips):
    need(answer.get("sha") == sha, "Commit identity mismatch.")
    included = on_default(api, repository, repository_facts, sha, tips)
    return {"state": "default" if included else "other", "date": utc_day(answer["commit"]["committer"]["date"]),
            "sha": sha}


def pull_request_facts(api, answer, repository, number, repository_facts, tips):
    base = answer["base"]
    need(answer.get("number") == number and base["repo"]["id"] == repository_facts["id"]
         and base["repo"]["full_name"].lower() == repository and isinstance(base.get("ref"), str)
         and answer["state"] in ("open", "closed") and type(answer.get("merged")) is bool
         and answer["merged"] == bool(answer["merged_at"]), "Pull request integration facts are incomplete.")
    if not answer["merged"]:
        if answer["state"] == "open":
            return {"state": "open", "date": utc_day(answer["created_at"])}, {}
        return {"state": "closed-unmerged", "date": utc_day(answer["closed_at"])}, {}
    merge_sha = answer["merge_commit_sha"]
    need(answer["state"] == "closed" and isinstance(merge_sha, str) and SHA.fullmatch(merge_sha),
         "Merged PR lacks a valid revision.")
    state = "merged-other"
    if base["ref"] == repository_facts["default_branch"]:
        included = on_default(api, repository, repository_facts, merge_sha, tips)
        state = "merged-default" if included else "merged-not-contained"
    merged_at, body = utc_moment(answer["merged_at"]), answer.get("body")
    return ({"state": state, "date": merged_at.date().isoformat(), "sha": merge_sha},
            {"merged_at": merged_at, "branch": base["ref"], "body": body if isinstance(body, str) else ""})


def named_repository_facts(api, repository):
    """GitHub's record of a repository named in the settings or an entry, or an error that says what to do."""
    try:
        return public_repo(api, repository)
    except MissingArtifact:
        raise Problem(f"{repository} isn't public under this name any more. If it was renamed, use the new name in the "
                      "settings and entries. If it is gone or private, remove it and its entries. Nothing was changed.") from None


def collect(api, config, previous=None):
    """Build the entire next snapshot in memory; an incomplete source is not a deletion signal."""
    user = config["user"]
    previous = previous or {}
    uid = profile_id(api, user)
    need(not previous or previous["user_id"] == uid, "Profile login now identifies a different account; previous history was not replaced.")
    sources = config["repositories"]
    excluded = set(config["exclude"])
    refs_in_entries = set()
    for entry in config["entries"]:
        if subject(entry) not in excluded:
            refs_in_entries |= entry_refs(entry)
    named_repositories = {source for source in sources if not wildcard_owner(source)}
    named_repositories |= {ref_parts(ref)[0] for ref in refs_in_entries}
    metadata = {repository: named_repository_facts(api, repository) for repository in sorted(named_repositories)}
    found_refs = set()
    mentions = defaultdict(dict)  # For each issue, the changes that name it and whether they say that they close it.
    for source in sorted(sources):
        for kind in "#!" if wildcard_owner(source) else "#!@":
            for ref, text in search(api, source, user, uid, kind, config.get("since")).items():
                found_refs.add(ref)
                for issue, says_it_closes in mentioned_issues(ref, text).items():
                    mentions[issue][ref] = says_it_closes
        if wildcard_owner(source):
            for issue, commit in commits_that_closed_bugs(api, source, uid, bug_labels(config), config.get("since")):
                found_refs.add(commit)
                mentions[issue][commit] = True
    # Earlier credit is a reason to look again, not permission to keep it.
    previous_credits = previous.get("auto", {})
    for issue, credit in previous_credits.items():
        if "comment_id" in credit:
            mentions[issue].setdefault(credit["ref"], False)
        else:
            mentions[issue][credit["ref"]] = True
    # Of an owner's repositories, read only those with a link to check. Forks and private ones can't earn credit.
    linked_repositories = {ref_parts(issue)[0] for issue in mentions}
    for repository in sorted(linked_repositories - named_repositories):
        if is_tracked(repository, sources):
            with contextlib.suppress(MissingArtifact):
                repository_facts = public_repo(api, repository)
                if not repository_facts["fork"]:
                    metadata[repository] = repository_facts
    next_state = {"version": 1, "user": user, "user_id": uid, "repos": {}, "items": {}, "candidates": []}
    earlier_repositories = previous.get("repos", {})
    for repository, repository_facts in metadata.items():
        need(repository not in earlier_repositories or earlier_repositories[repository]["id"] == repository_facts["id"],
             "Repository identity changed; review before replacing history.")
        next_state["repos"][repository] = {name: repository_facts[name] for name in ("id", "fork")}
    # Earlier discoveries are historical candidates, not claims of present integration.
    found_refs.update(previous.get("candidates", []))
    next_state["candidates"] = sorted(ref for ref in found_refs - excluded if ref_parts(ref)[0] in metadata)
    tips, observed = {}, {}

    def observe(ref, *, optional=False):
        if ref not in observed:
            facts, details = read_artifact(api, ref, uid, metadata[ref_parts(ref)[0]], tips, optional)
            saved_facts = previous.get("items", {}).get(ref, {})
            if facts and facts["state"] == "open" and "#" in ref and saved_facts.get("state") in ("closed", "reopened"):
                facts["state"] = "reopened"
            observed[ref] = facts, details
        return observed[ref]

    for ref in sorted(refs_in_entries):
        next_state["items"][ref], _ = observe(ref)
    readable_mentions = {issue: changes for issue, changes in mentions.items() if ref_parts(issue)[0] in metadata}
    credits, suggestions = discover_links(api, config, metadata, uid, previous_credits, readable_mentions, observe)
    for issue, credit in credits.items():
        for ref in (issue, credit["ref"]):
            next_state["items"][ref], _ = observe(ref)
    if credits:
        next_state["auto"] = credits
    if suggestions:
        next_state["suggestions"] = suggestions
    for repository, first_facts in metadata.items():
        current_facts = public_repo(api, repository)
        if repository in tips:
            need(tip_of(api, repository, current_facts) == tips[repository],
                 "Default branch moved during synchronization; retry.")
            next_state["repos"][repository]["default_tip"] = tips[repository]
        need(all(current_facts[name] == first_facts[name] for name in ("id", "fork", "default_branch")),
             "Public repository identity or default branch changed during synchronization.")
    need(profile_id(api, user) == uid, "Profile changed during synchronization; retry.")
    return next_state
