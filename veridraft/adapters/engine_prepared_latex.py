"""Compile a prepared, evidence-bound manuscript without spawning writing agents."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from ..core.models import EngineOutput
from ..core.prepared import digest, validate_prepared
from ..core.registry import register
from ..ports import AdapterCapabilities, HealthStatus, Maturity


@register(port="writing_engine", id="prepared-latex")
class PreparedLatexEngineAdapter:
    capabilities = AdapterCapabilities(
        port="writing_engine",
        id="prepared-latex",
        version="0.1.0",
        provides=("paper_tex", "paper_pdf", "provenance"),
        features=frozenset(
            {"prepared-manuscript", "git-evidence", "numeric-bindings", "real-latex"}
        ),
        requires_config=("manifest",),
        maturity=Maturity.EXPERIMENTAL,
    )

    def __init__(self, config=None):
        self.config = config or {}

    def health(self):
        path = self.config.get("manifest")
        renderer = self.config.get("renderer", "pdflatex")
        if (
            not path
            or not Path(path).is_file()
            or renderer not in {"pdflatex", "lualatex"}
            or not shutil.which(renderer)
        ):
            return HealthStatus.unhealthy(
                "prepared-latex needs a real compiler and manuscript manifest"
            )
        return HealthStatus.healthy(
            "prepared manuscript configured; evidence validated at draft"
        )

    def draft(self, workspace: str) -> EngineOutput:
        ws = Path(workspace)
        manifest_path = Path(self.config["manifest"])
        verified = validate_prepared(manifest_path, ws / "inputs")
        manifest = verified.pop("render_manifest", None)
        if manifest is not None:
            from ..core.paper_render import render_paper

            renderer = self.config.get("renderer", "pdflatex")
            provenance = render_paper(ws, manifest, verified, renderer)
            return EngineOutput(
                engine_adapter="prepared-latex", workspace_path=workspace,
                paper_tex_path=str(ws / "final" / "paper.tex"),
                paper_pdf_path=str(ws / "final" / "paper.pdf"),
                scores={"renderer": renderer}, provenance=provenance)

        final = ws / "final"
        final.mkdir(parents=True, exist_ok=True)
        if not final.resolve().is_relative_to(ws.resolve()):
            raise RuntimeError("prepared output is outside the owned workspace")
        # Direct engine calls do not read executable latexmkrc or enable shell escape.
        renderer = self.config.get("renderer", "pdflatex")
        if renderer not in {"pdflatex", "lualatex"} or not shutil.which(renderer):
            raise RuntimeError("real LaTeX compiler unavailable; no PDF fallback")
        # A previous draft's unlisted local packages/assets must not participate.
        # Build only the verified buffers in a fresh owned directory, then copy.
        with tempfile.TemporaryDirectory(prefix="prepared-", dir=ws) as temporary:
            build = Path(temporary)
            for name, data in verified["files"].items():
                target = build / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            target = build / verified["metrics_name"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(verified["metrics_tex"])
            for _ in range(3):
                proc = subprocess.run(
                    [
                        renderer,
                        "-no-shell-escape",
                        "-interaction=nonstopmode",
                        "-halt-on-error",
                        "paper.tex",
                    ],
                    cwd=build,
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if proc.returncode:
                    raise RuntimeError(
                        "prepared LaTeX compile failed: " + proc.stdout[-1800:]
                    )
            for path in build.rglob("*"):
                if not path.is_file():
                    continue
                destination = final / path.relative_to(build)
                if not destination.resolve().is_relative_to(final.resolve()):
                    raise RuntimeError("prepared output path escapes final directory")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(path.read_bytes())
        pdf = final / "paper.pdf"
        if not pdf.is_file() or not pdf.read_bytes().startswith(b"%PDF"):
            raise RuntimeError("prepared compiler did not produce a PDF")
        provenance = {
            k: v for k, v in verified.items() if k not in {"files", "metrics_tex"}
        }
        provenance.update(
            {
                "pdf_sha256": digest(pdf.read_bytes()),
                "tex_sha256": digest((final / "paper.tex").read_bytes()),
                "clean_compilation": True,
                "authoring": "externally prepared; not the automatic PaperOrchestra writing pipeline",
            }
        )
        (final / "prepared_provenance.json").write_text(
            json.dumps(provenance, indent=2, sort_keys=True) + "\n"
        )
        return EngineOutput(
            engine_adapter="prepared-latex",
            workspace_path=workspace,
            paper_tex_path=str(final / "paper.tex"),
            paper_pdf_path=str(pdf),
            scores={"renderer": renderer},
            provenance=provenance,
        )
