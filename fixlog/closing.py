"""Find candidate links in public text; require a structured closing event for credit."""

from collections import defaultdict
import re

from .model import Problem, REPO, SHA, bug_labels, need, ref_parts, subject

HINT = re.compile(
    rf"\b(?P<partial>(?:partially|partly)\s+)?"
    rf"(?:fix(?:es|ed)?|clos(?:e|es|ed)|resolv(?:e|es|ed))\b:?\s+"
    rf"(?P<issue>(?:https://github\.com/{REPO}/issues/|(?:{REPO})?#)[1-9][0-9]*)(?![\w/-])",
    re.IGNORECASE,
)


class MissingArtifact(Problem):
    """A separately probed artifact has a public 404."""


def hinted_issues(repo, text):
    """Recognize a small, deliberately strict subset of GitHub closing syntax."""
    if not isinstance(text, str) or len(text) > 65536:
        return set()
    out = set()
    for match in HINT.finditer(text):
        if match["partial"]:
            continue
        target = match["issue"].lower()
        prefix = f"https://github.com/{repo}/issues/"
        if target.startswith(prefix):
            target = "#" + target.removeprefix(prefix)
        if target.startswith("#"):
            target = repo + target
        try:
            r, kind, _ = ref_parts(target)
        except Problem:
            continue
        if r == repo and kind == "#":
            out.add(target)
    return out


def closing_event(api, issue, closed_at, utc_moment):
    repo, _, number = ref_parts(issue)
    events = {}
    for page in range(1, 11):
        body, more = api.get(f"/repos/{repo}/issues/{number}/timeline?per_page=100&page={page}")
        need(isinstance(body, list) and len(body) <= 100, "Invalid issue timeline; history was not replaced.")
        need(not more or body, "Incomplete issue timeline; history was not replaced.")
        for e in body:
            need(isinstance(e, dict), "Invalid issue timeline item.")
            kind = e.get("event")
            if kind not in ("closed", "reopened"):
                continue
            key = e.get("id")
            need(type(key) is int and key > 0 and key not in events, "Ambiguous issue timeline; history was not replaced.")
            events[key] = utc_moment(e.get("created_at")), e
        if not more:
            break
    else:
        raise Problem("Incomplete issue timeline; history was not replaced.")
    if not events:
        return None
    latest = max(at for at, _ in events.values())
    finalists = [(key, event) for key, (at, event) in events.items() if at == latest]
    if len(finalists) != 1:
        return None  # Event IDs identify events but do not settle simultaneous state transitions.
    key, event = finalists[0]
    sha = event.get("commit_id")
    if (event["event"] == "closed" and latest == utc_moment(closed_at)
            and isinstance(sha, str) and SHA.fullmatch(sha)
            and str(event.get("commit_url")).lower() == f"https://api.github.com/repos/{repo}/commits/{sha}"):
        return key, sha
    return None


def discover_links(api, config, state, previous, hints, observe, issues, utc_moment):
    """Return neutral suggestions plus records with exact same-repository GitHub closure evidence."""
    exclude = set(config["exclude"])
    manual = {subject(e) for e in config["entries"] if e["implementations"]}
    allowed = bug_labels(config)
    by_issue = defaultdict(set)
    # An exact previously observed closure is a reason to look again, not stale credit.
    old = previous.get("auto", {})
    for issue, row in old.items():
        if ref_parts(issue)[0] in state["repos"]:
            hints.setdefault(row["ref"], set()).add(issue)
    for ref, targets in hints.items():
        for issue in targets:
            if issue not in exclude and ref not in exclude and issue not in manual:
                by_issue[issue].add(ref)
    need(sum(map(len, by_issue.values())) <= 200,
         "Too many candidate issue links for one sync; narrow 'since'. History was not replaced.")
    for issue, refs in sorted(by_issue.items()):
        try:
            issue_row = observe(issue, optional=True)
        except MissingArtifact:
            if issue in old:
                raise
            continue
        if issue_row is None:
            need(issue not in old, "A previously linked subject is no longer an issue; review before refreshing.")
            continue
        info = issues[issue]
        views = [{"issue": issue, "ref": ref} for ref in sorted(refs)]
        labels = sorted(info["labels"] & allowed)
        if issue_row["state"] != "closed" or info["reason"] != "completed" or not labels:
            state["suggestions"].extend(views)
            continue
        repo, _, _ = ref_parts(issue)
        if state["repos"][repo]["fork"]:
            state["suggestions"].extend(views)
            continue

        event = closing_event(api, issue, info["closed_at"], utc_moment)
        choices = []
        if event:
            event_id, revision = event
            for match in views:
                ref = match["ref"]
                try:
                    row = observe(ref)
                except MissingArtifact:
                    if issue in old and old[issue]["ref"] == ref:
                        raise
                    continue
                if row["own"] and row["state"] in ("merged-default", "default") and row.get("sha") == revision:
                    choices.append((ref, row))
        pulls = [p for p in choices if ref_parts(p[0])[1] == "!"]
        commits = [p for p in choices if ref_parts(p[0])[1] == "@"]
        # Prefer a unique attributed PR to duplicate credit for the very same commit.
        pick = pulls[0] if len(pulls) == 1 else (commits[0] if len(commits) == 1 else None)
        if pick is None:
            state["suggestions"].extend(views)
            continue
        ref, row = pick
        state["items"][issue] = issue_row
        state["items"][ref] = row
        state["auto"][issue] = {"ref": ref, "revision": revision, "event_id": event_id,
                                "bug_label": labels[0]}
