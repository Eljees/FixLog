"""Repository-scoped identifiers, curation, observed facts and derived decisions."""

import datetime as dt
import re


class Problem(ValueError):
    """An input cannot support a public claim."""


def need(condition, message):
    if not condition:
        raise Problem(message)


LOGIN = r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?"
REPO = LOGIN + r"/[a-z0-9_.-]{1,100}"
REF = re.compile(rf"({REPO})([#!@])([1-9][0-9]*|[0-9a-f]{{40}})\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
NAT = re.compile(r"[1-9][0-9]*\Z")
SOURCE_PATH = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\Z")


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
        need(isinstance(s, str) and len(s) == 10, "Expected an ISO calendar date.")
        return dt.date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def text_value(x, limit=240):
    return isinstance(x, str) and 0 < len(x) <= limit and x.strip() == x and x.isprintable()


def keys(value, required, optional=()):
    need(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
         "Missing, unknown or malformed record field.")


def scoped(key, repos, kinds="#!@"):
    r, k, _ = ref_parts(key)
    need(r in repos and k in kinds, "Artifact is outside the configured public sources or has the wrong kind.")
    return key


def subject(entry):
    """An actual issue is best; a change-only record does not manufacture an issue."""
    return entry["issue"] if "issue" in entry else entry["change"]


def test_path(value):
    need(isinstance(value, str), "Use a repository-relative test path.")
    path, mark, fragment = value.partition("#")
    need(len(path) <= 240 and SOURCE_PATH.fullmatch(path)
         and not {".", ".."}.intersection(path.split("/")),
         "Use a repository-relative test path, not a URL or path traversal.")
    if mark:
        m = re.fullmatch(r"L([1-9][0-9]{0,6})(?:-L([1-9][0-9]{0,6}))?", fragment)
        need(m and int(m[1]) <= int(m[2] or m[1]) <= 1_000_000,
             "Use a positive line number or an ascending inclusive range, e.g. #L7-L11.")
    return value


def test_sources(entry):
    """Yield exact editorial bindings, including the earlier four-field format."""
    if "tests" in entry or "test_source" in entry:
        binding = entry.get("test_source")
        keys(binding, ("change", "revision"))
        change, sha = binding["change"], binding["revision"]
        need(ref_parts(change)[1] in "!@" and isinstance(sha, str) and SHA.fullmatch(sha),
             "Test paths need the exact credited change and revision.")
        tests = entry.get("tests")
        need(isinstance(tests, list) and tests, "Supply at least one test path.")
        for value in tests:
            yield change, sha, test_path(value)
    old = entry.get("regression_tests", [])
    need(isinstance(old, list), "Regression sources must be an array.")
    linked = {item["ref"] for item in entry["implementations"]}
    for source in old:
        keys(source, ("implementation", "revision", "path"), ("lines",))
        change, sha, path = (source[k] for k in ("implementation", "revision", "path"))
        need(isinstance(change, str) and change in linked and isinstance(sha, str) and SHA.fullmatch(sha),
             "The existing source must name a linked implementation and full revision.")
        need(isinstance(path, str) and "#" not in path, "Use a test file path.")
        if "lines" in source:
            lines = source["lines"]
            need(isinstance(lines, list) and len(lines) == 2 and all(type(n) is int for n in lines),
                 "Use an inclusive range of two positive source line numbers.")
            path += f"#L{lines[0]}-L{lines[1]}"
        yield change, sha, test_path(path)


def checked_tests(entry, state):
    """Separate active links from stale bindings without deriving new permission."""
    current = {(key, row["sha"]) for key, row in qualifying_changes(entry, state)}
    active, stale = [], []
    for key, sha, path in test_sources(entry):
        if (key, sha) in current:
            repo, _, _ = ref_parts(key)
            active.append((key, path, f"https://github.com/{repo}/blob/{sha}/{path}"))
        else:
            stale.append(path)
    return sorted(active), sorted(stale)


def bug_labels(config):
    return {label.casefold() for label in config.get("bug_labels", ["bug"])}


def journal_entries(config, state):
    """Editorial text and explicit implementation decisions have separate precedence."""
    excluded = set(config["exclude"])
    labels = bug_labels(config)
    automatic = {}
    for issue, observed in state.get("auto", {}).items():
        if issue in excluded or observed["ref"] in excluded:
            continue
        _, _, number = ref_parts(issue)
        if "comment_id" in observed and labels:
            evidence = {"maintainer_record": observed["comment_id"]}
            relation = "maintainer-link"
        elif observed.get("bug_label") in labels:
            evidence = {"closing_record": observed["event_id"], "bug_label": observed["bug_label"]}
            relation = "closure"
        else:
            continue
        automatic[issue] = {"issue": issue, "title": f"Public issue #{number}", **evidence,
                            "implementations": [{"ref": observed["ref"], "relation": relation}]}
    for entry in config["entries"]:
        key = subject(entry)
        if key in excluded:
            continue
        observed = automatic.pop(key, None)
        if observed and not entry["implementations"]:
            yield {**observed, **entry, "implementations": observed["implementations"]}
        else:
            yield entry
    yield from automatic.values()


def review_suggestions(config, state):
    visible_subjects = {subject(e) for e in journal_entries(config, state) if e["implementations"]}
    excluded = set(config["exclude"])
    return [s for s in state.get("suggestions", [])
            if s["issue"] not in visible_subjects and s["issue"] not in excluded and s["ref"] not in excluded]


def configuration(c):
    keys(c, ("version", "user", "repositories", "entries", "exclude"), ("since", "bug_labels"))
    labels = c.get("bug_labels", ["bug"])
    need(isinstance(labels, list) and all(text_value(label, 80) for label in labels),
         "Bug labels must be a list of public issue label names.")
    need(len(labels) == len(bug_labels(c)), "Duplicate bug labels.")
    need(type(c["version"]) is int and c["version"] == 1 and login(c["user"]), "Invalid configuration version or user.")
    repos = c["repositories"]
    need(isinstance(repos, list) and all(repo(r) for r in repos) and len(set(repos)) == len(repos),
         "Repositories must be unique, lowercase owner/name strings.")
    if "since" in c:
        need(day(c["since"]), "Invalid discovery start date.")
    excludes = c["exclude"]
    need(isinstance(excludes, list) and all(scoped(x, repos) for x in excludes)
         and len(set(excludes)) == len(excludes), "Invalid exclusions.")
    entries = c["entries"]
    need(isinstance(entries, list), "Entries must be an array.")
    seen = set()
    for entry in entries:
        keys(entry, ("title", "implementations"),
             ("issue", "change", "description", "category", "featured", "verification", "regression_tests", "tests", "test_source"))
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
        sources = list(test_sources(entry))
        need(len(set(sources)) == len(sources), "Duplicate test source.")
        for change, _, _ in sources:
            scoped(change, repos, "!@")
        if "verification" in entry:
            need("issue" in entry, "Public issue attestation requires an issue record.")
            v = entry["verification"]
            keys(v, ("implementation", "issue_comment_id", "revision"))
            need(v["implementation"] in used and type(v["issue_comment_id"]) is int and v["issue_comment_id"] > 0
                 and isinstance(v["revision"], str) and SHA.fullmatch(v["revision"]),
                 "Verification must identify a linked change, its revision and a public issue comment.")
    return c


STATES = {"#": {"open", "closed", "reopened"}, "!": {"open", "closed-unmerged", "merged-default", "merged-other", "merged-not-contained"},
          "@": {"default", "other"}}


def validate_state(c, s, *, allow_unpinned=False):
    keys(s, ("version", "user", "repos", "items", "candidates", "verified"), ("user_id", "auto", "suggestions", "checked", "counted"))
    need("checked" not in s or day(s["checked"]), "Invalid recorded check date.")
    uid = s.get("user_id")
    need((allow_unpinned and uid is None) or (type(uid) is int and uid > 0), "Missing numeric account identity; run sync.")
    need(type(s["version"]) is int and s["version"] == 1 and s["user"] == c["user"], "Snapshot belongs to another configuration.")
    need(isinstance(s["repos"], dict) and set(s["repos"]) == set(c["repositories"]),
         "Repository selection changed: sync before building.")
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
        keys(row, ("own", "state", "date"), ("sha", "author_id"))
        if not allow_unpinned or "author_id" in row:
            aid = row.get("author_id")
            need("author_id" in row and (aid is None or type(aid) is int and aid > 0)
                 and row["own"] is (aid is not None and aid == uid),
                 "Recorded account attribution does not match the author's identity.")
        need(type(row["own"]) is bool and row["state"] in STATES[kind] and day(row["date"]), "Invalid artifact facts.")
        need("sha" not in row or isinstance(row["sha"], str) and SHA.fullmatch(row["sha"]), "Invalid revision.")
        need(kind != "@" or row.get("sha") == ident, "Commit identity mismatch.")
        if not allow_unpinned and row["state"] in ("merged-default", "merged-not-contained", "default", "other"):
            need("default_tip" in s["repos"][ref_parts(key)[0]], "Missing default branch comparison; run sync.")
        revision_expected = kind == "@" or (kind == "!" and row["state"].startswith("merged-"))
        need(("sha" in row) == revision_expected, "Unexpected or missing implementation revision in saved record.")
    need(isinstance(s["candidates"], list) and len(s["candidates"]) == len(set(s["candidates"]))
         and all(scoped(k, s["repos"]) for k in s["candidates"]), "Invalid discovery candidates.")
    if "counted" in s:
        counted = s["counted"]
        need(isinstance(counted, list) and all(isinstance(k, str) and k in s["items"] for k in counted)
             and counted == sorted(set(counted)), "Invalid saved list of counted records.")
    need(isinstance(s["verified"], dict), "Invalid verification records.")
    for k, v in s["verified"].items():
        scoped(k, s["repos"], "#")
        keys(v, ("implementation", "revision", "reviewer", "issue_comment_id"), ("reviewer_id",))
        if not allow_unpinned or "reviewer_id" in v:
            need(type(v.get("reviewer_id")) is int and v["reviewer_id"] > 0 and v["reviewer_id"] != uid,
                 "Verification must be attributed to a distinct account identity.")
        scoped(v["implementation"], s["repos"], "!@")
        need(isinstance(v["revision"], str) and SHA.fullmatch(v["revision"])
             and login(v["reviewer"])
             and type(v["issue_comment_id"]) is int and v["issue_comment_id"] > 0, "Invalid verification record.")
    auto = s.get("auto", {})
    suggestions = s.get("suggestions", [])
    need(isinstance(auto, dict) and isinstance(suggestions, list), "Malformed discovery records.")
    for issue, evidence in auto.items():
        repo, _, _ = ref_parts(scoped(issue, s["repos"], "#"))
        reported = isinstance(evidence, dict) and "comment_id" in evidence
        keys(evidence, ("ref", "revision", "event_id", "comment_id" if reported else "bug_label"))
        change = scoped(evidence["ref"], s["repos"], "!" if reported else "!@")
        row, issue_row = s["items"].get(change, {}), s["items"].get(issue, {})
        need(ref_parts(change)[0] == repo and not s["repos"][repo]["fork"]
             and row.get("own") is True and row.get("state") in ("merged-default", "default")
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
    return s


CURRENT_CREDIT = 7


def implementation_choices(entry, state):
    """Yield the single shared attribution and integration ranking for each linked change."""
    rows = state["items"]
    anchor_repo, _, _ = ref_parts(subject(entry))
    for link in entry["implementations"]:
        key, relation = link["ref"], link["relation"]
        row = rows.get(key)
        need(row is not None, "Missing refreshed implementation; run sync.")
        r, kind, _ = ref_parts(key)
        if relation == "reference" or not row["own"]:
            continue
        reverted = False
        if "reverted_by" in link:
            revert = rows.get(link["reverted_by"])
            need(revert is not None, "Missing refreshed revert; run sync.")
            reverted = revert["state"] in ("merged-default", "default")
        if reverted:
            rank, label = 1, "Reverted"
        elif row["state"] == "closed-unmerged":
            rank, label = 2, "Closed without merge"
        elif row["state"] == "open":
            rank, label = 3, "Proposed"
        elif row["state"] == "merged-not-contained":
            rank, label = 4, "Historical merge only"
        elif row["state"] == "merged-other":
            rank, label = 4, "Merged into another branch"
        elif row["state"] == "other":
            rank, label = 4, "Outside default branch"
        elif state["repos"][r]["fork"]:
            rank, label = 5, "In fork"
        elif anchor_repo != r:
            rank, label = 5, "In another repository"
        elif relation == "partial":
            rank, label = 6, "Partial contribution"
        else:
            rank, label = CURRENT_CREDIT, "Merged" if kind == "!" else "On default branch"
        yield rank, label, key, row


def qualifying_changes(entry, state):
    """Attributed changes accepted under the curated or GitHub closure rule."""
    need(subject(entry) in state["items"], "Missing refreshed subject; run sync.")
    return ((key, row) for rank, _, key, row in implementation_choices(entry, state) if rank == CURRENT_CREDIT)


def status(entry, state):
    """Return the strongest attributable contribution, its attestation, and date."""
    anchor = subject(entry)
    case = state["items"].get(anchor)
    need(case is not None, "Missing refreshed subject; run sync.")
    choices = [(0, "Reported" if "issue" in entry and case["own"] else "No attributable implementation", case["date"])]
    okay = set()
    for rank, label, key, row in implementation_choices(entry, state):
        choices.append((rank, label, row["date"]))
        if rank == CURRENT_CREDIT:
            okay.add((key, row.get("sha")))
    _, label, date = max(choices, key=lambda q: (q[0], q[2], q[1]))
    att = None
    requested = entry.get("verification")
    obs = state.get("verified", {}).get(anchor)
    if requested and obs and all(obs.get(k) == v for k, v in requested.items()):
        if (obs["implementation"], obs["revision"]) in okay and case["state"] == "closed":
            att = obs
    return label, att, date
