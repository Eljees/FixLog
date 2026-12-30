import argparse
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile

from .curation import RELATIONS, add_or_change_entry, change_exclusions
from .github import GitHub, collect
from .model import (Problem, checked_tests, configuration, day, entry_refs, journal_entries, need, need_snapshot_for,
                    normalize_github_login, normalize_repository_name, qualifying_changes, ref_parts, review_suggestions,
                    subject, url, validate_snapshot)
from .render import MARK, render
from .workflow_settings import settings_in_force

# The files of a log, inside its folder.
FIXLOG_JSON, RECORDS, README, LOCK = (
    Path("fixlog.json"), Path("data", "records.json"), Path("README.md"), Path(".fixlog.lock"))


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


def replace_file(path, content):
    """Put the whole content in place at once, so that an interrupted run leaves the old file."""
    if bytes_or_none(path) == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with open(descriptor, "wb") as temporary_file:
            temporary_file.write(content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        temporary_path.chmod(0o644)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


@contextlib.contextmanager
def writer(root):
    lock = root/LOCK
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


class Log:
    """A log's settings and records, as its files said when the command started."""

    def __init__(self, root):
        self.root = root
        self.bytes_at_start = self.current_bytes()
        fixlog_json_bytes, records_bytes = self.bytes_at_start
        self.fixlog_json = parse_fixlog_json(fixlog_json_bytes)
        self.records = None if records_bytes is None else json.loads(records_bytes, object_pairs_hook=pairs)
        self.config, self.workflow_record = settings_in_force(root, self.fixlog_json, self.records)

    def current_bytes(self):
        return bytes_or_none(self.root/FIXLOG_JSON), bytes_or_none(self.root/RECORDS)

    def need_unchanged_files(self):
        need(self.current_bytes() == self.bytes_at_start, "fixlog.json or the records changed during processing; retry.")

    def saved_snapshot(self):
        """The records, once they are known to be valid and to belong to the settings."""
        need(self.records is not None, "No records yet; run fixlog sync first.")
        need_snapshot_for(self.config, self.records)
        return self.records

    def readme_of(self, snapshot):
        return render(self.config, snapshot, self.fixlog_json is not None).encode("utf-8")

    def need_generated_readme(self):
        readme = self.root/README
        need(not readme.exists() or readme.read_text(encoding="utf-8").startswith(MARK + "\n"),
             "Refusing to overwrite an existing, non-generated README.")

    def save(self, snapshot):
        """Write the README of a snapshot, and the snapshot itself if it isn't the saved one."""
        readme = self.readme_of(snapshot)
        self.need_unchanged_files()
        if snapshot is not self.records:
            replace_file(self.root/RECORDS, encode(snapshot))
        replace_file(self.root/README, readme)


def init(root, args):
    root.mkdir(parents=True, exist_ok=True)
    with writer(root):
        need(not any((root/path).exists() for path in (FIXLOG_JSON, RECORDS, README)),
             "Initialize in an empty directory without an existing configuration, records or README.")
        config = {"version": 1, "user": normalize_github_login(args.user),
                  "repositories": [normalize_repository_name(name) for name in args.repo], "entries": [], "exclude": []}
        if args.since:
            config["since"] = args.since
        replace_file(root/FIXLOG_JSON, encode(configuration(config)))
    print("Created fixlog.json. Next: fixlog sync, then fixlog review." if config["repositories"] else
          'Created fixlog.json. No repository is tracked yet: list each one in "repositories", '
          'such as "owner/name", or "owner/*" for all public ones, before fixlog sync.')


def today(log, args):
    print(date_view(log.config, log.saved_snapshot(), args.date or utc_today()))


def add(log, args):
    with writer(log.root):
        snapshot = log.saved_snapshot() if args.test else None
        save_curation(log, add_or_change_entry(log.config, args, snapshot))


def exclude(log, args):
    with writer(log.root):
        save_curation(log, change_exclusions(log.config, args))


def save_curation(log, config):
    log.need_unchanged_files()
    if config == log.config:
        print("No curation change.")
        return
    # A setting that only the workflow file holds stays out of fixlog.json.
    names_in_file = {"version", "entries", "exclude", *(log.fixlog_json or {})}
    replace_file(log.root/FIXLOG_JSON, encode({name: value for name, value in config.items() if name in names_in_file}))
    print("Updated fixlog.json. Run 'fixlog sync' to refresh the journal.")


def review(log, args):
    snapshot = log.saved_snapshot()
    entries = list(journal_entries(log.config, snapshot))
    suggestions = review_suggestions(log.config, snapshot)
    for entry in entries:
        _, stale_paths = checked_tests(entry, snapshot)
        if stale_paths:
            print(f"Test links need review for {subject(entry)}: {', '.join(stale_paths)}. "
                  "The credited change no longer matches. Check its source before attaching tests again.")
    if suggestions:
        print("Suggested public links (not confirmed, and a reference isn't counted). Fill in the empty title, "
              "and use --full instead of --reference once you've checked the fix:")
        for suggestion in suggestions:
            print(shlex.join(["fixlog", "add", suggestion["issue"], "--title", "", "--reference", suggestion["ref"]]))
    issues_without_title = sorted(entry["issue"] for entry in entries if "issue" in entry
                                  and entry["title"] == f"Public issue #{ref_parts(entry['issue'])[2]}")
    if issues_without_title:
        print("Issues still using a placeholder title (fill in the empty title):")
        for issue in issues_without_title:
            print(shlex.join(["fixlog", "add", issue, "--title", ""]))
    if args.all:
        refs_in_entries = set().union(*map(entry_refs, entries))
        uncurated = sorted(set(snapshot["candidates"]) - refs_in_entries - set(log.config["exclude"]))
        if suggestions:
            print()
        print("\n".join(uncurated) if uncurated else "No uncurated discoveries.")
    elif not suggestions and not issues_without_title:
        print("No suggested public links. Use 'fixlog review --all' to see uncurated IDs.")


def check(log, args):
    readme = log.readme_of(log.saved_snapshot())
    need(bytes_or_none(log.root/README) == readme, "README differs from the current records; run fixlog build.")
    print("README and records agree. This was an offline check.")


def build(log, args):
    with writer(log.root):
        log.need_generated_readme()
        log.save(log.saved_snapshot())
    print("Built README from saved observations.")


def sync(log, args):
    with writer(log.root):
        log.need_generated_readme()
        snapshot = refreshed_snapshot(log, args.changes_only)
        log.save(snapshot)
    if snapshot is not log.records:
        print_changes(log.records, snapshot, args.changes_only)
    elif not args.changes_only:
        print("Checked GitHub; the saved observations did not change.")


def refreshed_snapshot(log, changes_only):
    """What GitHub says now, or the saved records themselves if nothing in them has to change this month."""
    if log.records is not None:
        validate_snapshot(log.records)
        need(log.records["user"] == log.config["user"], "Profile user changed; initialize a separate history.")
    snapshot = collect(GitHub(), log.config, log.records)
    snapshot["counted"] = sorted(subject(entry) for entry in journal_entries(log.config, snapshot)
                                 if any(True for _ in qualifying_changes(entry, snapshot)))
    snapshot["checked"] = utc_today()
    if log.workflow_record:
        snapshot["workflow"] = log.workflow_record
    validate_snapshot(snapshot)
    if (log.records is not None and log.records.get("checked", "")[:7] == snapshot["checked"][:7]
            and snapshot_facts_to_compare(log.records, not changes_only)
            == snapshot_facts_to_compare(snapshot, not changes_only)):
        return log.records
    return snapshot


def print_changes(records, snapshot, changes_only):
    """Tell which entries are counted since the last sync, and which no longer are."""
    if not changes_only:
        print("Updated the public records and README.")
    if records is not None and "counted" not in records:
        print("Recorded the starting list of counted records; earlier membership was not saved.",
              file=sys.stderr if changes_only else sys.stdout)
        return
    counted_before = set(records["counted"]) if records is not None else set()
    counted_now = set(snapshot["counted"])
    for issue_or_change in sorted(counted_now - counted_before):
        print(f"Added: {url(issue_or_change)}")
    for issue_or_change in sorted(counted_before - counted_now):
        print(f"No longer counted: {url(issue_or_change)}")


COMMANDS = {"add": add, "exclude": exclude, "today": today, "review": review, "check": check, "build": build, "sync": sync}


def run(args):
    need(not any((args.root/path).is_symlink() for path in (FIXLOG_JSON, RECORDS.parent, RECORDS, README, LOCK)),
         "Journal configuration, data and README must not be symbolic links.")
    if args.command == "init":
        init(args.root, args)
        return
    if args.command == "today":
        need(args.date is None or day(args.date), "Use YYYY-MM-DD for a valid UTC date.")
    COMMANDS[args.command](Log(args.root), args)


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
        run(parser.parse_args(argv))
        return 0
    except Problem as exc:
        print(f"fixlog: {exc}", file=sys.stderr)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        # Never print raw response fields, credentials, filesystem paths or editor text.
        print("fixlog: missing, unreadable or malformed input; check the configuration and GitHub response.", file=sys.stderr)
    return 2
