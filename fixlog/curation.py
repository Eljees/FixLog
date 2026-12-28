"""Explicit editorial changes to a journal's configuration, without API calls."""

from copy import deepcopy
import re

from .model import configuration, need, ref_parts, scoped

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


def edit(original, args):
    """Return a validated configuration. Existing text and relationship meanings are not replaced."""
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
        need(args.title is not None, "A new entry needs an explicit --title.")
        entry = {field: key, "implementations": []}
        result["entries"].append(entry)
    for pref in DETAILS:
        value = getattr(args, pref)
        if value is not None:
            need(pref not in entry or entry[pref] == value,
                 f"Existing {pref} would change; edit fixlog.json directly to replace it.")
            entry[pref] = value
    links = {row["ref"]: row["relation"] for row in entry["implementations"]}
    new_links = []
    for relation in RELATIONS:
        for value in getattr(args, relation):
            change = target(value, repos, "!@")
            need(change not in links or links[change] == relation,
                 "Conflicting implementation relationship; edit fixlog.json directly to replace it.")
            if change not in links:
                links[change] = relation
                new_links.append({"ref": change, "relation": relation})
    if new_links:
        entry["implementations"] = sorted(entry["implementations"] + new_links, key=lambda row: row["ref"])
    return configuration(result)
