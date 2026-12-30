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


def configuration(c):
    keys(c, ("version", "user", "repositories", "entries", "exclude"), ("since", "bug_labels"))
    labels = c.get("bug_labels", ["bug"])
    need(isinstance(labels, list) and all(text_value(label, 80) for label in labels),
         "Bug labels must be a list of public issue label names.")
    need(len(labels) == len(bug_labels(c)), "Duplicate bug labels.")
    need(type(c["version"]) is int and c["version"] == 1, 'The configuration needs "version": 1.')
    need(login(c["user"]), 'The "user" must be a GitHub login in lowercase, without the @.')
    repos = c["repositories"]
    need(isinstance(repos, list) and all(repo(r) or wildcard_owner(r) for r in repos) and len(set(repos)) == len(repos),
         "Repositories must be unique, lowercase owner/name strings, or owner/* for all public ones of an owner.")
    if "since" in c:
        need(day(c["since"]), 'The "since" date must look like 2026-01-31.')
    excludes = c["exclude"]
    need(isinstance(excludes, list) and all(scoped(x, repos) for x in excludes)
         and len(set(excludes)) == len(excludes), "Invalid exclusions.")
    entries = c["entries"]
    need(isinstance(entries, list), "Entries must be an array.")
    seen = set()
    for entry in entries:
        need(not isinstance(entry, dict) or "verification" not in entry, RETIRED_ATTESTATIONS)
        need(not isinstance(entry, dict) or "regression_tests" not in entry, RETIRED_TEST_LINKS)
        keys(entry, ("title", "implementations"),
             ("issue", "change", "description", "category", "featured", "tests", "test_source"))
        need(("issue" in entry) != ("change" in entry), "Use exactly one issue or change identifier.")
        key = scoped(subject(entry), repos, "#" if "issue" in entry else "!@")
        need(key not in seen, "Duplicate defect.")
        seen.add(key)
        need(text_value(entry["title"]), "Invalid title.")
        for f, limit in (("description", 1200), ("category", 80)):
            if f in entry:
                need(text_value(entry[f], limit), "Invalid editorial text.")
        need(type(entry.get("featured", False)) is bool, "Featured must be boolean.")
        impls = entry["implementations"]
        need(isinstance(impls, list), "Implementations must be an array.")
        used = set()
        for link in impls:
            keys(link, ("ref", "relation"), ("reverted_by",))
            ident = scoped(link["ref"], repos, "!@")
            need(ident not in used and link["relation"] in ("full", "partial", "reference"),
                 "Duplicate or invalid implementation relationship.")
            need(ident not in excludes or key in excludes, "This change is linked by a visible record; first remove the link or exclude that record.")
            used.add(ident)
            if "reverted_by" in link:
                rk = scoped(link["reverted_by"], repos, "!@")
                need(rk not in excludes or key in excludes, "This reversal is linked by a visible record; first remove the link or exclude that record.")
                need(rk != ident and ref_parts(rk)[0] == ref_parts(ident)[0],
                     "A revert must be a distinct change in the implementation repository.")
        if "change" in entry:
            need(key in used, "An issue-less entry must link its own implementation.")
        if "tests" in entry or "test_source" in entry:
            validate_test_links(entry)
            scoped(entry["test_source"]["change"], repos, "!@")
    return c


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


def validate_snapshot(s):
    """Check saved or newly read records on their own; need_snapshot_for compares them with the settings."""
    keys(s, ("version", "user", "user_id", "repos", "items", "candidates"),
         ("verified", "auto", "suggestions", "checked", "counted", "workflow"))
    need("checked" not in s or day(s["checked"]), "Invalid recorded check date.")
    need(type(s["user_id"]) is int and s["user_id"] > 0, "Invalid numeric account identity in the records.")
    need(type(s["version"]) is int and s["version"] == 1 and login(s["user"]), "Unrecognized snapshot version or user.")
    need(isinstance(s["repos"], dict) and all(repo(r) for r in s["repos"]), "Invalid public repository facts.")
    for meta in s["repos"].values():
        keys(meta, ("id", "fork"), ("default_tip",))
        if "default_tip" in meta:
            need(isinstance(meta["default_tip"], str) and SHA.fullmatch(meta["default_tip"]), "Invalid default branch tip.")
        need(type(meta["id"]) is int and meta["id"] > 0 and type(meta["fork"]) is bool,
             "Invalid public repository facts.")
    need(isinstance(s["items"], dict), "Invalid observations.")
    for key, row in s["items"].items():
        scoped(key, s["repos"])
        _, kind, ident = ref_parts(key)
        keys(row, ("own", "author_id", "state", "date"), ("sha",))
        aid = row["author_id"]
        need((aid is None or type(aid) is int and aid > 0) and row["own"] is (aid == s["user_id"]),
             "Recorded account attribution does not match the author's identity.")
        known_states = ISSUE_STATES if kind == "#" else {
            state for state, meaning in CHANGE_STATES.items() if meaning.kind == kind}
        need(row["state"] in known_states and day(row["date"]), "Invalid artifact facts.")
        need("sha" not in row or isinstance(row["sha"], str) and SHA.fullmatch(row["sha"]), "Invalid revision.")
        need(kind != "@" or row.get("sha") == ident, "Commit identity mismatch.")
        if row["state"] in COMPARED_WITH_DEFAULT_BRANCH:
            need("default_tip" in s["repos"][ref_parts(key)[0]], "Missing default branch tip in the records.")
        revision_expected = kind == "@" or (kind == "!" and row["state"].startswith("merged-"))
        need(("sha" in row) == revision_expected, "Unexpected or missing implementation revision in saved record.")
    need(isinstance(s["candidates"], list) and len(s["candidates"]) == len(set(s["candidates"]))
         and all(scoped(k, s["repos"]) for k in s["candidates"]), "Invalid discovery candidates.")
    if "counted" in s:
        counted = s["counted"]
        need(isinstance(counted, list) and all(isinstance(k, str) and k in s["items"] for k in counted)
             and counted == sorted(set(counted)), "Invalid saved list of counted records.")
    need("verified" not in s or s["verified"] == {}, RETIRED_ATTESTATIONS)
    auto = s.get("auto", {})
    suggestions = s.get("suggestions", [])
    need(isinstance(auto, dict) and isinstance(suggestions, list), "Malformed discovery records.")
    for issue, evidence in auto.items():
        repository, _, _ = ref_parts(scoped(issue, s["repos"], "#"))
        reported = isinstance(evidence, dict) and "comment_id" in evidence
        keys(evidence, ("ref", "revision", "event_id", "comment_id" if reported else "bug_label"))
        change = scoped(evidence["ref"], s["repos"], "!" if reported else "!@")
        row, issue_row = s["items"].get(change, {}), s["items"].get(issue, {})
        need(ref_parts(change)[0] == repository and not s["repos"][repository]["fork"]
             and row.get("own") is True and row.get("state") in ON_DEFAULT_BRANCH
             and issue_row.get("state") == "closed"
             and isinstance(evidence["revision"], str) and row.get("sha") == evidence["revision"]
             and type(evidence["event_id"]) is int and evidence["event_id"] > 0, "Invalid recorded closure binding.")
        if reported:
            need(type(evidence["comment_id"]) is int and evidence["comment_id"] > 0,
                 "Invalid recorded maintainer link.")
        else:
            need(text_value(evidence["bug_label"], 80)
                 and evidence["bug_label"] == evidence["bug_label"].casefold(), "Invalid recorded bug label.")
    seen = set()
    for row in suggestions:
        keys(row, ("issue", "ref"))
        r, _, _ = ref_parts(scoped(row["issue"], s["repos"], "#"))
        ref = scoped(row["ref"], s["repos"], "!@")
        need(ref_parts(ref)[0] == r, "Invalid review link suggestion.")
        pair = (row["issue"], ref)
        need(pair not in seen, "Duplicate review link suggestion.")
        seen.add(pair)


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
