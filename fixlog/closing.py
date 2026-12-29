"""Separate discovery text, exact closing events and maintainer-reported links."""

from collections import defaultdict
import re

from .model import Problem, REPO, SHA, bug_labels, decides, need, ref_parts, subject, url

HINT = re.compile(
    rf"\b(?P<partial>(?:partially|partly)\s+)?"
    rf"(?:fix(?:es|ed)?|clos(?:e|es|ed)|resolv(?:e|es|ed))\b:?\s+"
    rf"(?P<issue>(?:https://github\.com/{REPO}/issues/|(?:{REPO})?#)[1-9][0-9]*)(?![\w/-])",
    re.IGNORECASE,
)

# One sync judges at most this many links that it hasn't recorded before.
NEW_LINKS = 200
NUMBER = r"[1-9][0-9]*"
REFS = re.compile(rf"(?im)^refs?\s+(#{NUMBER}(?:(?:,\s*(?:and\s+)?|\s+and\s+)#{NUMBER})*)(?=[.;\s]|$)")
PARTIAL_LINK = re.compile(
    rf"\b(?:partial (?:coverage of|fix for)|(?:partially|partly) (?:fix(?:es|ed)?|closes?|resolves?))"
    rf"\s+#{NUMBER}\b", re.IGNORECASE,
)
PARTIAL_REPORT = re.compile(
    r"\b(?:partial (?:fix|coverage|verification)|(?:partly|partially) (?:fixed|resolved|verified)|"
    r"not (?:fully )?(?:fixed|resolved)|pending verification|still fails)\b", re.IGNORECASE,
)


def referenced_issues(repo, text):
    """A PR's Refs list can suggest scoped candidates but cannot establish a fix."""
    if not isinstance(text, str) or len(text) > 65536:
        return set()
    return {repo + target for group in REFS.findall(text) for target in re.findall(rf"#{NUMBER}", group)}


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


def issue_timeline(api, issue, utc_moment):
    repo, _, number = ref_parts(issue)
    events, evidence = {}, []
    for page in range(1, 11):
        body, more = api.get(f"/repos/{repo}/issues/{number}/timeline?per_page=100&page={page}")
        need(isinstance(body, list) and len(body) <= 100, "Invalid issue timeline; history was not replaced.")
        need(not more or body, "Incomplete issue timeline; history was not replaced.")
        for e in body:
            need(isinstance(e, dict), "Invalid issue timeline item.")
            kind = e.get("event")
            if kind in ("closed", "reopened"):
                key = e.get("id")
                need(type(key) is int and key > 0 and key not in events, "Ambiguous issue timeline; history was not replaced.")
                events[key] = utc_moment(e.get("created_at")), e
            elif kind in ("commented", "referenced", "cross-referenced"):
                evidence.append(e)
        if not more:
            break
    else:
        raise Problem("Incomplete issue timeline; history was not replaced.")
    if not events:
        return None, (), evidence
    latest = max(at for at, _ in events.values())
    finalists = [(at, event) for at, event in events.values() if at == latest]
    if len(finalists) != 1 or finalists[0][1]["event"] != "closed":
        return None, (), evidence  # Event IDs don't order simultaneous state transitions.
    return finalists[0], [at for at, _ in events.values() if at != latest], evidence


def same_closing(at, closed_at):
    """GitHub stamps an issue and its closing event separately, often a second apart."""
    return abs((at - closed_at).total_seconds()) <= 5


def exact_close(repo, close, closed_at):
    at, event = close
    sha = event.get("commit_id")
    if (same_closing(at, closed_at) and isinstance(sha, str) and SHA.fullmatch(sha)
            and str(event.get("commit_url")).lower() == f"https://api.github.com/repos/{repo}/commits/{sha}"):
        return sha
    return None


def receipt_matches(body, ref, branch, sha):
    """Recognize an explicit on-branch receipt, not arbitrary claims in discussion."""
    if not isinstance(body, str) or len(body) > 65536 or PARTIAL_REPORT.search(body):
        return False
    repo, _, number = ref_parts(ref)
    lines = [line for line in body.strip().splitlines() if line.strip()]
    if lines and re.fullmatch(r"#{1,6} .+", lines[0]):
        lines = lines[1:]
    prefix = f"Verified on `{branch}` at "
    if not lines or not lines[0].startswith(prefix):
        return False
    commit_url = re.escape(f"https://github.com/{repo}/commit/{sha}")
    pull_url = re.escape(url(ref))
    rule = (rf"(?:\[(?P<link>[a-f0-9]{{7,40}})\]\({commit_url}\)|(?P<short>[a-f0-9]{{7,40}})) "
            rf"after (?:\[PR #{number}\]\({pull_url}\)|#{number})\.(?:\s|$)")
    match = re.match(rule, lines[0][len(prefix):], re.IGNORECASE)
    if not match or not sha.startswith((match["link"] or match["short"]).lower()):
        return False
    if match["link"]:
        return True
    if any(line.lstrip().startswith(("```", "~~~")) for line in lines[1:]):
        return False
    return any(not line.startswith((">", " ", "\t")) and re.search(
        rf"(?:^| · )\[Merge\]\({commit_url}\)(?=$| · )", line, re.IGNORECASE) for line in lines[1:])


def same_pull(item, ref, repo_id):
    if item.get("event") != "cross-referenced":
        return False
    source = item.get("source")
    candidate = source.get("issue") if isinstance(source, dict) else None
    if not isinstance(candidate, dict):
        return False
    pull, repository = candidate.get("pull_request"), candidate.get("repository")
    return (isinstance(pull, dict) and str(pull.get("html_url")).lower() == url(ref)
            and str(candidate.get("html_url")).lower() == url(ref)
            and isinstance(repository, dict) and repository.get("id") == repo_id)


def owner_comments(issue, timeline, closed_at, uid, utc_moment):
    """Get owner comments in the current closing cycle without ordering distinct links."""
    (at, _), earlier, evidence = timeline
    repo, _, number = ref_parts(issue)
    issue_url = f"https://api.github.com/repos/{repo}/issues/{number}"
    reports = []
    for item in evidence:
        by, key = item.get("user"), item.get("id")
        if (item["event"] != "commented" or not isinstance(by, dict) or by.get("id") != uid
                or by.get("type") != "User" or type(key) is not int or key <= 0
                or str(item.get("html_url")).lower() != url(issue) + f"#issuecomment-{key}"
                or str(item.get("issue_url")).lower() != issue_url):
            continue
        created, when = (utc_moment(item.get(field)) for field in ("created_at", "updated_at"))
        if created <= when <= min(at, closed_at) and not any(t >= when for t in earlier):
            reports.append((when, item))
    return reports


def maintainer_receipts(issue, ref, row, pull, events, reports):
    """Return exact reports for this pair; a later report cannot erase another pair."""
    if not row["own"] or row["state"] != "merged-default":
        return []
    repo, _, number = ref_parts(issue)
    sha = row["sha"]
    if any(match.group().lower().endswith(f"#{number}") for match in PARTIAL_LINK.finditer(pull["body"])):
        return []
    merge_url = f"https://api.github.com/repos/{repo}/commits/{sha}"
    if not any(event["event"] == "referenced" and event.get("commit_id") == sha
               and str(event.get("commit_url")).lower() == merge_url for event in events):
        return []
    return [(when, item["id"]) for when, item in reports
            if when >= pull["merged_at"] and item.get("author_association") == "OWNER"
            and receipt_matches(item.get("body"), ref, pull["branch"], sha)]


def discover_links(api, config, state, previous, hints, references, observe, issues, pulls, utc_moment):
    """Share the issue read; exact GitHub closure wins over a maintainer report."""
    exclude = set(config["exclude"])
    manual = {subject(e) for e in config["entries"] if decides(e)}
    # What the user said about one change stands for that change only.
    judged = {(subject(e), link["ref"]) for e in config["entries"] for link in e["implementations"]}
    allowed = bug_labels(config)
    # Earlier credit is a reason to reobserve, not permission to keep it.
    old = previous.get("auto", {})
    for issue, row in old.items():
        if ref_parts(issue)[0] in state["repos"]:
            source = references if "comment_id" in row else hints
            source.setdefault(row["ref"], set()).add(issue)
    by_issue = defaultdict(dict)
    for source, exact in ((references, False), (hints, True)):
        for ref, targets in source.items():
            for issue in targets:
                if issue not in exclude and ref not in exclude and issue not in manual and (issue, ref) not in judged:
                    by_issue[issue][ref] = exact
    recorded = {(issue, row["ref"]) for issue, row in old.items()}
    need(sum((issue, ref) not in recorded for issue, refs in by_issue.items() for ref in refs) <= NEW_LINKS,
         "Too many candidate issue links for one sync; narrow 'since'. History was not replaced.")

    def observe_change(issue, ref):
        try:
            return observe(ref)
        except MissingArtifact:
            if issue in old and old[issue]["ref"] == ref:
                raise
            return None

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
        repo, _, _ = ref_parts(issue)
        exact_refs = [ref for ref in sorted(refs) if refs[ref] and labels]
        report_refs = [ref for ref in sorted(refs) if ref_parts(ref)[1] == "!"] if (
            allowed and (labels or not info["labels"])) else []
        if (issue_row["state"] != "closed" or info["reason"] != "completed" or state["repos"][repo]["fork"]
                or not (exact_refs or report_refs)):
            state["suggestions"].extend(views)
            continue

        timeline = issue_timeline(api, issue, utc_moment)
        close, _, _ = timeline
        result = None
        if close:
            closed_at = utc_moment(info["closed_at"])
            revision = exact_close(repo, close, closed_at)
            if revision and exact_refs:
                choices = []
                for ref in exact_refs:
                    row = observe_change(issue, ref)
                    if row and row["own"] and row["state"] in ("merged-default", "default") and row.get("sha") == revision:
                        choices.append(ref)
                pr_refs = [ref for ref in choices if ref_parts(ref)[1] == "!"]
                commits = [ref for ref in choices if ref_parts(ref)[1] == "@"]
                # Prefer a unique attributed PR over duplicate credit for the same commit.
                pick = pr_refs[0] if len(pr_refs) == 1 else (commits[0] if len(commits) == 1 else None)
                if pick is not None:
                    result = {"ref": pick, "revision": revision, "event_id": close[1]["id"], "bug_label": labels[0]}
            actor = close[1].get("actor")
            if (result is None and report_refs and isinstance(actor, dict) and actor.get("id") == state["user_id"]
                    and close[1].get("commit_id") is None and close[1].get("commit_url") is None):
                events = timeline[2]
                comments = owner_comments(issue, timeline, closed_at, state["user_id"], utc_moment)
                pairs = {}
                if comments:
                    for ref in report_refs:
                        if not any(same_pull(event, ref, state["repos"][repo]["id"]) for event in events):
                            continue
                        row = observe_change(issue, ref)
                        if row and ref in pulls:
                            good = maintainer_receipts(issue, ref, row, pulls[ref], events, comments)
                            if good:
                                pairs[ref] = good
                if len(pairs) == 1:
                    ref, good = next(iter(pairs.items()))
                    newest = max(when for when, _ in comments)
                    final_ids = {item["id"] for when, item in comments if when == newest}
                    matched = {key for when, key in good if when == newest}
                    if matched == final_ids:
                        result = {"ref": ref, "revision": observe(ref)["sha"],
                                  "event_id": close[1]["id"], "comment_id": min(matched)}


        if result is None:
            state["suggestions"].extend(views)
        else:
            state["items"][issue] = issue_row
            state["items"][result["ref"]] = observe(result["ref"])
            state["auto"][issue] = result
