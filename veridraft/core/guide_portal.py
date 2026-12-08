"""Validate the optional documentation portal in a guide build."""

import json
from urllib.parse import urlsplit

from .guide_media import check_text
from .guide_site import decoded
from .prepared import safe_file


FLAGS = {"require_sidebar_nav", "require_toc_nav", "require_prev_next_chain", "require_lang_switch_mirror"}


VOLUME_OPTIONS = {"min_body_chars_per_edition", "min_non_exempt_body_chars_per_edition",
                  "min_doc_body_chars", "min_doc_words"}
RATIO_OPTIONS = {"max_repeated_block_ratio", "max_repeated_ngram_ratio"}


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


def depth_exemptions(site, groups, names):
    if not isinstance(names, list):
        raise ValueError("expected depth_exempt_pages array")
    exempt = {portal_file(site, name) for name in names}
    if len(exempt) != len(names) or exempt - set().union(*groups.values()):
        raise ValueError("duplicate, excluded or unregistered depth exemption")
    slugs = [{p.relative_to(paths[0].parent) for p in paths if p in exempt} for paths in groups.values()]
    if any(group != slugs[0] for group in slugs):
        raise ValueError("asymmetric depth exemptions")
    return exempt


def repeated_ratio(items):
    seen = set()
    total = 0
    for total, item in enumerate(items, 1):
        seen.add(item)
    return (total - len(seen)) / total if total else 0.0


def block_ngrams(blocks, size):
    for block in blocks:
        tokens = block.casefold().split()
        for i in range(len(tokens) - size + 1):
            yield tuple(tokens[i:i + size])


def check_depth(site, config, groups):
    for key in VOLUME_OPTIONS & config.keys():
        limits = config[key]
        if (not isinstance(limits, dict) or limits.keys() - groups.keys()
                or any(type(v) is not int or v < 1 for v in limits.values())):
            raise ValueError(f"invalid {key}")
    for key in RATIO_OPTIONS & config.keys():
        value = config[key]
        if type(value) not in (float, int) or not 0 <= value < 1:
            raise ValueError(f"invalid {key}")
    size = config.get("ngram_size", 8)
    if type(size) is not int or size < 2:
        raise ValueError("invalid ngram_size")
    min_h3 = config.get("min_h3_per_doc", 0)
    toc = config.get("require_h3_toc", False)
    if type(min_h3) is not int or min_h3 < 0 or type(toc) is not bool:
        raise ValueError("invalid h3 options")
    exempt = depth_exemptions(site, groups, config.get("depth_exempt_pages", []))
    report = {}
    for edition, paths in groups.items():
        eligible = [p for p in paths if p not in exempt]
        docs = [site.document(p) for p in eligible]
        lengths = [len(doc.article_text) for doc in docs]
        all_text = [site.document(p).article_text for p in paths]
        blocks = [block for doc in docs for block in doc.prose_blocks]
        block_ratio = repeated_ratio(b for b in blocks if len(b) >= 80)
        gram_ratio = repeated_ratio(block_ngrams(blocks, size))
        total_chars = sum(map(len, all_text))
        eligible_chars = sum(lengths)
        minimum = min(lengths, default=None)
        for key, actual in (("min_body_chars_per_edition", total_chars),
                            ("min_non_exempt_body_chars_per_edition", eligible_chars),
                            ("min_doc_body_chars", minimum),
                            ("min_doc_words", min((len(d.article_text.split()) for d in docs), default=None))):
            limit = config.get(key, {}).get(edition)
            if limit is not None and (actual is None or actual < limit):
                raise ValueError(f"{edition}: {key} below minimum")
        if "min_h3_per_doc" in config or toc:
            for path, doc in zip(eligible, docs):
                ids = [key for tag, key, _ in doc.article_headings if tag == "h3"]
                if len(ids) < min_h3 or any(not key or not key.strip() for key in ids):
                    raise ValueError(f"insufficient or unanchored h3 in {path.name}")
                if toc and {"#" + key for key in ids} - {decoded(url) for url in doc.navigation["toc"]}:
                    raise ValueError(f"incomplete h3 toc in {path.name}")
        for key, actual in (("max_repeated_block_ratio", block_ratio), ("max_repeated_ngram_ratio", gram_ratio)):
            if key in config and actual > config[key]:
                raise ValueError(f"{edition}: {key} exceeded")
        for key, value in (("body_chars_per_edition", total_chars),
                           ("non_exempt_body_chars_per_edition", eligible_chars),
                           ("body_words_per_edition", sum(len(t.split()) for t in all_text)),
                           ("min_page_body_chars_per_edition", minimum),
                           ("repeated_block_ratio_per_edition", round(block_ratio, 6)),
                           ("repeated_ngram_ratio_per_edition", round(gram_ratio, 6))):
            report.setdefault(key, {})[edition] = value
    return report


def check_portal(site, spec, patterns):
    config = spec["docs_portal"]
    keys = FLAGS | {"min_doc_pages_per_edition", "exclude_from_portal_chrome", "search_index"}
    keys |= VOLUME_OPTIONS | RATIO_OPTIONS | {"ngram_size", "min_h3_per_doc", "depth_exempt_pages", "require_h3_toc"}
    if not isinstance(config, dict) or config.keys() - keys:
        raise ValueError("invalid docs_portal options")
    if any(type(config.get(key, True)) is not bool for key in FLAGS):
        raise ValueError("expected boolean portal option")
    index = portal_file(site, config.get("search_index"))
    groups = edition_pages(site, spec, config)
    check_navigation(site, config, groups)
    count = check_search(site, groups, index, patterns)
    return dict(pages_per_edition={key: len(paths) for key, paths in groups.items()},
                search_index=index.relative_to(site.root).as_posix(), search_entries=count,
                **check_depth(site, config, groups))
