import argparse
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile

from .curation import RELATIONS, edit
from .github import GitHub, collect
from .model import (Problem, checked_tests, configuration, day, journal_entries, need, qualifying_changes, ref_parts,
                    review_suggestions, subject, url, validate_state)
from .render import MARK, render


def encode(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def pairs(items):
    result = {}
    for k, v in items:
        need(k not in result, "Duplicate JSON key.")
        result[k] = v
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs)


def read_settings(path):
    """Return the file's exact bytes and the checked settings."""
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        raise Problem("There is no fixlog.json here. Create it with fixlog init, or by hand as GUIDE.md shows.") from None
    try:
        doc = json.loads(content, object_pairs_hook=pairs)
    except json.JSONDecodeError as exc:
        raise Problem(f"fixlog.json isn't valid JSON: line {exc.lineno}, column {exc.colno}: {exc.msg}.") from None
    return content, configuration(doc)


def read_saved_snapshot(path):
    try:
        return read(path)
    except FileNotFoundError:
        raise Problem("No records yet; run fixlog sync first.") from None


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


def without_github_address(text):
    """What follows github.com in a pasted link or clone address, in lowercase and without a closing slash."""
    return re.sub(r"^(?:(?:https?://)?(?:www\.)?github\.com/|git@github\.com:)", "", text.strip().lower()).rstrip("/")


def normalize_github_login(text):
    """The login in what people paste: a login, an @login or a profile link."""
    return without_github_address(text).removeprefix("@")


def normalize_repository_name(text):
    """The owner/name in what people paste: a name, a repository link or a clone address ending in .git."""
    return without_github_address(text).removesuffix(".git")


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
              'such as "owner/name", before fixlog sync.')
        return 0
    if args.command == "today":
        when = args.date if args.date is not None else utc_today()
        need(day(when), "Use YYYY-MM-DD for a valid UTC date.")
        _, c = read_settings(config_path)
        print(date_view(c, validate_state(c, read_saved_snapshot(state_path)), when))
        return 0
    initial, c = read_settings(config_path)
    if args.command in ("add", "exclude"):
        with writer(root):
            state = (validate_state(c, read_saved_snapshot(state_path)) if getattr(args, "test", None) else None)
            updated = edit(c, args, state)
            need(config_path.read_bytes() == initial, "Configuration changed during processing; retry.")
            if updated != c:
                write(config_path, encode(updated))
        print("Updated fixlog.json. Run 'fixlog sync' to refresh the journal." if updated != c
              else "No curation change.")
        return 0
    if args.command == "review":
        state = validate_state(c, read_saved_snapshot(state_path))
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
        state = validate_state(c, read_saved_snapshot(state_path))
        need(readme.is_file() and readme.read_bytes() == render(c, state).encode(),
             "README differs from the current records; run fixlog build.")
        print("README and records agree. This was an offline check.")
        return 0
    with writer(root):
        need(not readme.exists() or readme.read_text(encoding="utf-8").startswith(MARK + "\n"),
             "Refusing to overwrite an existing, non-generated README.")
        if args.command == "sync":
            old = read(state_path) if state_path.exists() else None
            if old is not None:
                need(isinstance(old, dict) and isinstance(old.get("repos"), dict), "Unrecognized previous snapshot.")
                old_config = dict(c, repositories=list(old["repos"]), user=old.get("user"))
                validate_state(old_config, old, allow_unpinned=True)
                need(old["user"] == c["user"], "Profile user changed; initialize a separate history.")
            state = collect(api or GitHub(), c, old)
            state["counted"] = sorted(subject(e) for e in journal_entries(c, state)
                                      if next(qualifying_changes(e, state), None) is not None)
            state["checked"] = utc_today()
            validate_state(c, state)
            if (old is not None and old.get("checked", "")[:7] == state["checked"][:7]
                    and snapshot_facts_to_compare(old, not args.changes_only)
                    == snapshot_facts_to_compare(state, not args.changes_only)):
                state = old
        else:
            state = validate_state(c, read_saved_snapshot(state_path))
        rendered = render(c, state).encode("utf-8")
        need(config_path.read_bytes() == initial, "Configuration changed during processing; retry.")
        if args.command == "sync" and state is not old:
            write(state_path, encode(state))
        write(readme, rendered)
    if args.command != "sync":
        print("Built README from saved observations.")
    elif state is old:
        if not args.changes_only:
            print("Checked GitHub; the saved observations did not change.")
    else:
        if not args.changes_only:
            print("Updated the public records and README.")
        if old is not None and "counted" not in old:
            print("Recorded the starting list of counted records; earlier membership was not saved.",
                  file=sys.stderr if args.changes_only else sys.stdout)
        else:
            former = set(old["counted"]) if old is not None else set()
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
    init.add_argument("--repo", action="append", default=[], help="public owner/name, repeatable")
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
