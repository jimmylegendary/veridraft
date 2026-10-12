"""Prepared authoring verifies current inputs, real git blobs and numeric selectors."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from veridraft.core.prepared import validate_prepared
from veridraft.adapters.engine_prepared_latex import PreparedLatexEngineAdapter


class PreparedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        for args in [
            ["init", "-q"],
            ["config", "user.name", "Fixture"],
            ["config", "user.email", "fixture@example.invalid"],
        ]:
            subprocess.run(
                ["git", "-C", str(self.repo), *args], check=True, capture_output=True
            )
        (self.repo / "result.json").write_text('{"value": 2.5}\n')
        subprocess.run(["git", "-C", str(self.repo), "add", "result.json"], check=True)
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-qm", "fixture"], check=True
        )
        self.commit = subprocess.check_output(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True
        ).strip()
        self.ws = self.root / "workspace"
        (self.ws / "inputs").mkdir(parents=True)
        for name in [
            "idea.md",
            "experimental_log.md",
            "template.tex",
            "conference_guidelines.md",
        ]:
            (self.ws / "inputs" / name).write_text("Owned input\n")
        self.source = self.root / "manuscript"
        self.source.mkdir()
        (self.source / "paper.tex").write_text(
            r"\documentclass{article}\begin{document}AI-assisted draft. Value: \VDValue.\input{metrics.tex}\end{document}"
        )
        self.envelope = {
            "schema": "assembled-evidence@1",
            "claim_ids": ["c1"],
            "claims": [
                {
                    "claim_id": "c1",
                    "evidence": [
                        {"kind": "source_artifact", "ref": f"result.json@{self.commit}"}
                    ],
                }
            ],
            "results": [
                {"result_id": "r1", "metrics": [{"name": "value", "value": 2.5}]}
            ],
            "input_sha256": {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.ws / "inputs").iterdir()
            },
        }
        (self.ws / "inputs" / "evidence_manifest.json").write_text(
            json.dumps(self.envelope)
        )
        self.manifest = {
            "schema": "prepared-paper@1",
            "paper": "paper.tex",
            "assets": [],
            "claim_ids": ["c1"],
            "input_sha256": self.envelope["input_sha256"],
            "files_sha256": {
                "paper.tex": hashlib.sha256(
                    (self.source / "paper.tex").read_bytes()
                ).hexdigest()
            },
            "artifacts": [
                {
                    "id": "data",
                    "repo": str(self.repo),
                    "path": "result.json",
                    "commit": self.commit,
                    "sha256": hashlib.sha256(
                        (self.repo / "result.json").read_bytes()
                    ).hexdigest(),
                }
            ],
            "claim_bindings": {"c1": ["data"]},
            "metrics": [
                {
                    "result_id": "r1",
                    "name": "value",
                    "artifact": "data",
                    "pointer": "/value",
                    "macro": "VDValue",
                    "digits": 2,
                }
            ],
            "metrics_tex": "metrics.tex",
            "ai_assisted": True,
        }
        self.path = self.source / "manifest.json"
        self.save()

    def tearDown(self):
        self.temp.cleanup()

    def save(self):
        self.path.write_text(json.dumps(self.manifest))

    def test_valid_git_commit_and_numeric_value_generate_exact_metric_macro(self):
        result = validate_prepared(self.path, self.ws / "inputs")
        self.assertIn(r"\newcommand{\VDValue}{2.50}", result["metrics_tex"])

    def test_stale_assembled_inputs_are_rejected(self):
        (self.ws / "inputs" / "idea.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "input"):
            validate_prepared(self.path, self.ws / "inputs")

    def test_wrong_git_blob_hash_is_rejected_even_if_path_exists(self):
        self.manifest["artifacts"][0]["sha256"] = "0" * 64
        self.save()
        with self.assertRaisesRegex(ValueError, "artifact"):
            validate_prepared(self.path, self.ws / "inputs")

    def test_result_value_must_match_the_commit_bound_json_pointer(self):
        self.envelope["results"][0]["metrics"][0]["value"] = 9
        (self.ws / "inputs" / "evidence_manifest.json").write_text(
            json.dumps(self.envelope)
        )
        with self.assertRaisesRegex(ValueError, "metric"):
            validate_prepared(self.path, self.ws / "inputs")

    def test_unbound_claim_and_source_ref_are_rejected(self):
        self.manifest["claim_ids"] = ["c2"]
        self.save()
        with self.assertRaisesRegex(ValueError, "claim"):
            validate_prepared(self.path, self.ws / "inputs")
        self.manifest["claim_ids"] = ["c1"]
        self.manifest["artifacts"][0]["commit"] = "0" * 40
        self.save()
        with self.assertRaises(ValueError):
            validate_prepared(self.path, self.ws / "inputs")

    def test_unlisted_input_and_path_traversal_are_rejected(self):
        (self.source / "paper.tex").write_text(
            r"\documentclass{article}\begin{document}\input{/etc/passwd}\end{document}"
        )
        self.manifest["files_sha256"]["paper.tex"] = hashlib.sha256(
            (self.source / "paper.tex").read_bytes()
        ).hexdigest()
        self.save()
        with self.assertRaisesRegex(ValueError, "input|asset|disclosure"):
            validate_prepared(self.path, self.ws / "inputs")
        self.manifest["assets"] = ["../outside.tex"]
        self.save()
        with self.assertRaises(ValueError):
            validate_prepared(self.path, self.ws / "inputs")

    def test_harness_checks_the_evidence_envelope_against_its_current_ledger(self):
        from veridraft.config import HarnessConfig
        from veridraft.core.harness import Harness

        cfg = HarnessConfig(data_dir=str(self.root / "harness"))
        cfg.adapters["writing_engine"] = {
            "id": "prepared-latex",
            "enabled": True,
            "config": {"manifest": str(self.path)},
        }
        bundle = {
            "bundle_id": "owned",
            "claims": [
                {
                    "claim_id": "c1",
                    "type": "P1",
                    "boundary": "public",
                    "visibility": "team",
                    "statement": "Owned fixture",
                    "result_refs": ["r1"],
                    "evidence": [
                        {
                            "id": "e1",
                            "kind": "source_artifact",
                            "ref": f"result.json@{self.commit}",
                        }
                    ],
                }
            ],
            "results": self.envelope["results"],
        }
        source = self.root / "bundle.json"
        source.write_text(json.dumps(bundle))
        harness = Harness(cfg)
        try:
            harness.import_bundle(str(source))
            harness.run_gate("owned")
            assembled = harness.assemble_inputs(
                "owned", str(self.source / "paper.tex"), str(self.source / "paper.tex")
            )
            envelope = Path(assembled["inputs_dir"]) / "evidence_manifest.json"
            altered = json.loads(envelope.read_text())
            altered["results"][0]["metrics"][0]["value"] = 999
            envelope.write_text(json.dumps(altered))
            with self.assertRaisesRegex(RuntimeError, "evidence envelope"):
                harness.draft("owned")
        finally:
            harness.close()

    @unittest.skipUnless(shutil.which("pdflatex"), "real TeX compiler required")
    def test_real_pdf_and_hash_provenance_are_produced_without_a_fallback(self):
        (self.source / "paper.tex").write_text(
            r"\documentclass{article}\input{metrics.tex}\begin{document}AI-assisted draft. Value: \VDValue.\end{document}"
        )
        self.manifest["files_sha256"]["paper.tex"] = hashlib.sha256(
            (self.source / "paper.tex").read_bytes()
        ).hexdigest()
        self.save()
        engine = PreparedLatexEngineAdapter({"manifest": str(self.path)})
        output = engine.draft(str(self.ws))
        self.assertTrue(Path(output.paper_pdf_path).read_bytes().startswith(b"%PDF"))
        self.assertEqual(output.provenance["claim_ids"], ["c1"])
        self.assertTrue(output.provenance["pdf_sha256"])

    @unittest.skipUnless(shutil.which("pdflatex"), "real TeX compiler required")
    def test_old_unlisted_style_file_cannot_enter_a_new_prepared_build(self):
        final = self.ws / "final"
        final.mkdir()
        (final / "unlisted.sty").write_text(
            r"\ProvidesPackage{unlisted}\AtBeginDocument{UNVERIFIED CONTENT}"
        )
        (self.source / "paper.tex").write_text(
            r"\documentclass{article}\usepackage{unlisted}\input{metrics.tex}\begin{document}AI-assisted draft. \VDValue.\end{document}"
        )
        self.manifest["files_sha256"]["paper.tex"] = hashlib.sha256(
            (self.source / "paper.tex").read_bytes()
        ).hexdigest()
        self.save()
        with self.assertRaisesRegex(RuntimeError, "compile failed"):
            PreparedLatexEngineAdapter({"manifest": str(self.path)}).draft(str(self.ws))


if __name__ == "__main__":
    unittest.main()
