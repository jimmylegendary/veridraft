import json
import tempfile
import unittest
from pathlib import Path

from veridraft.core.compile_guide import compile_guide
from veridraft.core.guide_site import PortalDocument


class ArticleTests(unittest.TestCase):
    def test_nested_regions(self):
        doc = PortalDocument("outer<main>A<article>B</article>C</main><article>D</article>end")
        self.assertEqual(doc.article_text, "A B C D")
        self.assertIn("outer", "".join(doc.body))

    def test_empty_region(self):
        doc = PortalDocument("<p>prefix</p><main></main><p>suffix</p>")
        self.assertEqual((doc.article_text, doc.prose_blocks), ("", []))

    def test_fragment(self):
        doc = PortalDocument("<h2 id='key'>A <b>heading</b></h2><p>Some  words</p>")
        self.assertEqual(doc.article_text, "A heading Some words")
        self.assertEqual(doc.article_headings, [("h2", "key", "A heading")])

    def test_inline_words(self):
        doc = PortalDocument("<article><p> A <b>co</b><code>de</code> <a>sample</a><br>end</p><p> </p></article>")
        self.assertEqual(doc.prose_blocks, ["A code sample end"])

    def test_nested_list(self):
        doc = PortalDocument("<ul><li>first<ul><li>second</li></ul>third</li></ul>")
        self.assertEqual(doc.prose_blocks, ["first third", "second"])
        self.assertEqual(doc.article_text, "first second third")

    def test_excluded_elements(self):
        for tag in ("header", "nav", "dialog", "svg", "script", "style", "template", "title"):
            with self.subTest(tag=tag):
                doc = PortalDocument(f"<main><{tag}><h3>x</h3><p>y</p></{tag}><p>kept</p></main>")
                self.assertEqual((doc.article_text, doc.article_headings, doc.prose_blocks), ("kept", [], ["kept"]))

    def test_excluded_controls(self):
        for key in ("sidebar", "toc", "prev", "next", "lang-switch", "search"):
            with self.subTest(key=key):
                doc = PortalDocument(f"<div data-docs-{key}><p>hidden</p></div><p>visible</p>")
                self.assertEqual(doc.prose_blocks, ["visible"])
                self.assertEqual(doc.article_text, "visible")


class DepthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.names = ["index.html", "detail.html", "mirror/index.html", "mirror/detail.html"]
        self.pages = dict.fromkeys(self.names, "<main><p>Blue sky</p><h3 id='s'>Sun</h3></main>")
        self.config = dict(search_index="search.json", require_sidebar_nav=False, require_toc_nav=False,
                           require_prev_next_chain=False, require_lang_switch_mirror=False)
        self.editions = [dict(id=key, entry=entry, pages=[detail])
                         for key, entry, detail in (("a", *self.names[:2]), ("b", *self.names[2:]))]

    def build(self, **options):
        rows = []
        for name, content in self.pages.items():
            path = self.site / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("<input data-docs-search><header data-zoom='Z0'>Portal</header>" + content)
            rows.append(dict(edition="b" if "/" in name else "a", path=name, anchor="", title="Portal", text="Portal"))
        (self.site / "search.json").write_text(json.dumps(dict(version=1, entries=rows)))
        spec = dict(schema="guide-spec@1", site_root="site", required_zoom_levels=["Z0"],
                    artifacts=[], metrics=[], editions=self.editions, docs_portal={**self.config, **options})
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec))
        return json.loads(compile_guide(path, self.root / "out").read_text())["docs_portal"]

    def reject(self, **options):
        with self.assertRaises(ValueError):
            self.build(**options)

    def test_report_and_gallery(self):
        r = self.build(depth_exempt_pages=self.names[::2], min_doc_words={"a": 3})
        for key, value in (("body_chars_per_edition", 24), ("non_exempt_body_chars_per_edition", 12),
                           ("min_page_body_chars_per_edition", 12), ("body_words_per_edition", 6),
                           ("repeated_block_ratio_per_edition", 0), ("repeated_ngram_ratio_per_edition", 0)):
            self.assertEqual(r[key], dict(a=value, b=value))
        gallery = (self.root / "out/guide_gallery.html").read_text()
        for label in ("body characters", "non-exempt characters", "body words", "minimum page characters",
                      "repeated block ratio", "repeated n-gram ratio"):
            self.assertIn(label, gallery)

    def test_edition_minimum(self):
        self.reject(min_body_chars_per_edition={"b": 25})

    def test_non_exempt_minimum(self):
        self.reject(depth_exempt_pages=self.names[::2], min_non_exempt_body_chars_per_edition={"a": 13})

    def test_doc_char_minimum(self):
        self.reject(min_doc_body_chars={"a": 13})

    def test_doc_word_minimum(self):
        self.reject(min_doc_words={"b": 4})

    def test_invalid_maps(self):
        for key in ("min_doc_words", "min_doc_body_chars", "min_body_chars_per_edition",
                    "min_non_exempt_body_chars_per_edition"):
            for value in ([], {"x": 1}, {"a": 0}, {"b": True}, {"a": 1.5}):
                with self.subTest(key=key, value=value):
                    self.reject(**{key: value})

    def test_exemption_array(self):
        self.reject(depth_exempt_pages=self.names[0])

    def test_exemption_alias(self):
        self.reject(depth_exempt_pages=["./index.html", "index.html", "mirror/index.html"])

    def test_exemption_unregistered(self):
        self.reject(depth_exempt_pages=["search.json"])

    def test_exemption_excluded(self):
        self.reject(depth_exempt_pages=self.names[1::2], exclude_from_portal_chrome=self.names[1::2])

    def test_exemption_asymmetric(self):
        self.reject(depth_exempt_pages=self.names[:1])

    def test_no_eligible_pages(self):
        report = self.build(depth_exempt_pages=self.names, min_h3_per_doc=10)
        self.assertEqual(report["min_page_body_chars_per_edition"], dict(a=None, b=None))
        self.assertEqual(report["repeated_ngram_ratio_per_edition"]["a"], 0.0)
        for key in ("min_doc_words", "min_doc_body_chars", "min_non_exempt_body_chars_per_edition"):
            self.reject(depth_exempt_pages=self.names, **{key: {"a": 1}})

    def test_h3_count(self):
        self.pages["index.html"] += "<h3 id='outside'>More</h3>"
        self.reject(min_h3_per_doc=2)

    def test_h3_id(self):
        self.pages["index.html"] = "<main><h3>Sun</h3></main>"
        self.reject(min_h3_per_doc=0)

    def test_legacy_unanchored_heading(self):
        self.pages["index.html"] = "<main><h3>Sun</h3></main>"
        self.assertEqual(self.build()["search_entries"], 4)

    def test_h3_exemption(self):
        self.pages["index.html"] = "<main></main>"
        self.build(min_h3_per_doc=1, depth_exempt_pages=self.names[::2])

    def test_toc_missing(self):
        self.pages["index.html"] += "<a href='#s'>Sun</a>"
        self.reject(require_h3_toc=True)

    def test_toc_present(self):
        for name in self.names:
            self.pages[name] += "<nav data-docs-toc><a href='#s'>Sun</a></nav>"
        self.build(require_h3_toc=True)

    def test_scalar_ranges(self):
        for key, values in (("require_h3_toc", [1]), ("min_h3_per_doc", [False, -1, 1.5]),
                            ("ngram_size", [True, 1, 2.5]), ("max_repeated_block_ratio", [True, -1, 1]),
                            ("max_repeated_ngram_ratio", [False, -0.2, 1.2, "0"])):
            for value in values:
                with self.subTest(key=key, value=value):
                    self.reject(**{key: value})

    def test_block_cutoff(self):
        for size, expected in ((79, 0), (80, 0.5)):
            self.pages.update(dict.fromkeys(self.names, "<p>" + "x" * size + "</p>"))
            report = self.build(max_repeated_block_ratio=expected)
            self.assertEqual(report["repeated_block_ratio_per_edition"]["a"], expected)
        self.reject(max_repeated_block_ratio=0.49)

    def test_partial_ngram_match(self):
        self.pages["index.html"] = "<p>One two three four five six seven eight nine</p>"
        self.pages["detail.html"] = "<p>ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT ten</p>"
        report = self.build(max_repeated_ngram_ratio=0.25, max_repeated_block_ratio=0)
        self.assertEqual(report["repeated_ngram_ratio_per_edition"], dict(a=0.25, b=0))
        self.reject(max_repeated_ngram_ratio=0.2499999)

    def test_gram_boundaries(self):
        self.pages.update(dict.fromkeys(self.names, "<p>One</p><li>Two</li>"))
        self.build(ngram_size=2, max_repeated_ngram_ratio=0)

    def test_exempt_repetition(self):
        self.pages.update(dict.fromkeys(self.names, "<p>" + "longword " * 12 + "</p>"))
        self.build(depth_exempt_pages=self.names[::2], ngram_size=12,
                   max_repeated_ngram_ratio=0, max_repeated_block_ratio=0)
