import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
import zlib

from veridraft.core.paper_render import gallery
from veridraft.core.pdf import write_text_pdf


class CompileGuideTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.site = self.root / "site"
        self.site.mkdir()
        self.out = self.root / "build"
        self.synced = self.root / "export"
        self.page = self.site / "index.html"
        self.html = ('<section id="intro" data-zoom="Z0"><a href="#one" data-zoom-next="#one">Next</a></section>'
                     '<section id="one" data-zoom="Z1"></section><section id="two" data-zoom="Z2"></section>'
                     '<section id="end" data-zoom="Z3"><span data-vd="VDSize"><b>10</b> %</span>'
                     '<code data-code-ref="api">run</code></section>')
        self.page.write_text(self.html)
        (self.repo / "counts.json").write_text('{"size":10}')
        (self.repo / "api.py").write_text('class Engine:\n    async def run(self): pass\n# ghost\n')
        (self.repo / "symbols.txt").write_text("build_index builder")
        git = ["git", "-C", str(self.repo)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "-qm", "snapshot"], check=True)
        self.commit = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        self.spec = dict(schema="guide-spec@1", site_root="site", metrics_tex="tex/metrics.tex",
                         artifacts=[dict(id="sample", repo="source", path="counts.json", commit="HEAD")],
                         metrics=[dict(macro="VDSize", artifact="sample", pointer="/size", digits=0, unit="%")],
                         derived_metrics=[dict(macro="VDDouble", op="sum", numerator="VDSize", denominator="VDSize")],
                         code_refs=[dict(id="api", repo="source", path="api.py", commit=self.commit,
                                         symbols=["Engine", "run"])], editions=[dict(id="first", entry="index.html")],
                         deliverables=[], forbid_patterns=["/srv/synthetic-leak"])

    def compile(self, *args, error=None):
        spec = self.root / "spec.json"
        spec.write_text(json.dumps(self.spec))
        p = subprocess.run([sys.executable, "-m", "veridraft", "compile-guide", str(spec),
                            "--data-dir", str(self.out), "--sync-out", str(self.synced), *args],
                           capture_output=True, text=True)
        if error is None:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
            self.assertRegex(p.stderr, error)

    def test_sealed_exports(self):
        self.compile()
        provenance = json.loads((self.synced / "guide_provenance.json").read_text())
        self.assertTrue(provenance["sealed"])
        self.assertNotIn(str(self.root), json.dumps(provenance))
        self.assertEqual(provenance["artifacts"][0]["commit"], self.commit)
        self.assertEqual((self.out / "guide_gallery.html").read_bytes(), (self.synced / "guide_gallery.html").read_bytes())
        self.assertIn(r"\newcommand{\VDDouble}{20.00}", (self.synced / "tex/metrics.tex").read_text())

    def test_worktree_and_pinned_inputs(self):
        (self.repo / "counts.json").write_text('{"size":20}')
        (self.repo / "api.py").write_text("# changed")
        self.compile(error="HEAD")
        self.page.write_text(self.html.replace("<b>10", "<b>20"))
        self.compile("--worktree")
        self.assertFalse(json.loads((self.out / "guide_provenance.json").read_text())["sealed"])
        self.spec["artifacts"][0]["commit"] = self.commit
        self.page.write_text(self.html)
        self.compile("--worktree")

    def test_metrics_only(self):
        del self.spec["editions"]
        self.spec["deliverables"] = [{}]
        self.compile("--emit-metrics-only")
        for dest in (self.out, self.synced):
            self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
                             {"metrics.json", "tex/metrics.tex"})
            self.assertEqual(json.loads((dest / "metrics.json").read_text())["VDSize"]["formatted"], "10")

    def test_symbol_definitions(self):
        self.spec["code_refs"][0]["symbols"] = ["ghost"]
        self.compile(error="symbol")

    def test_html_rejections(self):
        for before, after, error in [
            ("<b>10", "<b>110", "metric"), ('data-zoom="Z0"', 'data-zoom="Z2"', "zoom"),
            ('data-zoom-next="#one"', 'data-zoom-next="#intro"', "zoom"),
            ('href="#one"', 'href="#missing"', "anchor"), ('id="two"', 'id="one"', "duplicate"),
            ('"Z3"', '"Z2"', "zoom"), ('href="#one"', 'href="../spec.json"', "outside"),
            ('href="#one"', 'href="absent.html"', "missing"), ('"api"', '"other"', "code ref"),
            ("</code>", '</code><img srcset="a.png 1x, %2f%2fexample.invalid/b.png 2x">', "external|missing"),
            ("</code>", '</code><style>@import "https&colon;//example.invalid/a.css";</style>', "external"),
        ]:
            with self.subTest(after=after):
                self.page.write_text(self.html.replace(before, after))
                self.compile(error=error)

    def test_edition_parity(self):
        self.spec["editions"].append(dict(id="second", entry="second.html"))
        for attr in ["data-vd", "data-code-ref"]:
            (self.site / "second.html").write_text(self.html.replace(attr, "title"))
            self.compile(error="parity")

    def test_css_and_unlisted_files(self):
        (self.site / "extra.css").write_text('a {background:url(https://example.invalid/p.png)}')
        self.compile(error="external")
        (self.site / "extra.css").unlink()
        (self.site / "extra.json").write_text('"/srv/synthetic-leak"')
        self.compile(error="forbidden")

    def test_stylesheet_import_chain(self):
        self.page.write_text(self.html + '<link rel="stylesheet" href="theme">')
        (self.site / "theme").write_text('@import url("palette");')
        (self.site / "palette").write_text('@import "theme"; body {color: navy}')
        self.compile()
        (self.site / "palette").write_text('body {background:url(//example.invalid/tile)}')
        self.compile(error="external")

    def test_git_directory_is_not_a_source_blob(self):
        self.spec["code_refs"][0].update(path=".", symbols=["api"])
        self.compile(error="path")
        (self.repo / "module").mkdir()
        (self.repo / "module" / "symbols").write_text("sample")
        git = ["git", "-C", str(self.repo)]
        subprocess.run([*git, "add", "module"], check=True)
        subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "-qm", "add tree"], check=True)
        sha = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        self.spec["code_refs"][0].update(path="module", commit=sha, symbols=["symbols"])
        self.compile(error="blob")

    def test_pdf_metadata_and_minimum(self):
        path = self.site / "book.pdf"
        write_text_pdf(str(path), "Sample", ["Content"])
        self.spec["deliverables"] = [dict(id="book", kind="pdf", path="book.pdf", min_pages=2)]
        self.compile(error="pages")
        self.spec["deliverables"][0]["min_pages"] = 1
        self.compile()
        # Append an incremental trailer with a hex-encoded document title.
        data = path.read_bytes()
        prev = int(re.search(rb"startxref\n(\d+)", data)[1])
        info = b"6 0 obj\n<< /Title <" + b"/srv/synthetic-leak".hex().encode() + b"> >>\nendobj\n"
        path.write_bytes(data + info + (f"xref\n6 1\n{len(data):010} 00000 n \ntrailer\n"
                         f"<< /Size 7 /Root 1 0 R /Prev {prev} /Info 6 0 R >>\n"
                         f"startxref\n{len(data)+len(info)}\n%%EOF\n").encode())
        self.compile(error="forbidden")

    def test_deck_parts_and_embedded_png(self):
        def chunk(kind, data):
            payload = kind + data
            return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload))

        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
               + chunk(b"zTXt", b"caption\0\0" + zlib.compress(b"/srv/synthetic-leak"))
               + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b""))
        path = self.site / "slides.pptx"
        self.spec["deliverables"] = [dict(id="slides", kind="pptx", path=path.name, min_slides=2)]
        with ZipFile(path, "w") as deck:
            deck.writestr("ppt/slides/slide1.xml", "<slide/>")
        self.compile(error="slides")
        self.spec["deliverables"][0]["min_slides"] = 1
        self.compile()
        for part in ["ppt/notesSlides/notesSlide1.xml", "docProps/core.xml", "ppt/charts/chart1.xml",
                     "ppt/_rels/presentation.xml.rels", "ppt/media/image1.png"]:
            with self.subTest(part=part):
                with ZipFile(path, "w") as deck:
                    deck.writestr("ppt/slides/slide1.xml", "<slide/>")
                    deck.writestr(part, png if part.endswith(".png") else "<v>/srv/synthetic-leak</v>")
                self.compile(error="forbidden")

    def test_text_symbol_boundaries(self):
        self.spec["code_refs"][0].update(path="symbols.txt", symbols=["build_index"])
        self.compile()
        self.spec["code_refs"][0]["symbols"] = ["build"]
        self.compile(error="symbol")

    def test_metric_operations_and_precision(self):
        self.spec["metrics"][0].update(scale=2)
        del self.spec["metrics"][0]["digits"]
        self.spec["derived_metrics"] = [
            dict(macro="VD" + name, op=op, numerator="VDSize", denominator="VDSize")
            for name, op in [("Ratio", "ratio"), ("Diff", "diff"), ("Sum", "sum"), ("Product", "product"),
                             ("Distance", "abs_diff"), ("Reduction", "pct_reduction")]]
        self.compile("--emit-metrics-only")
        rows = json.loads((self.out / "metrics.json").read_text())
        self.assertEqual({k: v["formatted"] for k, v in rows.items()},
                         dict(VDSize="20.000", VDRatio="1.00", VDDiff="0.00", VDSum="20.00",
                              VDProduct="100.00", VDDistance="0.00", VDReduction="0.00"))
        self.spec["metrics"][0]["macro"] = "VDSize2"
        self.compile("--emit-metrics-only", error="macro")

    def test_cross_page_zoom_anchor_and_assets(self):
        (self.site / "chapters").mkdir()
        (self.site / "asset.js").write_text("void 0")
        detail = self.site / "chapters" / "deep.html"
        detail.write_text('<section id="target" data-zoom="Z3"><script src="../asset.js"></script></section>')
        self.spec["editions"][0]["pages"] = ["chapters/deep.html"]
        self.page.write_text(self.html.replace('id="end" data-zoom="Z3"', 'id="end" data-zoom="Z2"')
                             .replace("</code>", '</code><a data-zoom-next="chapters/deep.html#target" '
                                                 'href="chapters/deep.html#target">Detail</a>'))
        self.compile()
        detail.write_text(detail.read_text().replace('id="target"', 'id="other"'))
        self.compile(error="anchor|zoom")
        (self.site / "asset.js").write_bytes(b"")
        self.page.write_text(self.html)
        self.compile(error="empty")

    def test_encoded_external_assets(self):
        (self.site / "ok.png").write_bytes(b"temporary")
        for element in ['<img src="https%3a//example.invalid/p">',
                        '<img srcset="ok.png 1x, %2f%2fexample.invalid/p 2x">',
                        '<link rel="stylesheet" href="https&colon;//example.invalid/s">',
                        '<i style="background:URL(%2f%2fexample.invalid/p)"></i>']:
            with self.subTest(element=element):
                self.page.write_text(self.html + element)
                self.compile(error="external")

    def test_schema_types_fail_closed(self):
        for key, value in [("forbid_patterns", {}), ("deliverables", {}), ("required_zoom_levels", "Z0"),
                           ("editions", []), ("code_refs", {})]:
            with self.subTest(key=key):
                saved = self.spec.copy()
                self.spec[key] = value
                self.compile(error="expected")
                self.spec = saved

    def test_bibliography_scroll(self):
        report = dict(editions=[dict(id="main", pages=[], body_pages=1, total_pages=1, max_overfull_pt=0)],
                      claims=[], double_blind_enabled=False, cited_keys=["first", "second"],
                      orphan_bib_keys=["unused"], bib_entry_count=3, media_previews=[], sources=[],
                      metrics=[], derived_metrics=[])
        gallery(self.root, report)
        html = (self.root / "visual_gallery.html").read_text()
        self.assertRegex(html, r'3 entries.*unused.*2 cited.*<div class="vd-bib-scroll" '
                               r'style="max-height:170px;overflow-y:auto[^"]*">first, second</div>')
