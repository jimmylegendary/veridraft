"""Check progressive guide editions and their local resource graph."""

from html import unescape
from html.parser import HTMLParser
import re
from urllib.parse import unquote, urlsplit

from .prepared import safe_file


def decoded(value):
    return unquote(unescape(value)).strip()


VOID = set("area base br col embed hr img input link meta param source track wbr".split())
CSS_URL = re.compile(r"""(?:(@import\s*)?url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]+))\s*\)|(@import\s*)(?:"([^"]*)"|'([^']*)'))""",
                     re.I)


def css_urls(css):
    css = re.sub(r"/\*.*?\*/", "", decoded(css), flags=re.S)
    css = re.sub(r"\\([0-9a-fA-F]{1,6})\s?|\\([^\n])",
                 lambda m: chr(int(m[1], 16)) if m[1] else m[2], css)
    for match in CSS_URL.finditer(css):
        url = next(value for value in (match[2], match[3], match[4], match[6], match[7]) if value is not None)
        yield url, bool(match[1] or match[5])


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.stack = []
        self.ids = {}
        self.zooms = set()
        self.links = []
        self.stylesheets = []
        self.steps = []
        self.bindings = []
        self.refs = set()
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if len(a) != len(attrs):
            raise ValueError("duplicate HTML attribute")
        zoom = self.stack[-1][1] if self.stack else None
        if "data-zoom" in a:
            zoom = a["data-zoom"]
            if not re.fullmatch(r"Z[0-3]", zoom):
                raise ValueError("invalid zoom level")
            self.zooms.add(zoom)
        if "id" in a:
            if not a["id"] or a["id"] in self.ids:
                raise ValueError("empty/duplicate HTML id")
            self.ids[a["id"]] = zoom
        if "data-zoom-next" in a:
            self.steps.append((zoom, a["data-zoom-next"]))
        if "data-code-ref" in a:
            self.refs.add(a["data-code-ref"])
        metric = None
        if "data-vd" in a:
            metric = []
            self.bindings.append((a["data-vd"], metric))
        if tag not in VOID:
            self.stack.append((tag, zoom, metric))
        if tag == "base" and "href" in a:
            raise ValueError("base href unsupported in offline guide")
        if "src" in a:
            self.links.append((a["src"], False))
        for candidate in decoded(a.get("srcset", "")).split(","):
            if candidate.strip():
                self.links.append((candidate.split()[0], False))
        if tag in {"link", "a"} and "href" in a:
            self.links.append((a["href"], tag == "a"))
        if tag == "link" and "stylesheet" in a.get("rel", "").lower().split() and "href" in a:
            self.stylesheets.append(a["href"])
        self.add_css(a.get("style", ""))

    def add_css(self, css):
        for url, imported in css_urls(css):
            self.links.append((url, False))
            if imported:
                self.stylesheets.append(url)

    def handle_endtag(self, tag):
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] == "style":
            self.add_css(data)
        for tag, _, metric in self.stack:
            if metric is not None:
                metric.append(data)


class PortalDocument(Document):
    """Collect navigation and article text alongside ordinary guide checks."""

    blocks = set("address article aside blockquote br dd div dl dt figcaption figure footer "
                 "h1 h2 h3 h4 h5 h6 header hr li main ol p pre section table td th tr ul".split())

    def __init__(self, text):
        self.contexts = []
        self.containers = set()
        self.navigation = {key: [] for key in ("sidebar", "toc", "prev", "next", "lang-switch")}
        self.search = False
        self.body = []
        self.headings = []
        self.article_stack = []
        self.has_region = False
        self.article_pieces = []
        self.article_headings = []
        self.prose_blocks = []
        super().__init__(text)
        self.article_text = self.normalized(self.article_pieces)
        self.article_headings = [(tag, key, self.normalized(parts))
                                 for tag, key, parts in self.article_headings]
        self.prose_blocks = [value for parts in self.prose_blocks if (value := self.normalized(parts))]
        self.article_pieces.clear()

    @staticmethod
    def normalized(parts):
        return " ".join("".join(parts).split())

    def article_context(self):
        return self.article_stack[-1] if self.article_stack else (False, False, None, None)

    def append_article_text(self, text, heading, block):
        self.article_pieces.append(text)
        if heading is not None:
            heading.append(text)
        if block is not None:
            block.append(text)

    def start_article_element(self, tag, attrs, omit):
        region, hidden, heading, block = self.article_context()
        if tag in {"article", "main"}:
            if not self.has_region:
                # Discard the fragment fallback even if this first region is empty.
                self.has_region = True
                self.article_pieces.clear()
                self.article_headings.clear()
                self.prose_blocks.clear()
            if not region:
                heading = block = None
            region = True
        hidden = hidden or omit or tag in {"header", "dialog", "svg"}
        if not hidden and (region or not self.has_region):
            if tag in self.blocks:
                self.append_article_text(" ", heading, block)
            if tag in {"h2", "h3"}:
                heading = []
                self.article_headings.append((tag, attrs.get("id"), heading))
            if tag in {"p", "li"}:
                block = []
                self.prose_blocks.append(block)
        if tag not in VOID:
            self.article_stack.append((region, hidden, heading, block))

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        a = dict(attrs)
        inside, omit, heading, inert = self.contexts[-1] if self.contexts else (set(), False, None, False)
        inert = inert or tag in {"head", "script", "style", "template", "title"}
        markers = {key[10:] for key in a if key.startswith("data-docs-")} if not inert else set()
        containers = markers & {"sidebar", "toc"}
        self.containers.update(containers)
        inside = inside | containers
        controls = markers & {"prev", "next", "lang-switch"}
        href = a.get("href") or ""
        if not inert:
            for key in controls:
                self.navigation[key].append(href if tag == "a" else "")
            if tag == "a" and "href" in a:
                for key in inside:
                    self.navigation[key].append(href)
        if "search" in markers and (tag in {"button", "input", "select"} or
                                    tag == "a" and href or a.get("role") in {"button", "searchbox"}):
            self.search = True
        omit = omit or inert or bool(inside or controls) or "search" in markers or tag == "nav"
        self.start_article_element(tag, a, omit)
        if not omit:
            if tag in self.blocks:
                self.body.append(" ")
            if tag in {"h2", "h3"}:
                heading = []
                self.headings.append((tag, a.get("id"), heading))
        if tag not in VOID:
            self.contexts.append((inside, omit, heading, inert))

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        del self.contexts[len(self.stack):]
        del self.article_stack[len(self.stack):]
        region, hidden, heading, block = self.article_context()
        if tag in self.blocks and not hidden and (region or not self.has_region):
            self.append_article_text(" ", heading, block)
        if tag in self.blocks:
            self.body.append(" ")

    def handle_data(self, data):
        super().handle_data(data)
        region, hidden, article_heading, block = self.article_context()
        if not hidden and (region or not self.has_region):
            self.append_article_text(data, article_heading, block)
        _, omit, heading, _ = self.contexts[-1] if self.contexts else (None, False, None, False)
        if not omit:
            self.body.append(data)
            if heading is not None:
                heading.append(data)


class GuideSite:
    def __init__(self, root, document_type=Document):
        self.document_type = document_type
        self.root = root
        self.documents = {}
        self.checked_stylesheets = set()

    def document(self, path):
        if path not in self.documents:
            self.documents[path] = self.document_type(path.read_text(encoding="utf-8-sig"))
        return self.documents[path]

    def target(self, source, url, navigation=False):
        value = decoded(url).replace("\\", "/")
        parts = urlsplit(value)
        if parts.scheme or parts.netloc or value.startswith("//"):
            if navigation and parts.scheme in {"http", "https", "mailto", "tel"}:
                return None, None
            raise ValueError(f"external resource in {source.name}")
        if parts.path.startswith("/"):
            raise ValueError(f"absolute URL outside guide in {source.name}")
        path = (source.parent / parts.path).resolve() if parts.path else source
        if not path.is_relative_to(self.root):
            raise ValueError(f"outside site root: {source.name}")
        if path.is_dir():
            path = (path / "index.html").resolve()
        if not path.is_relative_to(self.root) or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"missing or empty target in {source.name}: {url}")
        return path, parts.fragment

    def check_stylesheet(self, path):
        if path in self.checked_stylesheets:
            return
        self.checked_stylesheets.add(path)
        for url, imported in css_urls(path.read_text(encoding="utf-8-sig")):
            target, _ = self.target(path, url)
            if imported:
                self.check_stylesheet(target)

    def check_document(self, path):
        doc = self.document(path)
        for url, navigation in doc.links:
            target, fragment = self.target(path, url, navigation)
            if fragment and target.suffix.lower() in {".html", ".htm", ".svg"}:
                if fragment not in self.document(target).ids:
                    raise ValueError(f"missing anchor in {target.name}: {fragment}")
        for url in doc.stylesheets:
            target, _ = self.target(path, url)
            self.check_stylesheet(target)
        for zoom, url in doc.steps:
            target, fragment = self.target(path, url)
            next_zoom = self.document(target).ids.get(fragment)
            if not zoom or not next_zoom or next_zoom <= zoom:
                raise ValueError(f"invalid zoom transition in {path.name}")
        return doc

    def editions(self, spec, metrics, refs):
        levels = set(spec.get("required_zoom_levels", ["Z0", "Z1", "Z2", "Z3"]))
        baseline = {}
        results = []
        if not spec["editions"]:
            raise ValueError("expected at least one guide edition")
        for edition in spec["editions"]:
            zooms, macros, used_refs = set(), set(), set()
            for name in [edition["entry"], *edition.get("pages", [])]:
                path = safe_file(self.root, name)
                if not path.stat().st_size:
                    raise ValueError("empty edition page")
                doc = self.check_document(path)
                zooms.update(doc.zooms)
                used_refs.update(doc.refs)
                for macro, pieces in doc.bindings:
                    row = metrics.get(macro)
                    if row is None:
                        raise ValueError(f"unknown metric: {macro}")
                    value, unit = row["formatted"], row["unit"]
                    allowed = {value, value + unit, (value + " " + unit).strip()}
                    if " ".join("".join(pieces).split()) not in allowed:
                        raise ValueError(f"displayed metric differs: {macro}")
                    macros.add(macro)
            if not levels <= zooms:
                raise ValueError("missing edition zoom levels")
            if not used_refs <= refs:
                raise ValueError("unknown code reference")
            for key, values in (("metric", macros), ("code_ref", used_refs)):
                flag = edition.get(f"require_{key}_parity", True)
                if type(flag) is not bool:
                    raise ValueError("expected boolean parity setting")
                if flag and baseline.setdefault(key, values) != values:
                    raise ValueError(f"edition {key} parity differs")
            results.append(dict(id=edition["id"], entry=edition["entry"], zoom_levels=sorted(zooms),
                                metrics=sorted(macros), code_refs=sorted(used_refs)))
        return results
