"""Explicit editorial changes to a journal's configuration, without API calls."""

from copy import deepcopy
import re

from .model import configuration, journal_entries, need, qualifying_changes, ref_parts, scoped, subject, test_path, test_sources

PUBLIC_LINK = re.compile(r"https://github\.com/([^/]+/[^/]+)/(issues|pull|commit)/([^/]+)(?:/)?\Z")
KINDS = {"issues": "#", "pull": "!", "commit": "@"}
DETAILS = ("title", "description", "category", "featured")
RELATIONS = ("full", "partial", "reference")


def target(value, repositories, kinds="#!@"):
    value = value.lower()
    match = PUBLIC_LINK.fullmatch(value)
    if match:
        value = match[1] + KINDS[match[2]] + match[3]
    return scoped(value, repositories, kinds)


def edit(original, args, state=None):
    """Return a validated configuration with only explicitly requested edits."""
    result = deepcopy(original)
    repos = result["repositories"]
    key = target(args.target, repos)
    excluded = result["exclude"]
    if args.command == "exclude":
        if args.undo and key in excluded:
            excluded.remove(key)
        elif not args.undo and key not in excluded:
            excluded.append(key)
            excluded.sort()
        return configuration(result)

    need(key not in excluded, "Restore the excluded subject with 'fixlog exclude TARGET --undo' before editing it.")
    field = "issue" if ref_parts(key)[1] == "#" else "change"
    entry = next((e for e in result["entries"] if e.get(field) == key), None)
    if entry is None:
        observed = next((e for e in journal_entries(result, state) if subject(e) == key), None) if state else None
        need(args.title is not None or observed is not None, "A new entry needs an explicit --title.")
        entry = {field: key, "title": args.title if args.title is not None else observed["title"], "implementations": []}
        result["entries"].append(entry)
    for pref in DETAILS:
        value = getattr(args, pref)
        if value is not None:
            entry[pref] = value
    requested_relations = {}
    for relation in RELATIONS:
        for value in getattr(args, relation):
            change = target(value, repos, "!@")
            need(change not in requested_relations or requested_relations[change] == relation,
                 "Conflicting implementation relationships in one command.")
            requested_relations[change] = relation
    existing_links = {row["ref"]: row for row in entry["implementations"]}
    new_links = []
    for change, relation in requested_relations.items():
        if change in existing_links:
            existing_links[change]["relation"] = relation
        else:
            new_links.append({"ref": change, "relation": relation})
    if new_links:
        entry["implementations"] = sorted(entry["implementations"] + new_links, key=lambda row: row["ref"])
    if args.test:
        test_paths = {test_path(value) for value in args.test}
        journal_entry = next(e for e in journal_entries(result, state) if subject(e) == key)
        revision_by_credited_change = {ref: row["sha"] for ref, row in qualifying_changes(journal_entry, state)}
        eligible_changes = [ref for ref in revision_by_credited_change
                            if len(revision_by_credited_change) == 1 or ref in requested_relations]
        need(len(eligible_changes) == 1,
             "Name the one credited change this test belongs to in the same command, "
             "such as --full owner/repo!7 --test PATH. If none is credited yet, sync first.")
        tested_change = eligible_changes[0]
        test_source = {"change": tested_change, "revision": revision_by_credited_change[tested_change]}
        existing_test_source = entry.get("test_source", test_source)
        need(existing_test_source == test_source
             or revision_by_credited_change.get(existing_test_source["change"]) != existing_test_source["revision"],
             f"This record already links tests for {existing_test_source['change']}; it can hold tests for one change.")
        if "regression_tests" in entry:
            legacy_sources = list(test_sources({"implementations": entry["implementations"],
                                                "regression_tests": entry["regression_tests"]}))
            other_legacy_tests = [
                legacy_test for legacy_test, (ref, sha, path) in zip(entry["regression_tests"], legacy_sources)
                if (ref, sha) != (tested_change, revision_by_credited_change[tested_change]) and path not in test_paths]
            test_paths.update(path for ref, sha, path in legacy_sources
                              if (ref, sha) == (tested_change, revision_by_credited_change[tested_change]))
            del entry["regression_tests"]
            if other_legacy_tests:
                entry["regression_tests"] = other_legacy_tests
        if entry.get("test_source") == test_source:
            test_paths.update(entry["tests"])
        entry["tests"] = sorted(test_paths)
        entry["test_source"] = test_source
    return configuration(result)
