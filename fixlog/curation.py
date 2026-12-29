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
    requested = {}
    for relation in RELATIONS:
        for value in getattr(args, relation):
            change = target(value, repos, "!@")
            need(change not in requested or requested[change] == relation,
                 "Conflicting implementation relationships in one command.")
            requested[change] = relation
    links = {row["ref"]: row for row in entry["implementations"]}
    new_links = []
    for change, relation in requested.items():
        if change in links:
            links[change]["relation"] = relation
        else:
            new_links.append({"ref": change, "relation": relation})
    if new_links:
        entry["implementations"] = sorted(entry["implementations"] + new_links, key=lambda row: row["ref"])
    if args.test:
        paths = {test_path(value) for value in args.test}
        visible = next(e for e in journal_entries(result, state) if subject(e) == key)
        credited = {ref: row["sha"] for ref, row in qualifying_changes(visible, state)}
        named = [ref for ref in credited if len(credited) == 1 or ref in requested]
        need(len(named) == 1, "Name the one credited change this test belongs to in the same command, "
                              "such as --full owner/repo!7 --test PATH. If none is credited yet, sync first.")
        change = named[0]
        binding = {"change": change, "revision": credited[change]}
        saved = entry.get("test_source", binding)
        need(saved == binding or credited.get(saved["change"]) != saved["revision"],
             f"This record already links tests for {saved['change']}; it can hold tests for one change.")
        if "regression_tests" in entry:
            legacy = list(test_sources({"implementations": entry["implementations"],
                                        "regression_tests": entry["regression_tests"]}))
            keep = [old for old, (ref, sha, path) in zip(entry["regression_tests"], legacy)
                    if (ref, sha) != (change, credited[change]) and path not in paths]
            paths.update(path for ref, sha, path in legacy if (ref, sha) == (change, credited[change]))
            del entry["regression_tests"]
            if keep:
                entry["regression_tests"] = keep
        if entry.get("test_source") == binding:
            paths.update(entry["tests"])
        entry["tests"] = sorted(paths)
        entry["test_source"] = binding
    return configuration(result)
