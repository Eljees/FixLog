"""GitHub REST reader. Only typed facts from explicitly public repositories survive."""

import contextlib
import datetime as dt
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .closing import (MissingArtifact, closing_commit_sha, discover_links, hinted_issues, issue_timeline,
                      referenced_issues)
from .model import (Problem, SHA, bug_labels, is_tracked, login, need, ref_parts, repo, subject, text_value, url,
                    wildcard_owner)


def utc_moment(value):
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        need(moment.tzinfo is not None, "Missing timezone.")
        return moment.astimezone(dt.timezone.utc)
    except (ValueError, AttributeError, OverflowError) as exc:
        raise Problem("Invalid timestamp in GitHub response.") from exc


def utc_day(value):
    return utc_moment(value).date().isoformat()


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
        except Problem:
            raise
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise Problem(f"Unable to read a complete GitHub response for {request_subject}.") from exc


class PrivateRepository(Problem):
    """GitHub says that the repository is private, though a token could read it."""


def public_repo(api, r):
    """GitHub's own private and visibility fields decide, also when a token could read more."""
    data, _ = api.get("/repos/" + r)
    if isinstance(data, dict) and data.get("private") is True:
        raise PrivateRepository("Public repository identity or visibility could not be confirmed.")
    need(isinstance(data, dict) and data.get("private") is False and data.get("visibility") == "public"
         and str(data.get("full_name")).lower() == r and type(data.get("id")) is int
         and data["id"] > 0 and type(data.get("fork")) is bool and isinstance(data.get("default_branch"), str)
         and bool(data["default_branch"]), "Public repository identity or visibility could not be confirmed.")
    return data


def actor(row):
    obj = row.get("user") if "user" in row else row.get("author")
    if obj is None:
        return None
    need(isinstance(obj, dict) and isinstance(obj.get("login"), str), "Invalid author identity.")
    return obj["login"].lower()


def author_id(row):
    obj = row.get("user") if "user" in row else row.get("author")
    if obj is None:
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


def search(api, source, user, kind, since, uid=None, closing_mentions=None, other_mentions=None):
    """The user's issues, pull requests or commits in a source, noting which issues their texts name."""
    uid = profile_id(api, user) if uid is None else uid
    searches_commits = kind == "@"
    extra_terms = "" if searches_commits else (" is:pr" if kind == "!" else " is:issue")
    date_term = {"@": "author-date", "#": "created", "!": "updated"}[kind]
    if since:
        extra_terms += f" {date_term}:>={since}"
    items_by_url = complete_search(api, "commits" if searches_commits else "issues",
                                   f"{search_scope(source)} author:{user}{extra_terms}", date_term)
    found_refs = set()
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
        found_refs.add(ref)
        if closing_mentions is not None and kind in "!@":
            commit = item.get("commit")
            text = item.get("body") if kind == "!" else commit.get("message") if isinstance(commit, dict) else None
            found_issues = hinted_issues(repository, text)
            if found_issues:
                closing_mentions.setdefault(ref, set()).update(found_issues)
            if other_mentions is not None and kind == "!":
                other_issues = referenced_issues(repository, text) - found_issues
                if other_issues:
                    other_mentions.setdefault(ref, set()).update(other_issues)
    return found_refs


def commits_that_closed_bugs(api, source, uid, allowed_bug_labels, since, closing_mentions):
    """The user's commits that GitHub names as closing a bug in a source, noting the issue each one closed.

    An owner's repositories can hold more commits than a search returns, so this starts from the closed bugs.
    """
    if not allowed_bug_labels:
        return set()
    labels = ",".join(f'"{label}"' for label in sorted(allowed_bug_labels))
    closed_since = f" closed:>={since}" if since else ""
    closed_bugs = complete_search(
        api, "issues", f"{search_scope(source)} is:issue is:closed reason:completed label:{labels}{closed_since}", "created")
    found_refs = set()
    for artifact_url, item in sorted(closed_bugs.items()):
        repository = found_repository(artifact_url, source)
        issue = f"{repository}#{item.get('number')}"
        need(artifact_url == url(issue), "Search returned a different artifact or author; retry.")
        try:
            latest_close, _, _ = issue_timeline(api, issue, utc_moment)
            closing_sha = latest_close and closing_commit_sha(repository, latest_close, utc_moment(item.get("closed_at")))
            if not closing_sha:
                continue
            commit, _ = api.get(f"/repos/{repository}/commits/{closing_sha}")
        except MissingArtifact:
            continue  # Moved, deleted or made private since GitHub built its search index.
        if author_id(commit) == uid and issue in hinted_issues(repository, commit["commit"].get("message")):
            change = f"{repository}@{closing_sha}"
            closing_mentions.setdefault(change, set()).add(issue)
            found_refs.add(change)
    return found_refs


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


def artifact(api, key, uid, info, tips, *, issues=None, pulls=None, optional=False):
    r, kind, ident = ref_parts(key)
    col = {"#": "issues", "!": "pulls", "@": "commits"}[kind]
    obj, _ = api.get(f"/repos/{r}/{col}/{ident}")
    if optional and kind == "#" and isinstance(obj, dict) and "pull_request" in obj:
        return None  # Issue and PR numbers share a namespace.
    need(isinstance(obj, dict) and str(obj.get("html_url")).lower() == url(key), "Wrong or missing artifact.")
    need(("author" if kind == "@" else "user") in obj, "Missing artifact author field.")
    numeric_id = author_id(obj)
    identity = {"own": numeric_id == uid, "author_id": numeric_id}
    if kind == "#":
        state = obj.get("state")
        need(obj.get("number") == int(ident) and "pull_request" not in obj and state in ("open", "closed"),
             "Wrong issue identity or state.")
        if state == "open" and obj.get("state_reason") == "reopened":
            state = "reopened"
        if issues is not None:
            labels = obj.get("labels")
            issues[key] = {"reason": obj.get("state_reason"), "closed_at": obj.get("closed_at"),
                           "labels": {label["name"].casefold() for label in labels
                                      if isinstance(label, dict) and text_value(label.get("name"), 80)}
                                     if isinstance(labels, list) else set()}
        return {**identity, "state": state, "date": utc_day(obj["closed_at"] if state == "closed" else obj["created_at"])}
    if kind == "!":
        base = obj["base"]
        need(obj.get("number") == int(ident) and base["repo"]["id"] == info["id"]
             and base["repo"]["full_name"].lower() == r and isinstance(base.get("ref"), str)
             and obj["state"] in ("open", "closed") and type(obj.get("merged")) is bool
             and obj["merged"] == bool(obj["merged_at"]), "Pull request integration facts are incomplete.")
        if obj["merged"]:
            need(obj["state"] == "closed" and isinstance(obj["merge_commit_sha"], str)
                 and SHA.fullmatch(obj["merge_commit_sha"]), "Merged PR lacks a valid revision.")
            placement = "merged-other"
            if base["ref"] == info["default_branch"]:
                placement = ("merged-default" if on_default(api, r, info, obj["merge_commit_sha"], tips)
                             else "merged-not-contained")
            merged = utc_moment(obj["merged_at"])
            if pulls is not None:
                prose = obj.get("body")
                pulls[key] = {"merged_at": merged, "branch": base["ref"],
                              "body": prose if isinstance(prose, str) else ""}
            return {**identity, "state": placement, "date": merged.date().isoformat(), "sha": obj["merge_commit_sha"]}
        return {**identity, "state": "open" if obj["state"] == "open" else "closed-unmerged",
                "date": utc_day(obj["created_at"] if obj["state"] == "open" else obj["closed_at"])}
    need(obj.get("sha") == ident, "Commit identity mismatch.")
    included = on_default(api, r, info, ident, tips)
    return {**identity, "state": "default" if included else "other", "date": utc_day(obj["commit"]["committer"]["date"]),
            "sha": ident}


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
    need(previous.get("user_id", uid) == uid, "Profile login now identifies a different account; previous history was not replaced.")
    sources = config["repositories"]
    excluded = set(config["exclude"])
    refs_in_entries = set()
    for entry in config["entries"]:
        if subject(entry) not in excluded:
            refs_in_entries.add(subject(entry))
            for link in entry["implementations"]:
                refs_in_entries.add(link["ref"])
                if "reverted_by" in link:
                    refs_in_entries.add(link["reverted_by"])
    named_repositories = {source for source in sources if not wildcard_owner(source)}
    named_repositories |= {ref_parts(ref)[0] for ref in refs_in_entries}
    metadata = {repository: named_repository_facts(api, repository) for repository in sorted(named_repositories)}
    found_refs = set()
    closing_mentions, other_mentions = {}, {}
    for source in sorted(sources):
        for kind in "#!" if wildcard_owner(source) else "#!@":
            found_refs.update(search(api, source, user, kind, config.get("since"), uid, closing_mentions, other_mentions))
        if wildcard_owner(source):
            found_refs.update(commits_that_closed_bugs(
                api, source, uid, bug_labels(config), config.get("since"), closing_mentions))
    # Of an owner's repositories, read only those with a link to check. Forks and private ones can't earn credit.
    linked_repositories = {ref_parts(ref)[0] for ref in [*closing_mentions, *other_mentions, *previous.get("auto", {})]}
    for repository in sorted(linked_repositories - named_repositories):
        if is_tracked(repository, sources):
            with contextlib.suppress(MissingArtifact, PrivateRepository):
                repository_facts = public_repo(api, repository)
                if not repository_facts["fork"]:
                    metadata[repository] = repository_facts
    for mentions in (closing_mentions, other_mentions):
        for ref in [ref for ref in mentions if ref_parts(ref)[0] not in metadata]:
            del mentions[ref]
    next_state = {"version": 1, "user": user, "user_id": uid, "repos": {}, "items": {}, "candidates": []}
    earlier_repositories = previous.get("repos", {})
    for repository, repository_facts in metadata.items():
        need(repository not in earlier_repositories or earlier_repositories[repository]["id"] == repository_facts["id"],
             "Repository identity changed; review before replacing history.")
        next_state["repos"][repository] = {name: repository_facts[name] for name in ("id", "fork")}
    # Earlier discoveries are historical candidates, not claims of present integration.
    if previous.get("user_id") == uid:
        found_refs.update(previous.get("candidates", []))
    next_state["candidates"] = sorted(ref for ref in found_refs - excluded if ref_parts(ref)[0] in metadata)
    tips, observed, issues, pulls = {}, {}, {}, {}

    def observe(ref, *, optional=False):
        if ref not in observed:
            facts = artifact(api, ref, uid, metadata[ref_parts(ref)[0]], tips, issues=issues, pulls=pulls, optional=optional)
            saved_facts = previous.get("items", {}).get(ref, {})
            if facts and facts["state"] == "open" and "#" in ref and saved_facts.get("state") in ("closed", "reopened"):
                facts["state"] = "reopened"
            observed[ref] = facts
        return observed[ref]

    for ref in sorted(refs_in_entries):
        next_state["items"][ref] = observe(ref)
    next_state["auto"], next_state["suggestions"] = {}, []
    discover_links(api, config, next_state, previous, closing_mentions, other_mentions, observe, issues, pulls, utc_moment)
    for key in ("auto", "suggestions"):
        if not next_state[key]:
            del next_state[key]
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
