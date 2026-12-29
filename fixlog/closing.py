"""Separate discovery text, exact closing events and maintainer-reported links."""

from collections import defaultdict
import re

from .model import Problem, REPO, SHA, bug_labels, has_fix_link, need, ref_parts, subject, url

HINT = re.compile(
    rf"\b(?P<partial>(?:partially|partly)\s+)?"
    rf"(?:fix(?:es|ed)?|clos(?:e|es|ed)|resolv(?:e|es|ed))\b:?\s+"
    rf"(?P<issue>(?:https://github\.com/{REPO}/issues/|(?:{REPO})?#)[1-9][0-9]*)(?![\w/-])",
    re.IGNORECASE,
)

# One sync judges at most this many links that it hasn't recorded before.
MAX_NEW_LINKS_PER_SYNC = 200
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


def within_closing_time_tolerance(event_time, issue_closed_at):
    """Whether two times are at most five seconds apart: GitHub stamps an issue and its closing event separately.

    Times this close don't show that the event closed the issue. That comes from issue_timeline: it reads the
    issue's own events and returns the latest close only when no other close or reopening is as late or later.
    """
    return abs((event_time - issue_closed_at).total_seconds()) <= 5


def closing_commit_sha(repo, latest_close, issue_closed_at):
    """The commit in this repository that the latest closing event names, if its time fits the issue's."""
    event_time, event = latest_close
    sha = event.get("commit_id")
    if (within_closing_time_tolerance(event_time, issue_closed_at) and isinstance(sha, str) and SHA.fullmatch(sha)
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


def discover_links(api, config, state, previous, closing_mentions, other_mentions, observe, issues, pulls, utc_moment):
    """Credit closed issues to the change that closed them, and list the other linked pairs as suggestions.

    closing_mentions maps a change to the issues its text says it closes; other_mentions, to those after "Refs".
    GitHub's own closing event wins over the owner's report in a comment.
    """
    excluded_refs = set(config["exclude"])
    manually_decided_subjects = {subject(e) for e in config["entries"] if has_fix_link(e)}
    # Pairs the user linked, as a fix or as a reference. Another change can still be credited for the same issue.
    manually_classified_links = {(subject(e), link["ref"]) for e in config["entries"] for link in e["implementations"]}
    allowed_bug_labels = bug_labels(config)
    # Earlier credit is a reason to reobserve, not permission to keep it.
    previous_credits = previous.get("auto", {})
    for issue, credit in previous_credits.items():
        if ref_parts(issue)[0] in state["repos"]:
            mentions = other_mentions if "comment_id" in credit else closing_mentions
            mentions.setdefault(credit["ref"], set()).add(issue)
    mentions_by_issue = defaultdict(dict)
    for mentions, says_it_closes in ((other_mentions, False), (closing_mentions, True)):
        for ref, mentioned_issues in mentions.items():
            for issue in mentioned_issues:
                if (issue not in excluded_refs and ref not in excluded_refs and issue not in manually_decided_subjects
                        and (issue, ref) not in manually_classified_links):
                    mentions_by_issue[issue][ref] = says_it_closes
    previously_credited_links = {(issue, credit["ref"]) for issue, credit in previous_credits.items()}
    need(sum((issue, ref) not in previously_credited_links
             for issue, refs in mentions_by_issue.items() for ref in refs) <= MAX_NEW_LINKS_PER_SYNC,
         "Too many candidate issue links for one sync; narrow 'since'. History was not replaced.")

    def observe_change(issue, ref):
        try:
            return observe(ref)
        except MissingArtifact:
            if issue in previous_credits and previous_credits[issue]["ref"] == ref:
                raise
            return None

    for issue, refs in sorted(mentions_by_issue.items()):
        try:
            issue_row = observe(issue, optional=True)
        except MissingArtifact:
            if issue in previous_credits:
                raise
            continue
        if issue_row is None:
            need(issue not in previous_credits,
                 "A previously linked subject is no longer an issue; review before refreshing.")
            continue
        issue_details = issues[issue]
        suggested_links = [{"issue": issue, "ref": ref} for ref in sorted(refs)]
        matching_labels = sorted(issue_details["labels"] & allowed_bug_labels)
        repo, _, _ = ref_parts(issue)
        closing_refs = [ref for ref in sorted(refs) if refs[ref] and matching_labels]
        reportable_pulls = [ref for ref in sorted(refs) if ref_parts(ref)[1] == "!"] if (
            allowed_bug_labels and (matching_labels or not issue_details["labels"])) else []
        if (issue_row["state"] != "closed" or issue_details["reason"] != "completed" or state["repos"][repo]["fork"]
                or not (closing_refs or reportable_pulls)):
            state["suggestions"].extend(suggested_links)
            continue

        timeline = issue_timeline(api, issue, utc_moment)
        latest_close, _, _ = timeline
        new_credit = None
        if latest_close:
            issue_closed_at = utc_moment(issue_details["closed_at"])
            closing_sha = closing_commit_sha(repo, latest_close, issue_closed_at)
            if closing_sha and closing_refs:
                matching_changes = []
                for ref in closing_refs:
                    change_row = observe_change(issue, ref)
                    if (change_row and change_row["own"] and change_row["state"] in ("merged-default", "default")
                            and change_row.get("sha") == closing_sha):
                        matching_changes.append(ref)
                matching_pulls = [ref for ref in matching_changes if ref_parts(ref)[1] == "!"]
                matching_commits = [ref for ref in matching_changes if ref_parts(ref)[1] == "@"]
                # Prefer a unique attributed PR over duplicate credit for the same commit.
                credited_ref = matching_pulls[0] if len(matching_pulls) == 1 else (
                    matching_commits[0] if len(matching_commits) == 1 else None)
                if credited_ref is not None:
                    new_credit = {"ref": credited_ref, "revision": closing_sha, "event_id": latest_close[1]["id"],
                                  "bug_label": matching_labels[0]}
            closer = latest_close[1].get("actor")
            if (new_credit is None and reportable_pulls and isinstance(closer, dict)
                    and closer.get("id") == state["user_id"] and latest_close[1].get("commit_id") is None
                    and latest_close[1].get("commit_url") is None):
                other_events = timeline[2]
                comments = owner_comments(issue, timeline, issue_closed_at, state["user_id"], utc_moment)
                receipts_by_pull = {}
                if comments:
                    for ref in reportable_pulls:
                        if not any(same_pull(event, ref, state["repos"][repo]["id"]) for event in other_events):
                            continue
                        change_row = observe_change(issue, ref)
                        if change_row and ref in pulls:
                            receipts = maintainer_receipts(issue, ref, change_row, pulls[ref], other_events, comments)
                            if receipts:
                                receipts_by_pull[ref] = receipts
                if len(receipts_by_pull) == 1:
                    ref, receipts = next(iter(receipts_by_pull.items()))
                    newest_comment_time = max(when for when, _ in comments)
                    newest_comment_ids = {item["id"] for when, item in comments if when == newest_comment_time}
                    matching_comment_ids = {key for when, key in receipts if when == newest_comment_time}
                    if matching_comment_ids == newest_comment_ids:
                        new_credit = {"ref": ref, "revision": observe(ref)["sha"],
                                      "event_id": latest_close[1]["id"], "comment_id": min(matching_comment_ids)}


        if new_credit is None:
            state["suggestions"].extend(suggested_links)
        else:
            state["items"][issue] = issue_row
            state["items"][new_credit["ref"]] = observe(new_credit["ref"])
            state["auto"][issue] = new_credit
