"""Explicit editorial changes to a journal's configuration, without API calls."""

from copy import deepcopy
import re

from .model import configuration, journal_entries, need, qualifying_changes, ref_parts, scoped, subject, test_path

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


def change_exclusions(config, args):
    """The settings with the named issue or change excluded, or with its exclusion undone."""
    config = deepcopy(config)
    ref, excluded_refs = target(args.target, config["repositories"]), config["exclude"]
    if args.undo and ref in excluded_refs:
        excluded_refs.remove(ref)
    elif not args.undo and ref not in excluded_refs:
        excluded_refs.append(ref)
        excluded_refs.sort()
    return configuration(config)


def add_or_change_entry(config, args, snapshot):
    """The settings with what the command says about one issue or change. Only --test needs a snapshot."""
    config = deepcopy(config)
    key = target(args.target, config["repositories"])
    need(key not in config["exclude"],
         "Restore the excluded subject with 'fixlog exclude TARGET --undo' before editing it.")
    entry = next((entry for entry in config["entries"] if subject(entry) == key), None)
    if entry is None:
        shown_entries = journal_entries(config, snapshot) if snapshot else ()
        shown_title = next((shown["title"] for shown in shown_entries if subject(shown) == key), None)
        title = args.title if args.title is not None else shown_title
        need(title is not None, "A new entry needs an explicit --title.")
        entry = {"issue" if ref_parts(key)[1] == "#" else "change": key, "title": title, "implementations": []}
        config["entries"].append(entry)
    for name in DETAILS:
        if getattr(args, name) is not None:
            entry[name] = getattr(args, name)
    requested_relations = {}
    for relation in RELATIONS:
        for value in getattr(args, relation):
            change = target(value, config["repositories"], "!@")
            need(requested_relations.setdefault(change, relation) == relation,
                 "Conflicting implementation relationships in one command.")
    links = {link["ref"]: link for link in entry["implementations"]}
    for change, relation in requested_relations.items():
        links.setdefault(change, {"ref": change})["relation"] = relation
    if len(links) > len(entry["implementations"]):
        entry["implementations"] = [links[change] for change in sorted(links)]
    if args.test:
        shown_entry = next(shown for shown in journal_entries(config, snapshot) if subject(shown) == key)
        link_tests(entry, {test_path(value) for value in args.test}, requested_relations,
                   dict(qualifying_changes(shown_entry, snapshot)))
    return configuration(config)


def link_tests(entry, test_paths, requested_changes, credited_changes):
    """Add test paths to an entry, at the revision of the one credited change that they belong to."""
    eligible_changes = [change for change in credited_changes
                        if len(credited_changes) == 1 or change in requested_changes]
    need(len(eligible_changes) == 1,
         "Name the one credited change this test belongs to in the same command, "
         "such as --full owner/repo!7 --test PATH. If none is credited yet, sync first.")
    change, = eligible_changes
    test_source = {"change": change, "revision": credited_changes[change]["sha"]}
    existing_test_source = entry.get("test_source", test_source)
    change_already_tested = existing_test_source["change"]
    need(existing_test_source == test_source or change_already_tested not in credited_changes
         or credited_changes[change_already_tested]["sha"] != existing_test_source["revision"],
         f"This record already links tests for {change_already_tested}; it can hold tests for one change.")
    if entry.get("test_source") == test_source:
        test_paths = test_paths.union(entry["tests"])
    entry["tests"], entry["test_source"] = sorted(test_paths), test_source
