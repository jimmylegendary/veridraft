"""Source equivalence, disclosure, and layout checks for declarative manuscripts."""

import operator
import re
import shutil
import subprocess
from pathlib import Path

from .prepared import numeric


def derived_value(binding, raw):
    try:
        n = raw[binding["numerator"]]
        d = raw[binding["denominator"]]
        op = binding["op"]
        operations = {
            "ratio": operator.truediv, "diff": operator.sub, "sum": operator.add,
            "product": operator.mul, "abs_diff": lambda a, b: abs(a - b),
            "pct_reduction": lambda a, b: (a - b) / a * 100,
        }
        value = numeric(operations[op](n, d) * numeric(binding.get("scale", 1)))
    except (KeyError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid derived metric {binding['macro']}: {exc}") from exc
    digits = binding.get("digits", 2)
    if type(digits) is not int or not 0 <= digits <= 12:
        raise ValueError("derived metric precision out of bounds")
    return f"{value:.{digits}f}"


def blind_scan(text, blind, name):
    if blind.get("enabled"):
        for pattern in blind.get("forbid_patterns", []):
            if re.search(pattern, text):
                raise ValueError(f"double-blind forbidden pattern in {name}")


def disclosure(text, name):
    paragraphs = re.split(r"\n\s*\n|\\par\b", text)
    for p in paragraphs:
        p = re.sub(r"-\s*\n\s*", "-", p)
        purpose = re.search(r"\b(?:for|to)\s+[\w-]+|edit|draft|translat|proofread|"
                            r"diagram|analysis|grammar|작성|번역|교정|편집|분석|검토", p, re.I)
        tool = re.search(r"(?:used?|using|with|via|employed)\s+(?:the\s+|an?\s+)?"
                         r"(?!for\b|to\b|it\b)[\w][\w.-]+|"
                         r"[A-Za-z][\w.-]*(?:을|를|로|으로)|도구\s*[은는:]?\s*\w+", p, re.I)
        if ("AI-assisted" in p and purpose and tool and not re.search(r"TODO|placeholder|TBD|\{(?:tool|purpose)\}", p, re.I)
                and re.search(r"author|저자", p, re.I)
                and re.search(r"responsib|accountab|책임", p, re.I)
                and len(p.split()) >= 7):
            return
    raise ValueError(f"missing substantive AI-assisted disclosure in {name}")


def authored_text(entry, files, metrics):
    def expand(name, stack):
        if name == metrics:
            return ""
        if name in stack:
            raise ValueError(f"cyclic TeX input: {name}")
        text = re.sub(r"(?<!\\)%[^\n]*", "", files[name].decode())

        def include(match):
            target = match[1]
            if target not in files and target != metrics:
                target += ".tex"
            return expand(target, stack | {name})

        return re.sub(r"\\(?:input|include)\s*\{([^}]+)\}", include, text)

    text = expand(entry, set())
    # Consume balanced replacement bodies, including nested formatting commands.
    declaration = re.compile(r"\\(?:newcommand|renewcommand|providecommand)\*?\s*(?:\{\\[A-Za-z@]+\}|\\[A-Za-z@]+)\s*(?:\[[^\]]*\]\s*)*\{")
    chunks = []
    start = 0
    while match := declaration.search(text, start):
        chunks.append(text[start:match.start()])
        depth, start = 1, match.end()
        while start < len(text) and depth:
            if text[start] == "\\":
                start += 2
                continue
            depth += (text[start] == "{") - (text[start] == "}")
            start += 1
    chunks.append(text[start:])
    text = "".join(chunks)
    return text.partition(r"\begin{document}")[2].partition(r"\end{document}")[0]


def usage(text):
    citations = re.findall(r"\\cite[a-zA-Z*]*\s*(?:\[[^\]]*\]\s*)*\{([^}]+)\}", text)
    return (set(re.findall(r"\\(VD[A-Za-z]+)", text)),
            {k.strip() for keys in citations for k in keys.split(",")},
            set(re.findall(r"\\label\s*\{([^}]+)\}", text)))


def check_sources(manifest, files):
    blind = manifest.get("double_blind", {})
    for name, data in files.items():
        if Path(name).suffix.lower() in {".tex", ".sty", ".bib", ".cls"}:
            blind_scan(data.decode(), blind, name)
    reference = None
    for entry in [manifest["paper"], *(v["paper"] for v in manifest.get("variants", []))]:
        text = authored_text(entry, files, manifest.get("metrics_tex", "metrics.tex"))
        if manifest.get("ai_assisted"):
            disclosure(text, entry)
        used = usage(text)
        if reference is not None and used != reference:
            raise ValueError(f"variant macro/citation/label usage differs: {entry}")
        reference = used


def pdf_text(path):
    from .harness import _extract_pdf_text

    fallback = _extract_pdf_text(path) or ""
    text = fallback
    if shutil.which("pdftotext"):
        text = subprocess.check_output(["pdftotext", "-layout", path, "-"],
                                       text=True, timeout=60)
    if not text.strip():
        raise ValueError(f"empty PDF text: {path.name}")
    pages = text.rstrip("\f").split("\f")
    return pages, text + "\n\n" + fallback


def check_pdf(pdf, manifest):
    pages, text = pdf_text(pdf)
    blind = manifest.get("double_blind", {})
    blind_scan(text, blind, pdf.name)
    if manifest.get("ai_assisted"):
        disclosure(text, pdf.name)
    if blind.get("enabled"):
        total = len(pages)
        # Without form feeds the fallback extractor cannot establish pagination.
        if not shutil.which("pdftotext") and any(blind.get(k) for k in ("max_body_pages", "max_total_pages")):
            raise RuntimeError("pdftotext required for page limits")
        body = total
        for index, page in enumerate(pages):
            heading = re.search(r"(?im)^[ \t]*(?:\d+\.?\s+)?(?:References|참고\s*문헌)[ \t]*$", page)
            if heading:
                body = index + int(bool(page[:heading.start()].strip()))
                break
        for key, actual in (("max_body_pages", body), ("max_total_pages", total)):
            if blind.get(key) is not None and actual > blind[key]:
                raise ValueError(f"{pdf.name} exceeds {key}: {actual}")
    if re.search(r"\[\s*\?\s*\]", text):
        raise ValueError("undefined citation in PDF")
    return len(pages)


def check_log(text, threshold):
    if re.search(r"(?:citation|reference).*undefined|undefined (?:citations|references)|multiply.defined", text, re.I):
        raise ValueError("undefined citation/reference or multiply-defined label")
    boxes = []
    for match in re.finditer(r"Overfull \\([hv])box \(([\d.]+)pt[^\n]*", text):
        location = re.search(r"lines? (\d+(?:--\d+)?)", match[0])
        box = {"box": match[1], "pt": float(match[2]), "lines": location[1] if location else None}
        boxes.append(box)
        if box["pt"] > numeric(threshold):
            raise ValueError(f"Overfull exceeds {threshold}pt: {box}")
    return boxes


def png_metadata(data):
    """Validate the PNG chunk stream and collect standard textual metadata."""
    import zlib

    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("invalid PNG signature")
    offset, tags, strings = 8, [], []
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset+4], "big")
        chunk = data[offset+4:offset+8+size]
        crc = data[offset+8+size:offset+12+size]
        kind, payload = chunk[:4], chunk[4:]
        if len(crc) != 4 or zlib.crc32(chunk) != int.from_bytes(crc, "big"):
            raise ValueError("invalid PNG checksum")
        tags.append(kind)
        if kind in (b"tEXt", b"zTXt", b"iTXt"):
            key, value = payload.split(b"\0", 1)
            strings.append(key.decode("latin1"))
            if kind == b"zTXt":
                value = zlib.decompress(value[1:])
            elif kind == b"iTXt":
                flag, rest = value[0], value[2:]
                lang, translated, value = rest.split(b"\0", 2)
                strings.extend([lang.decode(), translated.decode()])
                if flag:
                    value = zlib.decompress(value)
            strings.append(value.decode("utf8" if kind == b"iTXt" else "latin1"))
        offset += 12 + size
        if kind == b"IEND":
            break
    if offset != len(data) or tags[:1] != [b"IHDR"] or tags[-1:] != [b"IEND"] or b"IDAT" not in tags:
        raise ValueError("incomplete PNG")
    return "\n".join(strings)
