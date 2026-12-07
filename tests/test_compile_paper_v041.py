import hashlib
import json
import unittest

import test_compile_paper_v04 as bilingual
import test_prepared as legacy
from veridraft.core.paper_qa import check_sources, usage
from veridraft.core.prepared import validate_prepared


class BibliographyTests(unittest.TestCase):
    entry = ('@article{sample,author={A. Writer},title="Nested {Title}",'
             'year=2021,journal=series # " Letters"}')
    definitions = ('@comment{Ignore @book{unused, title={Nested}}}\n'
                   '@preamble{"Prefix"}\n@string(series={Example})\n')

    def check(self, source, strict=False, additional=None):
        files = {"en.tex": br"\newcommand{\unused}{\cite{ghost}}\begin{document}\input{body}\end{document}",
                 "body.tex": b"See \\citep[see]{sample}. % \\cite{ignored}\n",
                 "first.bib": (self.definitions + source).encode()}
        if additional is not None:
            files["second.bib"] = additional.encode()
        return check_sources({"paper": "en.tex", "layout_qa": {"forbid_orphan_cites": strict}}, files)

    def test_orphans_and_bibtex_constructs(self):
        extra = "@misc{uncited,note={Incomplete record}}"
        self.assertEqual(self.check(self.entry + extra),
                         dict(bib_entry_count=2, cited_keys=["sample"], orphan_bib_keys=["uncited"]))
        with self.assertRaisesRegex(ValueError, "orphan.*uncited"):
            self.check(self.entry + extra, strict=True)
        self.assertEqual(self.check(self.entry, strict=True)["orphan_bib_keys"], [])

    def test_body_citations_with_notes_and_no_bibliography(self):
        text = r"\parencites[see]{a}[p. 2]{b,c} and \textcite{d}."
        self.assertEqual(usage(text)[1], {"a", "b", "c", "d"})
        files = {"en.tex": (r"\begin{document}" + text + r"\end{document}").encode()}
        self.assertEqual(check_sources({"paper": "en.tex"}, files),
                         dict(bib_entry_count=None, cited_keys=["a", "b", "c", "d"], orphan_bib_keys=None))

    def test_duplicate_key_across_files(self):
        with self.assertRaisesRegex(ValueError, "duplicate citation key"):
            self.check(self.entry, additional=self.entry)

    def test_cited_fields_and_venues(self):
        for field in ("author", "title", "year"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.check(self.entry.replace(field + "=", "other="))
        for value in ("{ { } }", '""'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "venue"):
                self.check(self.entry.replace('series # " Letters"', value))
        for venue in "booktitle journal howpublished eprint archiveprefix school institution publisher techreport note".split():
            with self.subTest(venue=venue):
                self.check(self.entry.replace("journal=", venue + "="))

    def test_placeholder_and_malformed_input(self):
        for word in ("toDo", "TBD", "placeholder"):
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, "placeholder"):
                self.check(self.entry[:-1] + ',note="Fix ' + word + ' later"}')
        self.check(self.entry.replace("Writer", "Todoson"))
        for broken in (self.entry[:-2], "@string{missing}", "@misc{a,title=unknown}", "@misc{a,title={x} title={y}}"):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                self.check(self.entry + broken.replace("sample,", "other,"))

    def test_no_bib_for_legacy_prepared_paper(self):
        fixture = legacy.PreparedTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        verified = validate_prepared(fixture.path, fixture.ws / "inputs")
        self.assertIn(r"\newcommand{\VDValue}{2.50}", verified["metrics_tex"])
        self.assertEqual(verified["metrics"][0]["raw"], 2.5)


class GalleryTests(unittest.TestCase):
    def test_real_bilingual_gallery(self):
        case = bilingual.CompilePaperTests()
        case.setUpClass()
        self.addCleanup(case.doClassCleanups)
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.spec["media_previews"][0].update(figure_id="fig-pair", caption="Two intervals", source_artifacts=["obs"])
        with (case.ms / "refs.bib").open("a") as bib:
            bib.write("\n@misc{extra,note={Uncited}}\n")
        res = case.invoke()
        self.assertEqual(res.returncode, 0, res.stderr)
        provenance = json.loads((case.out / "prepared_provenance.json").read_text())
        self.assertEqual(provenance["bib_entry_count"], 2)
        self.assertEqual(provenance["cited_keys"], ["sample"])
        self.assertEqual(provenance["orphan_bib_keys"], ["extra"])
        self.assertEqual(provenance["metrics"][0]["formatted"], "40.000")
        self.assertEqual(provenance["metrics"][0]["raw"], 4)
        calc = provenance["derived_metrics"][0]
        self.assertEqual((calc["value"], calc["formatted"]), (50, "50.00"))
        self.assertEqual(calc["operands"], {"VDBefore": 4, "VDAfter": 2})
        figure = provenance["media_previews"][0]
        sha = hashlib.sha256(case.blob.read_bytes()).hexdigest()
        self.assertEqual(figure["source_artifact_sha256"], {"obs": sha})
        claim = provenance["claims"][0]
        self.assertEqual((claim["type"], claim["statement"]), ("P1", "Duration decreased."))
        self.assertEqual([e["id"] for e in provenance["editions"]], ["en", "ko"])
        for edition in provenance["editions"]:
            self.assertEqual((edition["body_pages"], edition["total_pages"], edition["max_overfull_pt"]), (1, 1, 0))
        gallery = (case.out / "visual_gallery.html").read_text()
        for value in ("fig-pair", "Two intervals", sha, claim["statement"], claim["evidence"][0]["ref"],
                      calc["formula"], calc["formatted"], "40.000", "analytic", "extra", "sample", r"\VDBefore",
                      "pages/en/page-01.png", "pages/ko/page-01.png", 'id="page"', 'id="lightbox"',
                      'type="search"', f'{figure["width"]} × {figure["height"]} px'):
            self.assertIn(value, gallery)
        self.assertNotRegex(gallery, r'''(?:src|href)=["'](?:https?:)?//''')
        self.assertNotIn(str(case.root), gallery + json.dumps(provenance))
