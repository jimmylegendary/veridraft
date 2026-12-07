"""Source equivalence, disclosure, and layout checks for declarative manuscripts."""

import operator
import re
import shutil
import subprocess
from pathlib import Path

from .prepared import numeric


def derived_number(binding, raw):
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
    return value


def derived_display(binding, value):
    digits = binding.get("digits", 2)
    if type(digits) is not int or not 0 <= digits <= 12:
        raise ValueError("derived metric precision out of bounds")
    return f"{value:.{digits}f}"


def derived_value(binding, raw):
    return derived_display(binding, derived_number(binding, raw))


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
    # Natbib and biblatex allow optional notes. Plural biblatex commands
    # repeat the note/key group for each work cited by the same command.
    group = r"\s*(?:\[[^\]]*\]\s*)*\{([^{}]+)\}"
    commands = re.compile(r"\\((?:cite|autocite|parencite|textcite|footcite|smartcite|supercite|fullcite)"
                          r"[a-zA-Z]*)(?:\*)?" + group, re.I)
    next_group = re.compile(group)
    cited = set()
    for match in commands.finditer(text):
        cited.update(k.strip() for k in match[2].split(","))
        pos = match.end()
        if match[1].lower().endswith("cites"):
            while more := next_group.match(text, pos):
                cited.update(k.strip() for k in more[1].split(","))
                pos = more.end()
    return (set(re.findall(r"\\(VD[A-Za-z]+)", text)), cited,
            set(re.findall(r"\\label\s*\{([^}]+)\}", text)))


class _BibReader:
    """Read a bibliography in source order, expanding string values at use sites."""

    word = re.compile(r"""[^\s,={}()"#%@]+""")
    trivia = re.compile(r"(?:\s+|%[^\n]*)*")

    def __init__(self, name, data, strings, entries):
        self.name, self.text = name, data
        self.pos = 0
        self.strings, self.entries = strings, entries

    def error(self, reason):
        line = self.text.count("\n", 0, self.pos) + 1
        raise ValueError(f"{self.name}:{line}: {reason}")

    def peek(self):
        self.pos = self.trivia.match(self.text, self.pos).end()
        return self.text[self.pos:self.pos + 1]

    def take(self, token):
        if self.peek() != token:
            self.error(f"expected {token!r}")
        self.pos += 1

    def token(self):
        self.peek()
        match = self.word.match(self.text, self.pos)
        if not match:
            self.error("expected bibliography token")
        self.pos = match.end()
        return match[0]

    def literal(self, opening, closing):
        start = self.pos
        stack = [closing]
        while self.pos < len(self.text):
            c = self.text[self.pos]
            self.pos += 1
            if c == "\\":
                self.pos += 1
            elif c == stack[-1]:
                stack.pop()
                if not stack:
                    return self.text[start:self.pos - 1]
            elif c == "{":
                stack.append("}")
            elif c == "(" and opening == "(" and stack[-1] == ")":
                stack.append(")")
            elif c == "}" and stack[-1] == '"':
                self.error("unbalanced brace in quoted value")
        self.error("unterminated bibliography literal")

    def value(self):
        parts = []
        while True:
            c = self.peek()
            if c in ('"', "{"):
                self.pos += 1
                parts.append(self.literal(c, "}" if c == "{" else c))
            else:
                atom = self.token()
                if atom.isdigit():
                    parts.append(atom)
                elif atom.lower() in self.strings:
                    parts.append(self.strings[atom.lower()])
                else:
                    self.error(f"undefined bibliography string {atom}")
            if self.peek() != "#":
                return "".join(parts)
            self.take("#")

    def parse(self):
        while self.peek():
            self.take("@")
            kind = self.token().lower()
            opening = self.peek()
            if opening not in ("{", "("):
                self.error("expected bibliography entry delimiter")
            self.pos += 1
            close = "}" if opening == "{" else ")"
            if kind == "comment":
                self.literal(opening, close)
                continue
            if kind == "preamble":
                self.value()
            elif kind == "string":
                field = self.token().lower()
                self.take("=")
                self.strings[field] = self.value()
            else:
                key = self.token()
                if key in self.entries:
                    self.error(f"duplicate citation key {key}")
                fields = self.entries[key] = {}
                while self.peek() == ",":
                    self.take(",")
                    if self.peek() == close:
                        break
                    field = self.token().lower()
                    if field in fields:
                        self.error(f"duplicate bibliography field {field}")
                    self.take("=")
                    fields[field] = self.value()
            if self.peek() == ",":
                self.take(",")
            self.take(close)


def bibliography_qa(files, cited, layout):
    strict = layout.get("forbid_orphan_cites", False)
    if type(strict) is not bool:
        raise ValueError("forbid_orphan_cites must be boolean")
    names = [name for name in files if Path(name).suffix.lower() == ".bib"]
    if not names:
        return {"bib_entry_count": None, "cited_keys": sorted(cited), "orphan_bib_keys": None}
    entries = {}
    strings = dict(zip("jan feb mar apr may jun jul aug sep oct nov dec".split(),
                       "January February March April May June July August September October November December".split()))
    for name in names:
        _BibReader(name, files[name].decode(), strings, entries).parse()
    venues = "booktitle journal howpublished eprint archiveprefix school institution publisher techreport note".split()
    for key in sorted(cited):
        if key not in entries:
            raise ValueError(f"undefined citation key {key}")
        fields = {k: v.translate(str.maketrans("", "", "{}")).strip() for k, v in entries[key].items()}
        for field in ("author", "title", "year"):
            if not fields.get(field):
                raise ValueError(f"missing {field} for citation {key}")
        if not any(fields.get(field) for field in venues):
            raise ValueError(f"missing venue for citation {key}")
        if any(re.search(r"\b(?:TODO|TBD|PLACEHOLDER)\b", v, re.I) for v in entries[key].values()):
            raise ValueError(f"placeholder in citation {key}")
    orphans = sorted(entries.keys() - cited)
    if strict and orphans:
        raise ValueError(f"orphan bibliography keys: {', '.join(orphans)}")
    return {"bib_entry_count": len(entries), "cited_keys": sorted(cited), "orphan_bib_keys": orphans}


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
    return bibliography_qa(files, reference[1], manifest.get("layout_qa", {}))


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
    total = body = None
    if shutil.which("pdftotext"):
        total = body = len(pages)
        for index, page in enumerate(pages):
            heading = re.search(r"(?im)^[ \t]*(?:\d+\.?\s+)?(?:References|참고\s*문헌)[ \t]*$", page)
            if heading:
                body = index + int(bool(page[:heading.start()].strip()))
                break
    if blind.get("enabled"):
        for key, actual in (("max_body_pages", body), ("max_total_pages", total)):
            if blind.get(key) is not None:
                if actual is None:
                    raise RuntimeError("pdftotext required for page limits")
                if actual > blind[key]:
                    raise ValueError(f"{pdf.name} exceeds {key}: {actual}")
    if re.search(r"\[\s*\?\s*\]", text):
        raise ValueError("undefined citation in PDF")
    return body, total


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
        if kind == b"IHDR" and (size != 13 or not int.from_bytes(payload[:4], "big")
                                or not int.from_bytes(payload[4:8], "big")):
            raise ValueError("invalid PNG dimensions")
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
