"""Compile a progressive guide against its declared Git evidence."""

import ast
from hashlib import sha1
from html import escape
import json
from pathlib import Path
import re
import subprocess
import tempfile

from .compile_paper import sync_files
from .guide_media import check_text, inspect_site
from .guide_portal import check_portal
from .guide_site import Document, GuideSite, PortalDocument
from .paper_qa import derived_display, derived_number
from .prepared import digest, numeric, pointer, safe_file


def array(obj, key, item_type=dict, required=False):
    value = obj[key] if required else obj.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, item_type) for item in value):
        raise ValueError(f"expected {key} array of {item_type.__name__} values")
    return value


def check_ids(items):
    ids = set()
    for item in items:
        key = item["id"]
        if not isinstance(key, str) or not key or "/" in key or "\\" in key or key in ids:
            raise ValueError("invalid or duplicate id")
        ids.add(key)


def read_source(source, parent, worktree, heads):
    repo = (parent / source["repo"]).resolve()
    name, commit = source["path"], source["commit"]
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.as_posix() != name:
        raise ValueError("expected a relative Git file path")
    git = ["git", "-C", repo, "--no-optional-locks"]
    head = commit == "HEAD"
    if head:
        if repo not in heads:
            heads[repo] = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        commit = heads[repo]
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        raise ValueError("expected HEAD or a full commit SHA")
    if not head and subprocess.check_output([*git, "rev-parse", "--verify", f"{commit}^{{commit}}"],
                                            text=True).strip() != commit.lower():
        raise ValueError("expected an exact commit SHA")
    if head and worktree:
        blob = safe_file(repo, name).read_bytes()
    else:
        blob = subprocess.check_output([*git, "show", f"{commit}:{name}"])
        oid = subprocess.check_output([*git, "rev-parse", "--verify", f"{commit}:{name}"], text=True).strip()
        header = f"blob {len(blob)}\0".encode()
        if sha1(header + blob).hexdigest() != oid:
            raise ValueError(f"expected Git blob: {name}")
        if head and safe_file(repo, name).read_bytes() != blob:
            raise ValueError(f"working tree differs from HEAD: {name}")
    return blob, dict(id=source["id"], repo=repo.name, path=name, commit=commit, sha256=digest(blob))


def check_symbols(source, blob):
    requested = source["symbols"]
    if not isinstance(requested, list) or not requested or not all(isinstance(s, str) and s for s in requested):
        raise ValueError("expected a nonempty list of symbols")
    if Path(source["path"]).suffix == ".py":
        names = set()

        def collect(node, prefix=""):
            def add(name):
                names.update((name, prefix + name))

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(node.name)
                return
            if isinstance(node, ast.ClassDef):
                add(node.name)
                prefix += node.name + "."
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for part in ast.walk(target):
                        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                            add(part.id)
            for child in ast.iter_child_nodes(node):
                collect(child, prefix)

        collect(ast.parse(blob))
        missing = set(requested) - names
    else:
        text = blob.decode("utf-8")
        missing = [s for s in requested if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(s)
                                                         + r"(?![A-Za-z0-9_])", text)]
    if missing:
        raise ValueError(f"missing code symbol: {', '.join(sorted(missing))}")


def metric_rows(spec, blobs):
    rows, raw = {}, {}
    for derived, bindings in ((False, array(spec, "metrics", required=True)), (True, array(spec, "derived_metrics"))):
        for binding in bindings:
            macro = binding["macro"]
            if not re.fullmatch(r"VD[A-Za-z]+", macro) or macro in rows:
                raise ValueError("invalid/duplicate metric macro")
            if derived:
                value = derived_number(binding, raw)
            else:
                number = numeric(pointer(json.loads(blobs[binding["artifact"]]), binding["pointer"]))
                raw[macro] = number
                value = numeric(number * numeric(binding.get("scale", 1)))
            digits = binding.get("digits", 2 if derived else 3)
            formatted = derived_display({"digits": digits}, value)
            unit = binding.get("unit", "")
            if not isinstance(unit, str):
                raise ValueError("expected a metric unit string")
            rows[macro] = dict(value=value, formatted=formatted, unit=unit)
    return rows


def guide_gallery(report):
    sections = ["<!doctype html><html lang=en><meta charset=utf-8><title>Guide review</title>",
                "<h1>Guide review</h1>", "<p>Sealed inputs</p>" if report["sealed"] else "<p>Worktree inputs</p>",
                "<h2>Editions</h2><ul>"]
    for edition in report["editions"]:
        sections.append(f"<li>{escape(edition['id'])} · {escape(edition['entry'])} · "
                        f"{len(edition['metrics'])} metrics · {len(edition['code_refs'])} code references</li>")
    if "docs_portal" in report:
        portal = report["docs_portal"]
        sections.append("</ul><h2>Documentation portal</h2><ul>")
        for key, count in portal["pages_per_edition"].items():
            sections.append(f"<li>{escape(key)} · {count} documents<ul>")
            for metric, label in (("body_chars_per_edition", "body characters"),
                                  ("non_exempt_body_chars_per_edition", "non-exempt characters"),
                                  ("body_words_per_edition", "body words"),
                                  ("min_page_body_chars_per_edition", "minimum page characters"),
                                  ("repeated_block_ratio_per_edition", "repeated block ratio"),
                                  ("repeated_ngram_ratio_per_edition", "repeated n-gram ratio")):
                value = portal[metric][key]
                sections.append(f"<li>{label}: {value if value is not None else 'n/a'}</li>")
            sections.append("</ul></li>")
        sections.append(f"<li>{portal['search_entries']} search entries</li>")
    sections.append("</ul><h2>Deliverables</h2><ul>")
    for item in report["deliverables"]:
        key = "pages" if item["kind"] == "pdf" else "slides"
        sections.append(f"<li>{escape(item['path'])} · {item[key]} {key}</li>")
    return "\n".join(sections + ["</ul></html>"])


def compile_guide(path, data_dir, worktree=False, emit_metrics_only=False, sync_out=None):
    path = Path(path).resolve()
    spec = json.loads(path.read_bytes())
    if spec["schema"] != "guide-spec@1":
        raise ValueError("expected guide-spec@1")
    patterns = [re.compile(pattern) for pattern in array(spec, "forbid_patterns", str)]
    heads, blobs, artifacts = {}, {}, []
    sources = array(spec, "artifacts", required=True)
    check_ids(sources)
    for source in sources:
        key = source["id"]
        blob, record = read_source(source, path.parent, worktree, heads)
        blobs[key] = blob
        artifacts.append(record)
    metrics = metric_rows(spec, blobs)
    outputs = {"metrics.json": json.dumps(metrics, ensure_ascii=False, indent=2)}
    if "metrics_tex" in spec:
        name = spec["metrics_tex"]
        tex = Path(name)
        if tex.is_absolute() or ".." in tex.parts or tex.suffix != ".tex" or name != tex.as_posix():
            raise ValueError("invalid metrics_tex path")
        outputs[name] = "\n".join(f"\\newcommand{{\\{key}}}{{{row['formatted']}}}" for key, row in metrics.items())
    if not emit_metrics_only:
        records = []
        sources = array(spec, "code_refs")
        editions = array(spec, "editions", required=True)
        deliverables = array(spec, "deliverables")
        for items in (sources, editions, deliverables):
            check_ids(items)
        for edition in editions:
            array(edition, "pages", str)
        if "required_zoom_levels" in spec:
            levels = array(spec, "required_zoom_levels", str)
            if not levels or not set(levels) <= {"Z0", "Z1", "Z2", "Z3"}:
                raise ValueError("expected valid required zoom levels")
        for source in sources:
            blob, record = read_source(source, path.parent, worktree, heads)
            check_symbols(source, blob)
            records.append(dict(record, symbols=source["symbols"]))
        site = GuideSite((path.parent / spec["site_root"]).resolve(),
                         PortalDocument if "docs_portal" in spec else Document)
        editions = site.editions(spec, metrics, {source["id"] for source in sources})
        deliverables = inspect_site(site, deliverables, patterns)
        report = dict(sealed=not worktree, artifacts=artifacts, code_refs=records,
                      editions=editions, deliverables=deliverables)
        if "docs_portal" in spec:
            report["docs_portal"] = check_portal(site, spec, patterns)
        outputs["guide_provenance.json"] = json.dumps(report, ensure_ascii=False, indent=2)
        outputs["guide_gallery.html"] = guide_gallery(report)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        paths = []
        for name, content in outputs.items():
            check_text(patterns, name, name + "\n" + content)
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content + "\n", encoding="utf-8")
            paths.append(target)
        destinations = [Path(data_dir).resolve()]
        if sync_out:
            destinations.append(Path(sync_out).resolve())
        for dest in dict.fromkeys(destinations):
            sync_files(stage, paths, dest, prune_paper=False)
    return Path(data_dir) / ("metrics.json" if emit_metrics_only else "guide_provenance.json")
