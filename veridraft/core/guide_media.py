"""Inspect guide downloads, archive members, and unlisted publication files."""

from html import unescape
import json
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree
from zipfile import ZipFile

from .paper_qa import png_metadata
from .prepared import safe_file


def check_text(patterns, name, text):
    for pattern in patterns:
        if pattern.search(text) or pattern.search(unescape(text)):
            raise ValueError(f"forbidden content in {name}")


def scan_bytes(patterns, name, data):
    text = data.decode("utf-8-sig", errors="replace")
    check_text(patterns, name, text)
    text_parts = (".xml", ".rels", ".txt", ".js", ".css", ".html", ".json", ".svg")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or (b"\0" in data[:64] and name.lower().endswith(text_parts)):
        for encoding in ("utf-16-le", "utf-16-be"):
            check_text(patterns, name, data.decode(encoding, errors="replace"))
    suffix = Path(name).suffix.lower()
    if suffix == ".png":
        check_text(patterns, name, png_metadata(data))
    elif name.lower().endswith((".xml", ".rels", ".svg")):
        root = ElementTree.fromstring(data)
        check_text(patterns, name, "".join(root.itertext()))
        for element in root.iter():
            for value in element.attrib.values():
                check_text(patterns, name, value)
    elif suffix == ".json":
        check_text(patterns, name, json.dumps(json.loads(data), ensure_ascii=False))


def inspect_site(site, deliverables, patterns):
    sizes = {}
    for path in sorted(site.root.rglob("*")):
        if path.is_symlink():
            raise ValueError("symlink in published guide")
        if path.is_dir():
            continue
        name = path.relative_to(site.root).as_posix()
        check_text(patterns, name, name)
        data = path.read_bytes()
        suffix = path.suffix.lower()
        scan_bytes(patterns, name, data)
        if suffix == ".css":
            site.check_stylesheet(path)
        elif suffix in {".html", ".htm"}:
            site.check_document(path)
        elif suffix == ".pdf":
            def poppler(args):
                return subprocess.check_output(args, timeout=90).decode("utf-8", errors="strict")

            info = poppler(["pdfinfo", "-enc", "UTF-8", path])
            sizes[path] = int(re.search(r"^Pages:\s+(\d+)$", info, re.M)[1])
            for output in (info, poppler(["pdfinfo", "-custom", "-enc", "UTF-8", path]),
                           poppler(["pdfinfo", "-meta", path]), poppler(["pdftotext", "-enc", "UTF-8", path, "-"])):
                check_text(patterns, name, output)
        elif suffix == ".pptx":
            slides = set()
            with ZipFile(path) as archive:
                for part in archive.infolist():
                    check_text(patterns, name, part.filename)
                    scan_bytes(patterns, part.filename, archive.read(part))
                    if re.fullmatch(r"ppt/slides/slide[1-9]\d*\.xml", part.filename):
                        slides.add(part.filename)
            sizes[path] = len(slides)
    results = []
    for item in deliverables:
        path = safe_file(site.root, item["path"])
        kind = item["kind"]
        if kind not in {"pdf", "pptx"} or path.suffix.lower() != "." + kind:
            raise ValueError("deliverable kind/path mismatch")
        key = "pages" if kind == "pdf" else "slides"
        minimum = item.get("min_" + key, 1)
        if type(minimum) is not int or minimum < 1 or sizes[path] < minimum:
            raise ValueError(f"insufficient {key}: {item['id']}")
        results.append(dict(id=item["id"], path=item["path"], kind=kind, **{key: sizes[path]}))
    return results
