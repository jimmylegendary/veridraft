import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from veridraft.core.paper_qa import authored_text, derived_value, disclosure, usage


class CompilePaperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chart_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.chart_dir.cleanup)
        root = Path(cls.chart_dir.name)
        cls.chart = root / "chart.pdf"
        (root / "chart.tex").write_text(
            r"\documentclass{article}\usepackage[paperwidth=48mm,paperheight=19mm,margin=2mm]{geometry}"
            r"\pagestyle{empty}\setlength{\parindent}{0pt}\begin{document}"
            r"Before \rule{20mm}{2mm}\par After \rule{10mm}{2mm}\end{document}")
        for cmd in [["pdflatex", "-no-shell-escape", "-halt-on-error", "chart.tex"],
                    ["pdftoppm", "-r", "150", "-singlefile", "-png", "chart.pdf", "chart"]]:
            subprocess.run(cmd, cwd=root, check=True, capture_output=True, timeout=60)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        repo = self.root / "observations"
        repo.mkdir()
        self.blob = repo / "sample.json"
        self.blob.write_text('{"before": 4, "after": 2}')
        for cmd in [["init", "-q"], ["add", "sample.json"],
                    ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "commit", "-qm", "sample"]]:
            subprocess.run(["git", "-C", repo, *cmd], check=True, capture_output=True)
        self.ms = self.root / "manuscript"
        self.ms.mkdir()
        for ext in ("png", "pdf"):
            shutil.copyfile(self.chart.with_suffix("." + ext), self.ms / ("chart." + ext))
        (self.root / "guide.md").write_text("Use anonymous review.")
        (self.ms / "refs.bib").write_text(
            "@article{sample,author={A. Researcher},title={Sample},journal={Journal},year={2020}}")
        (self.ms / "note.tex").write_text("AI-assisted editing used Editor for grammar. "
                                         "The authors take responsibility for the paper.")
        self.body = (r"\section{Results}\label{sec:data} Before \VDBefore, after \VDAfter. "
                     r"Reduction \VDChange. See \cite{sample}.\par" "\n"
                     r"\includegraphics[width=4cm]{chart.pdf}\par" "\n" r"\input{note}")
        for key in ("en", "ko"):
            (self.ms / (key + ".tex")).write_text(
                r"\documentclass{article}" + (r"\usepackage{kotex}" if key == "ko" else "")
                + r"\usepackage{graphicx}\input{metrics}\begin{document}" + "\n"
                + ("실험 결과. " if key == "ko" else "") + self.body
                + "\n" + r"\bibliographystyle{plain}\bibliography{refs}\end{document}")
        self.spec = {
            "schema": "paper-spec@1", "bundle_id": "fixture", "title": "Anonymous study",
            "venue": "asplos", "target_audience": "public", "boundary": "public_safe",
            "ai_assisted": True, "manuscript_root": "manuscript", "paper": "en.tex",
            "renderer": "pdflatex", "bibtex": "refs.bib", "assets": ["note.tex"],
            "variants": [{"id": "ko", "renderer": "lualatex", "paper": "ko.tex"}],
            "media_previews": [{"pdf": "chart.pdf", "png": "chart.png", "title": "Duration"}],
            "metrics_tex": "metrics.tex", "template": "manuscript/en.tex", "guidelines": "guide.md",
            "double_blind": {"enabled": True, "max_total_pages": 2, "max_body_pages": 1,
                             "forbid_patterns": ["AmberNotebook"]},
            "layout_qa": {"render_pages_png": True, "emit_visual_gallery": True, "dpi": 45},
            "artifacts": [{"id": "obs", "repo": "observations", "path": "sample.json", "commit": "HEAD"}],
            "metrics": [{"name": n, "result_id": "r", "artifact": "obs", "pointer": "/" + n,
                         "macro": "VD" + n.title(), "scale": 10} for n in ("before", "after")],
            "derived_metrics": [{"macro": "VDChange", "op": "pct_reduction",
                                 "numerator": "VDBefore", "denominator": "VDAfter"}],
            "claims": [{"claim_id": "delta", "type": "P1", "claim_tier": "analytical_dse",
                        "statement": "Duration decreased.", "artifact_ids": ["obs"], "result_refs": ["r"]}],
        }
        self.out = self.root / "out"

    def invoke(self, *options, global_data=False):
        spec = self.root / "spec.json"
        spec.write_text(json.dumps(self.spec))
        cmd = ["compile-paper", str(spec), "--sync-out", str(self.out), *options]
        data = ["--data-dir", str(self.root / "data")]
        return subprocess.run([sys.executable, "-B", "-m", "veridraft", *(data + cmd if global_data else cmd + data)],
                              capture_output=True, text=True, timeout=200)

    def blocked(self, message, *options, status=1, global_data=False):
        res = self.invoke(*options, global_data=global_data)
        self.assertEqual(res.returncode, status, res.stderr)
        self.assertIn(message, res.stderr)
        self.assertFalse(self.out.exists())

    def test_public_bilingual_build(self):
        res = self.invoke()
        self.assertEqual(res.returncode, 0, res.stderr)
        provenance = json.loads((self.out / "prepared_provenance.json").read_text())
        self.assertEqual(provenance["sources"][0]["repo_name"], "observations")
        self.assertRegex(provenance["sources"][0]["commit"], r"^[a-f0-9]{40}$")
        self.assertEqual(provenance["claims"][0]["claim_tier"], "analytical_dse")
        metrics = (self.out / "metrics.tex").read_text()
        self.assertIn(r"\newcommand{\VDChange}{50.00}", metrics)
        self.assertIn(r"\newcommand{\VDBefore}{40.000}", metrics)
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()},
                         {"metrics.tex", "paper.pdf", "paper-ko.pdf", "pages/en/page-01.png",
                          "pages/ko/page-01.png", "media/chart.png", "prepared_provenance.json",
                          "media_manifest.json", "visual_gallery.html"})
        html = (self.out / "visual_gallery.html").read_text()
        for field in ("analytical_dse", "VDChange", "pages/en/page-01.png", "pages/ko/page-01.png", "media/chart.png"):
            self.assertIn(field, html)
        self.assertNotIn(str(self.root), html + json.dumps(provenance))
        for name in ("paper.pdf", "paper-ko.pdf"):
            txt = subprocess.check_output(["pdftotext", self.out / name, "-"], text=True)
            self.assertIn("Researcher", txt)
            self.assertIn("AI-assisted", txt)

    def test_undefined_citation(self):
        for p in ("en.tex", "ko.tex"):
            file = self.ms / p
            file.write_text(file.read_text().replace(r"\cite{sample}", r"\cite{missing}"))
        self.blocked("undefined")

    def test_invalid_macro(self):
        self.spec["metrics"][0]["macro"] = "VDStep2"
        self.blocked("macro")

    def test_variant_missing_metric(self):
        file = self.ms / "ko.tex"
        file.write_text(file.read_text().replace(r"\VDChange", "% " + r"\VDChange" + "\n"))
        self.blocked("usage differs")

    def test_blind_comment(self):
        with (self.ms / "refs.bib").open("a") as out:
            out.write("\n% AmberNotebook")
        self.blocked("double-blind")

    def test_pending(self):
        self.spec["claims"][0]["claim_tier"] = "pending_experiment"
        self.blocked("pending_experiment", "--submission-ready", status=2, global_data=True)

    def test_dirty_artifact(self):
        self.blob.write_text('{"before":3}')
        self.blocked("working tree")

    def test_overfull(self):
        with (self.ms / "note.tex").open("a") as out:
            out.write(r"\par\noindent\hbox to 1pt{Too wide}")
        self.blocked("Overfull")

    def test_nonpublic_boundary(self):
        self.spec["boundary"] = "internal"
        self.blocked("BOUNDARY", global_data=True)

    def test_variant_gallery_export_blind_scan(self):
        self.spec["media_previews"][0]["title"] = "AmberNotebook"
        self.blocked("double-blind")

    def test_rebuild_prunes_only_old_exports(self):
        self.spec["bibtex"] = None
        self.spec["assets"].append("refs.bib")
        first = self.invoke(global_data=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        (self.out / "notes.md").write_text("review notes")
        self.spec.update(variants=[], media_previews=[])
        self.spec["assets"].append("chart.pdf")
        self.spec["layout_qa"].update(render_pages_png=False, emit_visual_gallery=False)
        second = self.invoke()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual({p.name for p in self.out.rglob("*") if p.is_file()},
                         {"metrics.tex", "prepared_provenance.json", "paper.pdf", "notes.md"})

    def test_hidden_disclosure_blocked_in_rendered_pdf(self):
        note = self.ms / "note.tex"
        note.write_text(r"\iffalse " + note.read_text() + r"\fi")
        self.blocked("disclosure in paper.pdf")

    def test_page_limit(self):
        self.spec["double_blind"]["max_total_pages"] = 0
        self.blocked("max_total_pages")

    def test_confidential_preview_title(self):
        self.spec["media_previews"][0]["title"] = "Synthetic Meteor series"
        self.blocked("publish blocked: BOUNDARY")

    def test_png_metadata_rescanned_after_publish(self):
        import zlib

        png = self.ms / "chart.png"
        data = png.read_bytes()
        tag = b"tEXtCaption\x00Meteor"
        chunk = (len(tag) - 4).to_bytes(4, "big") + tag + zlib.crc32(tag).to_bytes(4, "big")
        png.write_bytes(data[:-12] + chunk + data[-12:])
        self.blocked("confidential content in export")


class ManuscriptChecks(unittest.TestCase):
    def test_formulas(self):
        for op, expected in {"ratio": "2.00", "diff": "2.00", "abs_diff": "2.00", "sum": "6.00",
                             "product": "8.00", "pct_reduction": "50.00"}.items():
            binding = dict(macro="VDC", op=op, numerator="VDA", denominator="VDB")
            self.assertEqual(derived_value(binding, dict(VDA=4, VDB=2)), expected)
        for a, b, op in [(1, 0, "ratio"), (0, 1, "pct_reduction"), (1e300, 1e300, "product")]:
            with self.assertRaises(ValueError):
                derived_value(dict(binding, op=op), dict(VDA=a, VDB=b))
        with self.assertRaises(ValueError):
            derived_value(binding, {})

    def test_actual_body_uses(self):
        data = {"en.tex": br"\begin{document}\input{body}\end{document}",
                "body.tex": (br"\newcommand{\unused}{\emph{\VDHidden}}\input{metrics}\VDA "
                             br"\citep*[see][p. 9]{a,b}\label{x}\% \VDB % \VDIgnored")}
        self.assertEqual(usage(authored_text("en.tex", data, "metrics.tex")), ({"VDA", "VDB"}, {"a", "b"}, {"x"}))
        data["body.tex"] = br"\input{body}"
        with self.assertRaisesRegex(ValueError, "cyclic"):
            authored_text("en.tex", data, "metrics.tex")

    def test_placeholder_is_blocked(self):
        with self.assertRaisesRegex(ValueError, "disclosure"):
            disclosure("AI-assisted. TODO", "fixture")
