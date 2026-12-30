"""Repository-scoped identifiers, curation, observed facts and derived decisions."""

import datetime as dt
import re
from typing import NamedTuple
import urllib.parse


class Problem(Exception):
    """An input cannot support a public claim."""


class MissingArtifact(Problem):
    """GitHub has no public repository, issue or change under this name."""


def need(condition, message):
    if not condition:
        raise Problem(message)


LOGIN = r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?"
REPO = LOGIN + r"/[a-z0-9_.-]{1,100}"
REF = re.compile(rf"({REPO})([#!@])([1-9][0-9]*|[0-9a-f]{{40}})\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
NAT = re.compile(r"[1-9][0-9]*\Z")


def login(s):
    return isinstance(s, str) and re.fullmatch(LOGIN, s) is not None


def repo(s):
    return (isinstance(s, str) and re.fullmatch(REPO, s) is not None
            and s.split("/")[1] not in (".", ".."))


def ref_parts(key):
    m = REF.fullmatch(key) if isinstance(key, str) else None
    need(m and repo(m[1]) and (SHA.fullmatch(m[3]) if m[2] == "@" else NAT.fullmatch(m[3])),
         "Invalid artifact ID; use owner/repo#issue, !PR or @full-sha.")
    return m.groups()


def url(key):
    r, kind, ref = ref_parts(key)
    part = {"#": "issues", "!": "pull", "@": "commit"}[kind]
    return f"https://github.com/{r}/{part}/{ref}"


def day(s):
    try:
        return dt.date.fromisoformat(s).isoformat() == s
    except (TypeError, ValueError):
        return False


def utc_moment(value):
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        need(moment.tzinfo is not None, "Invalid timestamp in GitHub response.")
        return moment.astimezone(dt.timezone.utc)
    except (ValueError, AttributeError, OverflowError) as exc:
        raise Problem("Invalid timestamp in GitHub response.") from exc


def utc_day(value):
    return utc_moment(value).date().isoformat()


def text_value(x, limit=240):
    return isinstance(x, str) and 0 < len(x) <= limit and x.strip() == x and x.isprintable()


def keys(value, required, optional=()):
    need(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
         "Missing, unknown or malformed record field.")


def without_github_address(text):
    """What follows github.com in a pasted link or clone address, in lowercase and without a closing slash."""
    return re.sub(r"^(?:(?:https?://)?(?:www\.)?github\.com/|git@github\.com:)", "", text.strip().lower()).rstrip("/")


def normalize_github_login(text):
    """The login in what people paste: a login, an @login or a profile link."""
    return without_github_address(text).removeprefix("@")


def normalize_repository_name(text):
    """The owner/name in what people paste: a name, a repository link or a clone address ending in .git."""
    return without_github_address(text).removesuffix(".git")


def wildcard_owner(source):
    """The owner's login if a "repositories" value is OWNER/*, which means all their public repositories."""
    owner = source.removesuffix("/*") if isinstance(source, str) and source.endswith("/*") else None
    return owner if login(owner) else None


def is_tracked(repository, sources):
    """Whether the "repositories" values name this repository or cover all repositories of its owner."""
    return repository in sources or repository.split("/")[0] + "/*" in sources


def scoped(key, repos, kinds="#!@"):
    r, k, _ = ref_parts(key)
    need(k in kinds, f"{key} is the wrong kind of link here.")
    need(is_tracked(r, repos), f"{key} is in {r}, which isn't in the \"repositories\" setting.")
    return key


def subject(entry):
    """An actual issue is best; a change-only record does not manufacture an issue."""
    return entry["issue"] if "issue" in entry else entry["change"]


def has_fix_link(entry):
    """Whether the entry links a change as a full or partial fix; a reference is only extra evidence."""
    return any(link["relation"] != "reference" for link in entry["implementations"])


def test_path(value):
    need(isinstance(value, str), "Use a repository-relative test path.")
    path, mark, fragment = value.partition("#")
    need(text_value(path) and not re.search(r"[\\:?%]", path)
         and not {"", ".", ".."}.intersection(path.split("/")),
         "Use a repository-relative test path, not a URL or path traversal.")
    if mark:
        m = re.fullmatch(r"L([1-9][0-9]{0,6})(?:-L([1-9][0-9]{0,6}))?", fragment)
        need(m and int(m[1]) <= int(m[2] or m[1]) <= 1_000_000,
             "Use a positive line number or an ascending inclusive range, e.g. #L7-L11.")
    return value


def entry_refs(entry):
    """Every issue and change that an entry names."""
    refs = {subject(entry)}
    for link in entry["implementations"]:
        refs.add(link["ref"])
        if "reverted_by" in link:
            refs.add(link["reverted_by"])
    return refs


def validate_test_links(entry):
    """Check the paths of the tests an entry links, and the credited change and revision that they belong to."""
    test_source, tests = entry.get("test_source"), entry.get("tests")
    keys(test_source, ("change", "revision"))
    change, sha = test_source["change"], test_source["revision"]
    need(ref_parts(change)[1] in "!@" and isinstance(sha, str) and SHA.fullmatch(sha),
         "Test paths need the exact credited change and revision.")
    need(isinstance(tests, list) and tests, "Supply at least one test path.")
    need(len({test_path(value) for value in tests}) == len(tests), "Duplicate test source.")


def checked_tests(entry, state):
    """The entry's test links that fit its credited change, or the paths of its tests if that change moved on."""
    if "tests" not in entry:
        return [], []
    change, sha = entry["test_source"]["change"], entry["test_source"]["revision"]
    if (change, sha) not in {(key, row["sha"]) for key, row in qualifying_changes(entry, state)}:
        return [], sorted(entry["tests"])
    repo, _, _ = ref_parts(change)
    links = []
    for path in sorted(entry["tests"]):
        file, mark, lines = path.partition("#")
        links.append((change, path, f"https://github.com/{repo}/blob/{sha}/{urllib.parse.quote(file)}{mark}{lines}"))
    return links, []


def bug_labels(config):
    return {label.casefold() for label in config.get("bug_labels", ["bug"])}


def journal_entries(config, state):
    """Yield the user's entries, with the automatic credit added where they linked no fix, then the automatic entries."""
    excluded_refs = set(config["exclude"])
    allowed_bug_labels = bug_labels(config)
    automatic_entries = {}
    for issue, credit in state.get("auto", {}).items():
        if issue in excluded_refs or credit["ref"] in excluded_refs:
            continue
        _, _, number = ref_parts(issue)
        if "comment_id" in credit and allowed_bug_labels:
            evidence_fields = {"maintainer_record": credit["comment_id"]}
            relation = "maintainer-link"
        elif credit.get("bug_label") in allowed_bug_labels:
            evidence_fields = {"closing_record": credit["event_id"], "bug_label": credit["bug_label"]}
            relation = "closure"
        else:
            continue
        automatic_entries[issue] = {"issue": issue, "title": f"Public issue #{number}", **evidence_fields,
                                    "implementations": [{"ref": credit["ref"], "relation": relation}]}
    for entry in config["entries"]:
        key = subject(entry)
        if key in excluded_refs:
            continue
        automatic_entry = automatic_entries.pop(key, None)
        manually_linked_changes = {link["ref"] for link in entry["implementations"]}
        if (automatic_entry and not has_fix_link(entry)
                and automatic_entry["implementations"][0]["ref"] not in manually_linked_changes):
            yield {**automatic_entry, **entry,
                   "implementations": automatic_entry["implementations"] + entry["implementations"]}
        else:
            yield entry
    yield from automatic_entries.values()


def review_suggestions(config, state):
    visible_subjects = {subject(e) for e in journal_entries(config, state) if e["implementations"]}
    excluded = set(config["exclude"])
    return [s for s in state.get("suggestions", [])
            if s["issue"] not in visible_subjects and s["issue"] not in excluded and s["ref"] not in excluded]


RETIRED_ATTESTATIONS = ("This journal uses retired independent attestations. No files were changed. "
                        "Keep the old journal and tool, or see the migration note in GUIDE.md.")
RETIRED_TEST_LINKS = ('An entry links its tests in the format of version 0.6.0. Remove "regression_tests" from it in '
                      "fixlog.json, then link each test again with fixlog add ISSUE --test PATH.")


def configuration(config):
    """Check the settings and entries, and return them."""
    keys(config, ("version", "user", "repositories", "entries", "exclude"), ("since", "bug_labels"))
    labels = config.get("bug_labels", ["bug"])
    need(isinstance(labels, list) and all(text_value(label, 80) for label in labels),
         "Bug labels must be a list of public issue label names.")
    need(len(labels) == len(bug_labels(config)), "Duplicate bug labels.")
    need(type(config["version"]) is int and config["version"] == 1, 'The configuration needs "version": 1.')
    need(login(config["user"]), 'The "user" must be a GitHub login in lowercase, without the @.')
    sources = config["repositories"]
    need(isinstance(sources, list) and all(repo(source) or wildcard_owner(source) for source in sources)
         and len(set(sources)) == len(sources),
         "Repositories must be unique, lowercase owner/name strings, or owner/* for all public ones of an owner.")
    need("since" not in config or day(config["since"]), 'The "since" date must look like 2026-01-31.')
    excluded_refs = config["exclude"]
    need(isinstance(excluded_refs, list) and all(scoped(ref, sources) for ref in excluded_refs)
         and len(set(excluded_refs)) == len(excluded_refs), "Invalid exclusions.")
    need(isinstance(config["entries"], list), "Entries must be an array.")
    for entry in config["entries"]:
        validate_entry(entry, sources, excluded_refs)
    need(len({subject(entry) for entry in config["entries"]}) == len(config["entries"]), "Duplicate defect.")
    return config


def validate_entry(entry, sources, excluded_refs):
    """Check one entry: the issue or change it is about, its texts, and the changes and tests it links."""
    need(not isinstance(entry, dict) or "verification" not in entry, RETIRED_ATTESTATIONS)
    need(not isinstance(entry, dict) or "regression_tests" not in entry, RETIRED_TEST_LINKS)
    keys(entry, ("title", "implementations"),
         ("issue", "change", "description", "category", "featured", "tests", "test_source"))
    need(("issue" in entry) != ("change" in entry), "Use exactly one issue or change identifier.")
    issue_or_change = scoped(subject(entry), sources, "#" if "issue" in entry else "!@")
    need(text_value(entry["title"]), "Invalid title.")
    need(text_value(entry.get("description", "-"), 1200) and text_value(entry.get("category", "-"), 80),
         "Invalid editorial text.")
    need(type(entry.get("featured", False)) is bool, "Featured must be boolean.")
    need(isinstance(entry["implementations"], list), "Implementations must be an array.")
    is_visible = issue_or_change not in excluded_refs
    linked_changes = set()
    for link in entry["implementations"]:
        keys(link, ("ref", "relation"), ("reverted_by",))
        change = scoped(link["ref"], sources, "!@")
        need(change not in linked_changes and link["relation"] in ("full", "partial", "reference"),
             "Duplicate or invalid implementation relationship.")
        need(not is_visible or change not in excluded_refs,
             "This change is linked by a visible record; first remove the link or exclude that record.")
        linked_changes.add(change)
        if "reverted_by" in link:
            revert = scoped(link["reverted_by"], sources, "!@")
            need(not is_visible or revert not in excluded_refs,
                 "This reversal is linked by a visible record; first remove the link or exclude that record.")
            need(revert != change and ref_parts(revert)[0] == ref_parts(change)[0],
                 "A revert must be a distinct change in the implementation repository.")
    need("issue" in entry or issue_or_change in linked_changes, "An issue-less entry must link its own implementation.")
    if "tests" in entry or "test_source" in entry:
        validate_test_links(entry)
        scoped(entry["test_source"]["change"], sources, "!@")


class ChangeState(NamedTuple):
    kind: str
    credit_rank: int
    label: str
    description: str


CURRENT_CREDIT = 7
ISSUE_STATES = {"open", "closed", "reopened"}
# Each state that the records can hold for a pull request (!) or a commit (@). The change with the highest rank gives
# a record its label; only CURRENT_CREDIT counts as a fix. Ranks 1, 5 and 6 come from implementation_choices.
CHANGE_STATES = {
    "closed-unmerged": ChangeState("!", 2, "Closed without merge", "closed without merge"),
    "open": ChangeState("!", 3, "Proposed", "open proposal"),
    "merged-not-contained": ChangeState(
        "!", 4, "Historical merge only", "historically merged; revision absent from the observed default branch"),
    "merged-other": ChangeState("!", 4, "Merged into another branch", "merged into another branch"),
    "merged-default": ChangeState(
        "!", CURRENT_CREDIT, "Merged", "merged; revision present on the observed default branch"),
    "other": ChangeState("@", 4, "Outside default branch", "outside the default branch"),
    "default": ChangeState("@", CURRENT_CREDIT, "On default branch", "on the default branch"),
}
ON_DEFAULT_BRANCH = {state for state, meaning in CHANGE_STATES.items() if meaning.credit_rank == CURRENT_CREDIT}
COMPARED_WITH_DEFAULT_BRANCH = ON_DEFAULT_BRANCH | {"merged-not-contained", "other"}


def validate_snapshot(snapshot):
    """Check saved or newly read records on their own; need_snapshot_for compares them with the settings."""
    keys(snapshot, ("version", "user", "user_id", "repos", "items", "candidates"),
         ("verified", "auto", "suggestions", "checked", "counted", "workflow"))
    need("checked" not in snapshot or day(snapshot["checked"]), "Invalid recorded check date.")
    need(type(snapshot["user_id"]) is int and snapshot["user_id"] > 0, "Invalid numeric account identity in the records.")
    need(type(snapshot["version"]) is int and snapshot["version"] == 1 and login(snapshot["user"]),
         "Unrecognized snapshot version or user.")
    repositories, items, candidates = snapshot["repos"], snapshot["items"], snapshot["candidates"]
    need(isinstance(repositories, dict) and all(repo(name) for name in repositories), "Invalid public repository facts.")
    for repository_facts in repositories.values():
        keys(repository_facts, ("id", "fork"), ("default_tip",))
        need("default_tip" not in repository_facts or isinstance(repository_facts["default_tip"], str)
             and SHA.fullmatch(repository_facts["default_tip"]), "Invalid default branch tip.")
        need(type(repository_facts["id"]) is int and repository_facts["id"] > 0 and type(repository_facts["fork"]) is bool,
             "Invalid public repository facts.")
    need(isinstance(items, dict), "Invalid observations.")
    for ref, facts in items.items():
        validate_facts(ref, facts, snapshot)
    need(isinstance(candidates, list) and len(candidates) == len(set(candidates))
         and all(scoped(ref, repositories) for ref in candidates), "Invalid discovery candidates.")
    if "counted" in snapshot:
        counted = snapshot["counted"]
        need(isinstance(counted, list) and all(isinstance(ref, str) and ref in items for ref in counted)
             and counted == sorted(set(counted)), "Invalid saved list of counted records.")
    need("verified" not in snapshot or snapshot["verified"] == {}, RETIRED_ATTESTATIONS)
    credits, suggestions = snapshot.get("auto", {}), snapshot.get("suggestions", [])
    need(isinstance(credits, dict) and isinstance(suggestions, list), "Malformed discovery records.")
    for issue, credit in credits.items():
        validate_credit(issue, credit, snapshot)
    suggested_links = set()
    for suggestion in suggestions:
        keys(suggestion, ("issue", "ref"))
        issue, change = scoped(suggestion["issue"], repositories, "#"), scoped(suggestion["ref"], repositories, "!@")
        need(ref_parts(change)[0] == ref_parts(issue)[0], "Invalid review link suggestion.")
        need((issue, change) not in suggested_links, "Duplicate review link suggestion.")
        suggested_links.add((issue, change))


def validate_facts(ref, facts, snapshot):
    """Check what the records say about one issue, pull request or commit."""
    scoped(ref, snapshot["repos"])
    repository, kind, number_or_sha = ref_parts(ref)
    keys(facts, ("own", "author_id", "state", "date"), ("sha",))
    author_id = facts["author_id"]
    need((author_id is None or type(author_id) is int and author_id > 0)
         and facts["own"] is (author_id == snapshot["user_id"]),
         "Recorded account attribution does not match the author's identity.")
    known_states = ISSUE_STATES if kind == "#" else {
        state for state, meaning in CHANGE_STATES.items() if meaning.kind == kind}
    need(facts["state"] in known_states and day(facts["date"]), "Invalid artifact facts.")
    need("sha" not in facts or isinstance(facts["sha"], str) and SHA.fullmatch(facts["sha"]), "Invalid revision.")
    need(kind != "@" or facts.get("sha") == number_or_sha, "Commit identity mismatch.")
    need(facts["state"] not in COMPARED_WITH_DEFAULT_BRANCH or "default_tip" in snapshot["repos"][repository],
         "Missing default branch tip in the records.")
    is_commit_or_merged = kind == "@" or facts["state"].startswith("merged-")
    need(("sha" in facts) == is_commit_or_merged, "Unexpected or missing implementation revision in saved record.")


def validate_credit(issue, credit, snapshot):
    """Check that the records themselves support a credit that FixLog gave without the user."""
    repositories, items = snapshot["repos"], snapshot["items"]
    repository, _, _ = ref_parts(scoped(issue, repositories, "#"))
    comes_from_comment = isinstance(credit, dict) and "comment_id" in credit
    keys(credit, ("ref", "revision", "event_id", "comment_id" if comes_from_comment else "bug_label"))
    change = scoped(credit["ref"], repositories, "!" if comes_from_comment else "!@")
    change_facts, issue_facts = items.get(change, {}), items.get(issue, {})
    need(ref_parts(change)[0] == repository and not repositories[repository]["fork"]
         and change_facts.get("own") is True and change_facts.get("state") in ON_DEFAULT_BRANCH
         and issue_facts.get("state") == "closed"
         and isinstance(credit["revision"], str) and change_facts.get("sha") == credit["revision"]
         and type(credit["event_id"]) is int and credit["event_id"] > 0, "Invalid recorded closure binding.")
    if comes_from_comment:
        need(type(credit["comment_id"]) is int and credit["comment_id"] > 0, "Invalid recorded maintainer link.")
    else:
        need(text_value(credit["bug_label"], 80) and credit["bug_label"] == credit["bug_label"].casefold(),
             "Invalid recorded bug label.")


def need_snapshot_for(config, snapshot):
    """Check the records, and that they belong to the user and the repositories in the settings."""
    validate_snapshot(snapshot)
    need(snapshot["user"] == config["user"], "Snapshot belongs to another configuration.")
    need(all(is_tracked(r, config["repositories"]) for r in snapshot["repos"])
         and all(source in snapshot["repos"] or wildcard_owner(source) for source in config["repositories"]),
         "Repository selection changed: sync before building.")


def implementation_choices(entry, state):
    """Yield the single shared attribution and integration ranking for each linked change."""
    rows = state["items"]
    anchor_repo, _, _ = ref_parts(subject(entry))
    for link in entry["implementations"]:
        key, relation = link["ref"], link["relation"]
        row = rows.get(key)
        need(row is not None, "Missing refreshed implementation; run sync.")
        if relation == "reference" or not row["own"]:
            continue
        rank, label = CHANGE_STATES[row["state"]].credit_rank, CHANGE_STATES[row["state"]].label
        change_repo, _, _ = ref_parts(key)
        need(link.get("reverted_by", key) in rows, "Missing refreshed revert; run sync.")
        if "reverted_by" in link and rows[link["reverted_by"]]["state"] in ON_DEFAULT_BRANCH:
            rank, label = 1, "Reverted"
        elif rank == CURRENT_CREDIT:
            if state["repos"][change_repo]["fork"]:
                rank, label = 5, "In fork"
            elif anchor_repo != change_repo:
                rank, label = 5, "In another repository"
            elif relation == "partial":
                rank, label = 6, "Partial contribution"
        yield rank, label, key, row


def qualifying_changes(entry, state):
    """Attributed changes accepted under the curated or GitHub closure rule."""
    need(subject(entry) in state["items"], "Missing refreshed subject; run sync.")
    return ((key, row) for rank, _, key, row in implementation_choices(entry, state) if rank == CURRENT_CREDIT)


def status(entry, state):
    """Return the strongest attributable contribution and its date."""
    anchor = subject(entry)
    case = state["items"].get(anchor)
    need(case is not None, "Missing refreshed subject; run sync.")
    choices = [(0, "Reported" if "issue" in entry and case["own"] else "No attributable implementation", case["date"])]
    choices.extend((rank, label, row["date"]) for rank, label, _, row in implementation_choices(entry, state))
    _, label, date = max(choices, key=lambda q: (q[0], q[2], q[1]))
    return label, date
