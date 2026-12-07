"""Isolated multi-edition TeX builds and offline visual review artifacts."""

from collections import Counter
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
    body, total = check_pdf(pdf, manifest)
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
        if not rendered or (total is not None and len(rendered) != total):
            raise RuntimeError("pdftoppm page count mismatch")
        total = len(rendered)
        for i, page in enumerate(rendered, 1):
            target = directory / f"page-{i:02}.png"
            shutil.copyfile(page, target)
            pages.append(target.relative_to(final).as_posix())
    return {"id": edition_id, "pdf": pdf.name, "page_count": total, "body_pages": body,
            "total_pages": total, "max_overfull_pt": max((b["pt"] for b in boxes), default=0.0),
            "pages": pages, "overfull": boxes}


def media_records(manifest, verified):
    records = []
    names = set()
    for item in manifest.get("media_previews", []):
        pdf, png = (verified["files"][item[k]] for k in ("pdf", "png"))
        name = "media/" + Path(item["png"]).name
        if name in names:
            raise ValueError("duplicate preview filename")
        names.add(name)
        refs = item.get("source_artifacts", [])
        if not isinstance(refs, list) or any(not isinstance(k, str) or k not in verified["artifact_sha256"] for k in refs):
            raise ValueError("invalid preview source_artifacts")
        caption = item.get("caption", item.get("title"))
        records.append({
            "title": item.get("title", caption or item.get("id", Path(name).stem)), "figure_id": item.get("figure_id", item.get("id")),
            "caption": caption, "png": name, "pdf": item["pdf"],
            "pdf_sha256": digest(pdf), "png_sha256": digest(png),
            "width": int.from_bytes(png[16:20], "big"), "height": int.from_bytes(png[20:24], "big"),
            "source_artifacts": refs, "source_artifact_sha256": {k: verified["artifact_sha256"][k] for k in refs},
        })
    return records


def display(value):
    return html.escape(str(value)) if value is not None else "Unavailable"


def zoom_image(path, label):
    return (f'<button type="button" class="zoom" aria-label="Enlarge {display(label)}">'
            f'<img loading="lazy" src="{quote(path)}" alt="{display(label)}"></button>')


def review_table(title, headers, rows):
    filters = sorted({kind for kind, cells in rows if kind})
    options = ''.join(f'<option>{display(kind)}</option>' for kind in filters)
    body = []
    for kind, cells in rows:
        values = ''.join(f'<td>{display(cell)}</td>' for cell in cells)
        body.append(f'<tr data-kind="{display(kind)}">{values}</tr>')
    headings = ''.join(f'<th scope="col">{display(cell)}</th>' for cell in headers)
    return (f'<section class="review"><h2>{title}</h2><div class="tools">'
            f'<label>Search <input type="search" aria-label="Search {title}"></label>'
            f'<label>Filter <select aria-label="Filter {title}"><option value="">All</option>{options}</select></label>'
            f'<output aria-live="polite">{len(rows)} rows</output></div><div class="scroll"><table>'
            f'<thead><tr>{headings}</tr></thead><tbody>{"".join(body)}</tbody></table></div></section>')


def page_viewer(editions):
    count = max(len(e["pages"]) for e in editions)
    if not count:
        return "<section><h2>Edition comparison</h2><p>No page previews rendered.</p></section>"
    options, thumbs, spreads = [], [], []
    for i in range(count):
        number = i + 1
        options.append(f'<option value="{i}">{number}</option>')
        columns = []
        thumbnail = None
        for edition in editions:
            label = f'{edition["id"]} · Page {number}'
            if i < len(edition["pages"]):
                path = edition["pages"][i]
                thumbnail = thumbnail or path
                content = zoom_image(path, label)
            else:
                content = '<p>No corresponding page</p>'
            columns.append(f'<figure><figcaption>{display(label)}</figcaption>{content}</figure>')
        thumbs.append(f'<button class="thumb" data-page="{i}" aria-label="Page {number}">'
                      f'<img src="{quote(thumbnail)}" loading="lazy" alt="">{number}</button>')
        hidden = " hidden" if i else ""
        spreads.append(f'<div class="spread"{hidden}>{"".join(columns)}</div>')
    return ('<section id="viewer"><h2>Edition comparison</h2><div class="tools">'
            '<button id="prev">Previous</button><label>Page <select id="page">'
            + ''.join(options) + '</select></label><button id="next">Next</button></div>'
            + '<div class="thumbs">' + ''.join(thumbs) + '</div>' + ''.join(spreads) + '</section>')


def gallery(final, report):
    editions, claims = report["editions"], report["claims"]
    blind = (f'Enabled · {report["blind_pattern_count"]} configured patterns'
             if report["double_blind_enabled"] else "Disabled")
    parts = ['<h1>Manuscript review</h1><section><h2>Build checks</h2><div class="cards">',
             '<article><h3>Evidence bindings</h3>Verified against Git</article>',
             f'<article><h3>Double-blind checks</h3>{blind}</article>']
    for e in editions:
        parts.append(f'<article><h3>{display(e["id"])}</h3>Body pages · {display(e["body_pages"])}<br>'
                     f'Total pages · {display(e["total_pages"])}<br>Maximum overfull · {display(e["max_overfull_pt"])} pt</article>')
    cited, orphan = report["cited_keys"], report["orphan_bib_keys"]
    bib = ('No bibliography supplied' if orphan is None else
           f'{report["bib_entry_count"]} entries · {len(orphan)} orphan<br>Orphan keys · {display(", ".join(orphan) or "None")}')
    parts.append(f'<article><h3>Bibliography</h3>{bib}<br>{len(cited)} cited'
                 f'<div class="vd-bib-scroll" style="max-height:170px;overflow-y:auto">'
                 f'{display(", ".join(cited) or "None")}</div></article>')
    parts.append('<article><h3>Claim tiers</h3>')
    for tier, count in Counter(c["claim_tier"] for c in claims).items():
        parts.append(f'<label>{display(tier)} · {count}/{len(claims)} '
                     f'<progress value="{count}" max="{len(claims)}"></progress></label>')
    parts.extend(['</article></div></section>', page_viewer(editions), '<section><h2>Figures</h2><div class="cards">'])
    for m in report["media_previews"]:
        label = m["caption"] or m["figure_id"] or m["png"]
        refs = '<br>'.join(f'{display(k)} · <code>{display(v)}</code>' for k, v in m["source_artifact_sha256"].items())
        parts.append(f'<figure>{zoom_image(m["png"], label)}<figcaption><b>{display(m["figure_id"])}</b> · '
                     f'{display(m["caption"])}<br>{m["width"]} × {m["height"]} px<br>Source SHA-256 · '
                     f'{refs or "Unavailable"}</figcaption></figure>')
    parts.append('</div></section>')
    rows = []
    sources = {s["id"]: s for s in report["sources"]}
    for b in report["metrics"]:
        s = sources[b["artifact"]]
        ref = f'{s["id"]} · {s["repo_name"]}/{s["path"]}@{s["commit"]}#{b["pointer"]}'
        rows.append(("Raw", ["\\" + b["macro"], b["name"], ref, b["raw"], b["formatted"]]))
    for b in report["derived_metrics"]:
        operands = ", ".join(f'{k} = {v}' for k, v in b["operands"].items())
        rows.append(("Derived", ["\\" + b["macro"], "Derived", b["formula"] + " · " + operands,
                                 b["value"], b["formatted"]]))
    parts.append(review_table("Numeric bindings", ["Macro", "Metric", "Source or formula", "Value", "Formatted"], rows))
    rows = [(c["claim_tier"], [c["claim_id"], c["type"], c["claim_tier"], c["statement"],
                               ", ".join(e["ref"] for e in c["evidence"])]) for c in claims]
    parts.append(review_table("Claim warrants", ["Claim", "Type", "Tier", "Statement", "Evidence references"], rows))
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    (final / "visual_gallery.html").write_text(template.replace("<!--review-->", "\n".join(parts)), encoding="utf-8")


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
        (final / "metrics.tex").write_text(verified["metrics_tex"])
        (final / "paper.tex").write_bytes(verified["files"][manifest["paper"]])
        provenance = {k: v for k, v in verified.items() if k not in {"files", "metrics_tex"}}
        media = media_records(manifest, verified)
        blind = manifest.get("double_blind", {})
        provenance.update(clean_compilation=True, editions=outputs, media_previews=media,
                          double_blind_enabled=bool(blind.get("enabled")),
                          blind_pattern_count=len(blind.get("forbid_patterns", [])),
                          pdf_sha256=digest((final / "paper.pdf").read_bytes()),
                          tex_sha256=digest((final / "paper.tex").read_bytes()))
        if manifest.get("layout_qa", {}).get("emit_visual_gallery"):
            for item, record in zip(manifest.get("media_previews", []), media):
                target = final / record["png"]
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(verified["files"][item["png"]])
            index = {"media": media, "editions": outputs, "claims": verified["claims"], "sources": verified["sources"]}
            (final / "media_manifest.json").write_text(json.dumps(index, indent=2, ensure_ascii=False))
            gallery(final, provenance)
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
