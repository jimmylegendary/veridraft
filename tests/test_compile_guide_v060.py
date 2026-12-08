import json
import posixpath
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from veridraft.core.compile_guide import compile_guide


class PortalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.pages = {}
        self.rows = []
        self.portal = dict(search_index="search.json", exclude_from_portal_chrome=["./deck.html"])
        self.spec = dict(schema="guide-spec@1", site_root="site", artifacts=[], metrics=[],
                         required_zoom_levels=["Z0", "Z1"], editions=[], docs_portal=self.portal)
        slugs = ["index.html", "notes/start.html", "notes/end.html"]
        for lang, prefix, other in [("one", "", "two/"), ("two", "two/", "")]:
            names = [prefix + slug for slug in slugs]
            self.spec["editions"].append(dict(id=lang, entry=names[0], pages=names[1:]))
            for i, (slug, name) in enumerate(zip(slugs, names)):
                def link(target, marker=""):
                    url = posixpath.relpath(target, posixpath.dirname(name) or ".")
                    return f'<a href="{url}" {marker}>Menu only</a>'
                prev = link(names[i-1], "data-docs-prev") if i else ""
                nxt = link(names[i+1], "data-docs-next") if i+1 < len(names) else ""
                side = "".join(link(n) for n in names)
                self.pages[name] = (f'<nav data-docs-sidebar>{side}</nav><input data-docs-search>'
                                    '<nav data-docs-toc><a href="#a">A</a><a href="#b">B</a></nav>'
                                    f'<main data-zoom="Z{i % 2}"><h2 id="a">First</h2>'
                                    '<p>Fresh   <b>ink</b></p><h2 id="b">Second</h2>'
                                    '<h3 id="c">Extra</h3></main><script>Script only</script>'
                                    f'{prev}{nxt}{link(other + slug, "data-docs-lang-switch")}')
                for anchor, title in [("", "Fresh ink"), ("a", "First"), ("b", "Second")]:
                    self.rows.append(dict(edition=lang, path=name, anchor=anchor, title=title, text="Fresh ink"))
        self.spec["editions"][0]["pages"].append("deck.html")
        self.pages["deck.html"] = '<section data-zoom="Z2">Appendix</section>'

    def build(self, **options):
        for name, content in self.pages.items():
            path = self.site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        (self.site / "search.json").write_text(json.dumps(dict(version=1, entries=self.rows)))
        spec = self.root / "spec.json"
        spec.write_text(json.dumps(self.spec))
        return compile_guide(spec, self.root / "out", **options)

    def reject(self, error):
        with self.assertRaisesRegex(ValueError, error):
            self.build()

    def edit(self, before, after, page="index.html"):
        self.assertIn(before, self.pages[page])
        self.pages[page] = self.pages[page].replace(before, after, 1)

    def test_portal(self):
        report = json.loads(self.build().read_text())
        self.assertEqual(report["docs_portal"]["search_entries"], 18)
        self.assertIn("18 search entries", (self.root / "out/guide_gallery.html").read_text())

    def test_bootstrap(self):
        self.spec["docs_portal"] = None
        del self.spec["editions"]
        self.assertEqual(json.loads(self.build(emit_metrics_only=True).read_text()), {})

    def test_schema(self):
        for key, value in [("min_doc_pages_per_edition", True), ("min_doc_pages_per_edition", 0),
                           ("unlisted", True), ("require_sidebar_nav", 1), ("search_index", "/index"),
                           ("exclude_from_portal_chrome", "deck.html")]:
            with self.subTest(key=key):
                self.spec["docs_portal"] = {**self.portal, key: value}
                self.reject("portal|path")

    def test_unregistered_exclusion(self):
        self.portal["exclude_from_portal_chrome"].append("search.json")
        self.reject("exclude")

    def test_duplicate_page(self):
        self.spec["editions"][0]["pages"].append("./index.html")
        self.reject("duplicate")

    def test_outside_prefix(self):
        self.spec["editions"][1]["pages"].append("notes/start.html")
        self.reject("prefix|duplicate")

    def test_order(self):
        self.spec["editions"][1]["pages"].reverse()
        self.reject("slug")

    def test_minimum(self):
        self.portal["min_doc_pages_per_edition"] = 4
        self.reject("minimum")

    def test_excluded_zoom(self):
        self.spec["required_zoom_levels"].append("Z2")
        self.spec["editions"][1]["pages"].append("two/deck.html")
        self.pages["two/deck.html"] = self.pages["deck.html"]
        self.portal["exclude_from_portal_chrome"].append("two/deck.html")
        self.reject("portal.*zoom")

    def test_sidebar_direct(self):
        self.edit('href="notes/end.html"', 'href="index.html"')
        self.reject("sidebar")

    def test_search_control(self):
        self.edit("data-docs-search", "title")
        self.reject("search control")

    def test_toc_coverage(self):
        self.edit('href="#b"', 'href="#c"')
        self.reject("toc")

    def test_toc_body_target(self):
        self.edit("<nav data-docs-sidebar>", '<nav data-docs-sidebar><h3 id="side">Menu</h3>')
        self.edit('href="#b"', 'href="#side"')
        self.reject("toc")

    def test_endpoint(self):
        self.pages["index.html"] += '<a href="index.html" data-docs-prev>Back</a>'
        self.reject("prev")

    def test_middle_chain(self):
        self.edit("data-docs-next", "data-docs-prev", "notes/start.html")
        self.reject("prev|next")

    def test_mirror(self):
        self.edit('href="two/index.html"', 'href="two/notes/end.html"')
        self.reject("mirror")

    def test_duplicate_search_key(self):
        self.rows.append(self.rows[0])
        self.reject("duplicate")

    def test_base_and_heading_coverage(self):
        for i in [0, 1]:
            row = self.rows.pop(i)
            self.reject("coverage")
            self.rows.insert(i, row)

    def test_search_body(self):
        for text in ["Menu only", "Script only", "   "]:
            self.rows[0]["text"] = text
            self.reject("search")

    def test_search_anchor(self):
        self.rows[0]["anchor"] = "absent"
        self.reject("anchor")

    def test_search_forbidden(self):
        self.rows[0]["text"] = "reserved"
        self.spec["forbid_patterns"] = ["reserved"]
        self.reject("forbidden")

    def test_disabled_navigation(self):
        for key in ["require_sidebar_nav", "require_toc_nav", "require_prev_next_chain",
                    "require_lang_switch_mirror"]:
            self.portal[key] = False
        self.edit("data-docs-sidebar", "title")
        self.edit("data-docs-toc", "title")
        self.edit("data-docs-next", "title")
        self.edit("data-docs-lang-switch", "title")
        self.build()

    def test_exclusion_skips_portal_markup(self):
        self.pages["deck.html"] += '<span data-docs-next>Slide</span>'
        self.build()

    def test_inert_search_button(self):
        self.edit("<input data-docs-search>", "<template><button data-docs-search></button></template>")
        self.reject("search control")

    def test_search_key_page(self):
        self.rows[0]["path"] = "deck.html"
        self.reject("search page")

    def test_search_index_schema(self):
        self.build()
        index = self.site / "search.json"
        for data in [[], {"version": True, "entries": []}, {"version": 1, "entries": {}},
                     {"version": 1, "entries": [dict(self.rows[0], anchor=None)]}]:
            with self.subTest(data=data):
                index.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "search"):
                    compile_guide(self.root / "spec.json", self.root / "out")

    def test_single_page_cli(self):
        self.spec["editions"] = [dict(id="one", entry="index.html")]
        self.spec["required_zoom_levels"] = ["Z0"]
        self.portal["exclude_from_portal_chrome"] = []
        self.edit("data-docs-next", "title")
        self.rows = self.rows[:3]
        self.build()
        dest = self.root / "cli"
        subprocess.run([sys.executable, "-m", "veridraft", "compile-guide", str(self.root / "spec.json"),
                        "--data-dir", str(dest)], check=True, capture_output=True)
        report = json.loads((dest / "guide_provenance.json").read_text())
        self.assertTrue(report["sealed"])
        self.assertEqual(report["docs_portal"]["pages_per_edition"], {"one": 1})
