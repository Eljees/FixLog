import argparse
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

from .curation import RELATIONS, edit
from .github import GitHub, collect
from .model import (Problem, checked_tests, configuration, day, journal_entries, need, normalize_github_login,
                    normalize_repository_name, qualifying_changes, ref_parts, review_suggestions, subject, url, validate_state)
from .render import MARK, render
from .workflow_settings import settings_in_force


def encode(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def pairs(items):
    result = {}
    for k, v in items:
        need(k not in result, "Duplicate JSON key.")
        result[k] = v
    return result


def bytes_or_none(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def parse_fixlog_json(content):
    """What fixlog.json says, or None without the file. Settings can be missing from it, so they aren't checked yet."""
    if content is None:
        return None
    try:
        fixlog_json = json.loads(content, object_pairs_hook=pairs)
    except json.JSONDecodeError as exc:
        raise Problem(f"fixlog.json isn't valid JSON: line {exc.lineno}, column {exc.colno}: {exc.msg}.") from None
    need(isinstance(fixlog_json, dict), "fixlog.json must hold one JSON object.")
    return fixlog_json


def write(path, content):
    if path.exists() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.chmod(0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def writer(root):
    lock = root / ".fixlog.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Problem("Another writer may be running. See GUIDE.md for interrupted runs.") from None
    os.close(fd)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def utc_today():
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def snapshot_facts_to_compare(state, include_candidates=True):
    """The part of a snapshot that has to differ before a refresh saves a new one.

    The check date and the position of a known default branch are left out. The list of candidates is optional.
    """
    return {
        **{name: value for name, value in state.items()
           if name != "checked" and (include_candidates or name != "candidates")},
        "repos": {name: {key: True if key == "default_tip" else value for key, value in meta.items()}
                  for name, meta in state["repos"].items()},
    }


def date_view(config, state, when):
    out = [f"Recorded fix activity for {when} UTC (saved observations):"]
    for entry in sorted(journal_entries(config, state), key=subject):
        anchor = subject(entry)
        changes = sorted(key for key, row in qualifying_changes(entry, state) if row["date"] == when)
        if changes:
            note = f" (issue {state['items'][anchor]['state']})" if "issue" in entry else ""
            if "maintainer_record" in entry:
                note += " (maintainer-linked)"
            out.append(f"{anchor} | {entry['title']}{note}")
            for key in changes:
                basis = "PR merge date" if ref_parts(key)[1] == "!" else "Committer date, not landing date"
                out.append(f"  {basis}: {key}")
    if len(out) == 1:
        out.append("No qualifying changes recorded.")
    return "\n".join(out)


def run(args, api=None):
    root = args.root
    config_path, state_path, readme = root/"fixlog.json", root/"data"/"records.json", root/"README.md"
    need(not any(p.is_symlink() for p in (config_path, root/"data", state_path, readme, root/".fixlog.lock")),
         "Journal configuration, data and README must not be symbolic links.")
    if args.command == "init":
        root.mkdir(parents=True, exist_ok=True)
        with writer(root):
            need(not config_path.exists() and not state_path.exists() and not readme.exists(),
                 "Initialize in an empty directory without an existing configuration, records or README.")
            c = {"version": 1, "user": normalize_github_login(args.user),
                 "repositories": [normalize_repository_name(r) for r in args.repo], "entries": [], "exclude": []}
            if args.since:
                c["since"] = args.since
            write(config_path, encode(configuration(c)))
        print("Created fixlog.json. Next: fixlog sync, then fixlog review." if c["repositories"] else
              'Created fixlog.json. No repository is tracked yet: list each one in "repositories", '
              'such as "owner/name", or "owner/*" for all public ones, before fixlog sync.')
        return 0
    if args.command == "today":
        when = args.date if args.date is not None else utc_today()
        need(day(when), "Use YYYY-MM-DD for a valid UTC date.")
    fixlog_json_bytes, records_bytes = bytes_or_none(config_path), bytes_or_none(state_path)
    fixlog_json = parse_fixlog_json(fixlog_json_bytes)
    records = None if records_bytes is None else json.loads(records_bytes, object_pairs_hook=pairs)
    c, workflow_record = settings_in_force(root, fixlog_json, records)

    def saved_snapshot():
        need(records is not None, "No records yet; run fixlog sync first.")
        return validate_state(c, records)

    def need_unchanged_files():
        need((bytes_or_none(config_path), bytes_or_none(state_path)) == (fixlog_json_bytes, records_bytes),
             "fixlog.json or the records changed during processing; retry.")

    if args.command == "today":
        print(date_view(c, saved_snapshot(), when))
        return 0
    if args.command in ("add", "exclude"):
        with writer(root):
            state = saved_snapshot() if getattr(args, "test", None) else None
            updated = edit(c, args, state)
            need_unchanged_files()
            if updated != c:
                # A setting that only the workflow file holds stays out of fixlog.json.
                write(config_path, encode({name: value for name, value in updated.items()
                                           if name in ("version", "entries", "exclude") or name in (fixlog_json or {})}))
        print("Updated fixlog.json. Run 'fixlog sync' to refresh the journal." if updated != c
              else "No curation change.")
        return 0
    if args.command == "review":
        state = saved_snapshot()
        suggestions = review_suggestions(c, state)
        for entry in journal_entries(c, state):
            if "tests" in entry or "regression_tests" in entry:
                _, stale = checked_tests(entry, state)
                if stale:
                    print(f"Test links need review for {subject(entry)}: {', '.join(stale)}. "
                          "The credited change no longer matches. Check its source before attaching tests again.")
        if suggestions:
            print("Suggested public links (not confirmed, and a reference isn't counted). Fill in the empty title, "
                  "and use --full instead of --reference once you've checked the fix:")
            for row in suggestions:
                print(shlex.join(["fixlog", "add", row["issue"], "--title", "", "--reference", row["ref"]]))
        untitled = [subject(e) for e in journal_entries(c, state) if "issue" in e
                    and e["title"] == f"Public issue #{ref_parts(e['issue'])[2]}"]
        if untitled:
            print("Issues still using a placeholder title (fill in the empty title):")
            for issue in sorted(untitled):
                print(shlex.join(["fixlog", "add", issue, "--title", ""]))
        if args.all:
            excluded = set(c["exclude"])
            visible = list(journal_entries(c, state))
            linked = {subject(e) for e in visible}
            for e in visible:
                for i in e["implementations"]:
                    linked.add(i["ref"])
                    if "reverted_by" in i:
                        linked.add(i["reverted_by"])
            missing = sorted(set(state["candidates"]) - linked - excluded)
            if suggestions:
                print()
            print("\n".join(missing) if missing else "No uncurated discoveries.")
        elif not suggestions and not untitled:
            print("No suggested public links. Use 'fixlog review --all' to see uncurated IDs.")
        return 0
    if args.command == "check":
        state = saved_snapshot()
        need(readme.is_file() and readme.read_bytes() == render(c, state, fixlog_json is not None).encode(),
             "README differs from the current records; run fixlog build.")
        print("README and records agree. This was an offline check.")
        return 0
    with writer(root):
        need(not readme.exists() or readme.read_text(encoding="utf-8").startswith(MARK + "\n"),
             "Refusing to overwrite an existing, non-generated README.")
        if args.command == "sync":
            if records is not None:
                need(isinstance(records, dict) and isinstance(records.get("repos"), dict), "Unrecognized previous snapshot.")
                old_config = dict(c, repositories=list(records["repos"]), user=records.get("user"))
                validate_state(old_config, records, allow_unpinned=True)
                need(records["user"] == c["user"], "Profile user changed; initialize a separate history.")
            state = collect(api or GitHub(), c, records)
            state["counted"] = sorted(subject(e) for e in journal_entries(c, state)
                                      if next(qualifying_changes(e, state), None) is not None)
            state["checked"] = utc_today()
            if workflow_record:
                state["workflow"] = workflow_record
            validate_state(c, state)
            if (records is not None and records.get("checked", "")[:7] == state["checked"][:7]
                    and snapshot_facts_to_compare(records, not args.changes_only)
                    == snapshot_facts_to_compare(state, not args.changes_only)):
                state = records
        else:
            state = saved_snapshot()
        rendered = render(c, state, fixlog_json is not None).encode("utf-8")
        need_unchanged_files()
        if args.command == "sync" and state is not records:
            write(state_path, encode(state))
        write(readme, rendered)
    if args.command != "sync":
        print("Built README from saved observations.")
    elif state is records:
        if not args.changes_only:
            print("Checked GitHub; the saved observations did not change.")
    else:
        if not args.changes_only:
            print("Updated the public records and README.")
        if records is not None and "counted" not in records:
            print("Recorded the starting list of counted records; earlier membership was not saved.",
                  file=sys.stderr if args.changes_only else sys.stdout)
        else:
            former = set(records["counted"]) if records is not None else set()
            current = set(state["counted"])
            for verb, keys in (("Added", current - former), ("No longer counted", former - current)):
                for key in sorted(keys):
                    print(f"{verb}: {url(key)}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fixlog", description="An evidence-linked history of public GitHub fixes.")
    parser.add_argument("--root", type=Path, default=Path("."), help="directory holding fixlog.json (default: current)")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="create a new configuration in an empty directory")
    init.add_argument("--user", required=True)
    init.add_argument("--repo", action="append", default=[], help="public owner/name, or owner/* for all public ones; repeatable")
    init.add_argument("--since", help="inclusive UTC date for discovering candidates")
    add = commands.add_parser("add", help="curate a public issue or change without asserting GitHub facts")
    add.add_argument("target", help="owner/repo#issue, !PR, @full-sha, or a GitHub link")
    add.add_argument("--title", help="required for a new entry")
    add.add_argument("--description", help="editorial description, never replaced automatically")
    add.add_argument("--category", help="optional category")
    add.add_argument("--featured", action="store_true", default=None, help="mark the entry as featured")
    add.add_argument("--test", action="append", default=[], metavar="PATH[#LSTART-LEND]",
                     help="link a source at the saved fix revision; repeat for more paths")
    for rel in RELATIONS:
        add.add_argument("--" + rel, action="append", default=[], metavar="CHANGE",
                         help=f"add a {rel} relationship to a PR or commit, repeatable")
    exclude = commands.add_parser("exclude", help="hide a public record or review candidate while retaining its curation")
    exclude.add_argument("target", help="owner/repo#issue, !PR, @full-sha, or a GitHub link")
    exclude.add_argument("--undo", action="store_true", help="remove the explicit exclusion")
    today = commands.add_parser("today", help="show eligible changes recorded for a UTC date without syncing")
    today.add_argument("--date", metavar="YYYY-MM-DD", help="select a UTC date (default: today)")
    review = commands.add_parser("review", help="show suggested links awaiting curation")
    review.add_argument("--all", action="store_true", help="also list all uncurated public IDs")
    for cmd, desc in [("sync", "refresh GitHub facts and render the journal"), ("build", "rebuild Markdown offline"),
                      ("check", "validate records and generated README offline")]:
        command = commands.add_parser(cmd, help=desc)
        if cmd == "sync":
            command.add_argument("--changes-only", action="store_true", help="print only records added or removed")
    try:
        return run(parser.parse_args(argv))
    except Problem as exc:
        print(f"fixlog: {exc}", file=sys.stderr)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        # Never print raw response fields, credentials, filesystem paths or editor text.
        print("fixlog: missing, unreadable or malformed input; check the configuration and GitHub response.", file=sys.stderr)
    return 2
