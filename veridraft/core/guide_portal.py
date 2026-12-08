"""Validate the optional documentation portal in a guide build."""

import json
from urllib.parse import urlsplit

from .guide_media import check_text
from .guide_site import decoded
from .prepared import safe_file


FLAGS = {"require_sidebar_nav", "require_toc_nav", "require_prev_next_chain", "require_lang_switch_mirror"}


def portal_file(site, name):
    if not isinstance(name, str) or not name.strip() or "\\" in name or urlsplit(name).scheme:
        raise ValueError("expected relative portal path")
    return safe_file(site.root, name)


def edition_pages(site, spec, config):
    minimum = config.get("min_doc_pages_per_edition", 1)
    if type(minimum) is not int or minimum < 1:
        raise ValueError("invalid portal page minimum")
    exclusions = config.get("exclude_from_portal_chrome", [])
    if not isinstance(exclusions, list):
        raise ValueError("expected portal exclude array")
    excluded = {portal_file(site, name) for name in exclusions}
    registered = set()
    groups = {}
    slugs = None
    levels = set(spec.get("required_zoom_levels", ["Z0", "Z1", "Z2", "Z3"]))
    for edition in spec["editions"]:
        entry = portal_file(site, edition["entry"])
        pages = [entry, *(portal_file(site, name) for name in edition.get("pages", []))]
        if registered.intersection(pages) or len(pages) != len(set(pages)):
            raise ValueError("duplicate portal page")
        registered.update(pages)
        if entry in excluded:
            raise ValueError("cannot exclude portal entry")
        pages = [p for p in pages if p not in excluded]
        if len(pages) < minimum:
            raise ValueError("portal page count below minimum")
        if not all(p.is_relative_to(entry.parent) for p in pages):
            raise ValueError("page outside edition prefix")
        sequence = [p.relative_to(entry.parent) for p in pages]
        if slugs is not None and slugs != sequence:
            raise ValueError("edition slug order differs")
        slugs = sequence
        if not levels <= set().union(*(site.document(p).zooms for p in pages)):
            raise ValueError("missing portal zoom levels")
        groups[edition["id"]] = pages
    if excluded - registered:
        raise ValueError("unregistered portal exclude path")
    return groups


def check_navigation(site, config, groups):
    for edition, pages in groups.items():
        for i, path in enumerate(pages):
            doc = site.document(path)
            nav = doc.navigation

            def targets(key):
                if any(not href.strip() for href in nav[key]):
                    raise ValueError(f"missing {key} href in {path.name}")
                return [site.target(path, href, navigation=True)[0] for href in nav[key]]

            if not doc.search:
                raise ValueError(f"missing search control in {path.name}")
            if config.get("require_sidebar_nav", True):
                if "sidebar" not in doc.containers or not set(pages) <= set(targets("sidebar")):
                    raise ValueError(f"incomplete sidebar in {path.name}")
            if config.get("require_toc_nav", True):
                anchors = {decoded(href) for href in nav["toc"]}
                headings = {"#" + key for _, key, _ in doc.headings if key}
                h2 = ["#" + (key or "") for tag, key, _ in doc.headings if tag == "h2"]
                if ("toc" not in doc.containers or anchors - headings
                        or len(h2) >= 2 and set(h2) - anchors):
                    raise ValueError(f"invalid toc in {path.name}")
            if config.get("require_prev_next_chain", True):
                if targets("prev") != pages[max(0, i-1):i] or targets("next") != pages[i+1:i+2]:
                    raise ValueError(f"incorrect prev/next chain in {path.name}")
            if config.get("require_lang_switch_mirror", True) and len(groups) > 1:
                mirrors = [other[i] for key, other in groups.items() if key != edition]
                if set(targets("lang-switch")) != set(mirrors):
                    raise ValueError(f"incorrect language mirror in {path.name}")


def check_search(site, groups, index, patterns):
    raw = index.read_text(encoding="utf-8-sig")
    check_text(patterns, index.name, raw)
    data = json.loads(raw)
    check_text(patterns, index.name, json.dumps(data, ensure_ascii=False))
    if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("entries"), list)):
        raise ValueError("invalid portal search index")
    pages = {}
    required = set()
    for edition, paths in groups.items():
        for path in paths:
            doc = site.document(path)
            key = edition, path.relative_to(site.root).as_posix()
            ids = {anchor for _, anchor, _ in doc.headings if anchor}
            pages[key] = ids, " ".join("".join(doc.body).split())
            required.add((*key, ""))
            for tag, anchor, _ in doc.headings:
                if tag == "h2":
                    if not anchor:
                        raise ValueError(f"missing search anchor for h2 in {path.name}")
                    required.add((*key, anchor))
    seen = set()
    for row in data["entries"]:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str)
                                                for k in ("edition", "path", "anchor", "title", "text")):
            raise ValueError("invalid portal search entry")
        key = row["edition"], row["path"]
        anchor = row["anchor"]
        if key not in pages:
            raise ValueError("unknown portal search page")
        ids, body = pages[key]
        if anchor and anchor not in ids:
            raise ValueError("unknown portal search anchor")
        identity = (*key, anchor)
        if identity in seen:
            raise ValueError("duplicate portal search entry")
        seen.add(identity)
        for field in ("title", "text"):
            value = " ".join(row[field].split())
            if not value or value not in body:
                raise ValueError(f"search {field} absent from {key[1]}")
    if required - seen:
        raise ValueError("incomplete portal search coverage")
    return len(seen)


def check_portal(site, spec, patterns):
    config = spec["docs_portal"]
    keys = FLAGS | {"min_doc_pages_per_edition", "exclude_from_portal_chrome", "search_index"}
    if not isinstance(config, dict) or config.keys() - keys:
        raise ValueError("invalid docs_portal options")
    if any(type(config.get(key, True)) is not bool for key in FLAGS):
        raise ValueError("expected boolean portal option")
    index = portal_file(site, config.get("search_index"))
    groups = edition_pages(site, spec, config)
    check_navigation(site, config, groups)
    count = check_search(site, groups, index, patterns)
    return dict(pages_per_edition={key: len(paths) for key, paths in groups.items()},
                search_index=index.relative_to(site.root).as_posix(), search_entries=count)
