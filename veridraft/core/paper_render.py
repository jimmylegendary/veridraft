"""Isolated multi-edition TeX builds and offline visual review artifacts."""

import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import quote

from .paper_qa import blind_scan, check_log, check_pdf
from .prepared import digest


def command(argv, cwd):
    run = subprocess.run(argv, cwd=cwd, capture_output=True, timeout=180)
    if run.returncode:
        message = (run.stdout + run.stderr).decode(errors="replace")[-1500:]
        raise RuntimeError(f"{argv[0]} failed: {message}")


def edition(build, final, edition_id, entry, renderer, manifest, verified):
    if renderer not in {"pdflatex", "lualatex"}:
        raise ValueError("unsupported renderer")
    for name, data in verified["files"].items():
        target = build / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    target = build / verified["metrics_name"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(verified["metrics_tex"])
    stem = Path(entry).stem
    if any((build / (stem + ext)).exists() for ext in (".pdf", ".log", ".aux", ".bbl", ".blg")):
        raise ValueError("asset collides with compiler output")
    compile_cmd = [renderer, "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "./" + entry]
    command(compile_cmd, build)
    if manifest.get("bibtex") or (any(p.endswith(".bib") for p in verified["files"])
                                   and any(r"\bibdata{" in aux.read_text(errors="replace")
                                           for aux in build.rglob("*.aux"))):
        command(["bibtex", stem], build)
    command(compile_cmd, build)
    command(compile_cmd, build)
    qa = manifest.get("layout_qa", {})
    boxes = check_log((build / (stem + ".log")).read_text(errors="replace"), qa.get("max_overfull_pt", 2.0))
    pdf = final / ("paper.pdf" if edition_id == "en" else f"paper-{edition_id}.pdf")
    shutil.copyfile(build / (stem + ".pdf"), pdf)
    count = check_pdf(pdf, manifest)
    pages = []
    if qa.get("render_pages_png"):
        if not shutil.which("pdftoppm"):
            raise RuntimeError("pdftoppm required for page PNGs")
        dpi = qa.get("dpi", 150)
        if type(dpi) is not int or dpi <= 0:
            raise ValueError("expected positive integer dpi")
        directory = final / "pages" / edition_id
        directory.mkdir(parents=True)
        command(["pdftoppm", "-png", "-r", str(dpi), str(pdf), "render"], build)
        rendered = sorted(build.glob("render-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        if len(rendered) != count:
            raise RuntimeError("pdftoppm page count mismatch")
        for i, page in enumerate(rendered, 1):
            target = directory / f"page-{i:02}.png"
            shutil.copyfile(page, target)
            pages.append(target.relative_to(final).as_posix())
    return {"id": edition_id, "pdf": pdf.name, "page_count": count, "pages": pages, "overfull": boxes}


def gallery(final, manifest, verified, editions):
    media = []
    for item in manifest.get("media_previews", []):
        pdf, png = (verified["files"][item[k]] for k in ("pdf", "png"))
        if not pdf.startswith(b"%PDF-") or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("media preview requires a PDF and PNG pair")
        name = "media/" + Path(item["png"]).name
        if any(m["png"] == name for m in media):
            raise ValueError("duplicate preview filename")
        (final / name).parent.mkdir(exist_ok=True)
        (final / name).write_bytes(png)
        media.append({"title": item.get("title", item.get("id", Path(name).stem)), "png": name,
                      "pdf": item["pdf"], "pdf_sha256": digest(pdf), "png_sha256": digest(png)})
    index = {"media": media, "editions": editions, "claims": verified["claims"],
             "sources": verified["sources"]}
    (final / "media_manifest.json").write_text(json.dumps(index, indent=2, ensure_ascii=False))
    esc = html.escape
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8"><title>Visual review</title>',
             '<style>body{font:1rem system-ui;margin:2rem}img{width:100%;height:auto}figure{margin:.4rem}'
             'td,th{padding:.4rem;text-align:left}table{border-collapse:collapse;width:100%}'
             '.tier{background:#e6edf4;padding:.2rem .5rem}</style><h1>Visual review</h1><h2>Claims</h2>']
    for c in verified["claims"]:
        parts.append(f'<p>{esc(c["claim_id"])} <span class="tier">{esc(c["claim_tier"])}</span></p>')
    parts.append('<h2>Numeric bindings</h2><table><tr><th>Macro</th><th>Source or formula</th></tr>')
    sources = {s["id"]: s for s in verified["sources"]}
    for binding in verified["metrics"]:
        source = sources[binding["artifact"]]
        desc = f'{source["repo_name"]}/{source["path"]}@{source["commit"]}#{binding["pointer"]}'
        parts.append(f'<tr><td>{esc(binding["macro"])}</td><td>{esc(desc)}</td></tr>')
    for b in verified["derived_metrics"]:
        desc = f'{b["op"]}({b["numerator"]}, {b["denominator"]}) × {b.get("scale", 1)}'
        parts.append(f'<tr><td>{esc(b["macro"])}</td><td>{esc(desc)}</td></tr>')
    parts.append("</table><h2>Figures</h2>")
    for m in media:
        title = esc(m["title"])
        parts.append(f'<figure><img src="{quote(m["png"])}" alt="{title}"><figcaption>{title}</figcaption></figure>')
    parts.append("<h2>Pages</h2><table><tr>")
    parts.extend(f'<th>{esc(e["id"])}</th>' for e in editions)
    parts.append("</tr>")
    for i in range(max(len(e["pages"]) for e in editions)):
        parts.append("<tr>")
        for e in editions:
            img = f'<img src="{quote(e["pages"][i])}" alt="Page {i + 1}">' if i < len(e["pages"]) else ""
            parts.append(f"<td>{img}</td>")
        parts.append("</tr>")
    (final / "visual_gallery.html").write_text("\n".join(parts) + "</table></html>")


def render_paper(ws, manifest, verified, renderer):
    editions = [{"id": "en", "paper": manifest["paper"], "renderer": renderer},
                *manifest.get("variants", [])]
    with tempfile.TemporaryDirectory(dir=ws) as tmp:
        final = Path(tmp) / "final"
        final.mkdir()
        outputs, ids = [], set()
        for version in editions:
            key = version["id"]
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]*", key) or key in ids:
                raise ValueError("invalid or duplicate edition id")
            ids.add(key)
            with tempfile.TemporaryDirectory(dir=tmp) as isolated:
                outputs.append(edition(Path(isolated), final, key, version["paper"],
                                       version.get("renderer", renderer), manifest, verified))
        if manifest.get("layout_qa", {}).get("emit_visual_gallery"):
            gallery(final, manifest, verified, outputs)
        (final / "metrics.tex").write_text(verified["metrics_tex"])
        (final / "paper.tex").write_bytes(verified["files"][manifest["paper"]])
        provenance = {k: v for k, v in verified.items() if k not in {"files", "metrics_tex"}}
        provenance.update(clean_compilation=True, editions=outputs,
                          pdf_sha256=digest((final / "paper.pdf").read_bytes()),
                          tex_sha256=digest((final / "paper.tex").read_bytes()))
        provenance["export_sha256"] = {
            p.relative_to(final).as_posix(): digest(p.read_bytes())
            for p in final.rglob("*") if p.is_file() and p != final / "paper.tex"
        }
        (final / "prepared_provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False))
        for path in final.iterdir():
            if path.suffix in {".json", ".html"}:
                blind_scan(path.read_text(), manifest.get("double_blind", {}), path.name)
        dest = ws / "final"
        if dest.is_symlink():
            raise ValueError("invalid final directory")
        if dest.exists():
            dest.rename(Path(tmp) / "previous")
        try:
            final.rename(dest)
        except OSError:
            if (Path(tmp) / "previous").exists():
                (Path(tmp) / "previous").rename(dest)
            raise
        return provenance
