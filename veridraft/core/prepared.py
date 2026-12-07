"""Mechanical validation for an explicitly prepared repo-based manuscript.

This verifies provenance and numeric bindings, not semantic entailment or novelty.
TeX authors are trusted; the denylist is a guardrail, not a full TeX sandbox.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import subprocess


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_file(root: Path, name: str) -> Path:
    p = Path(name)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise ValueError(f"unsafe asset path: {name}")
    resolved = (root / p).resolve()
    if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
        raise ValueError(f"missing/outside asset: {name}")
    return resolved


def pointer(document, selector: str):
    if selector == "":
        return document
    if not selector.startswith("/"):
        raise ValueError("metric pointer must be JSON Pointer")
    for segment in selector[1:].split("/"):
        if re.search(r"~(?![01])", segment):
            raise ValueError("invalid JSON Pointer escape")
        if isinstance(document, list) and not re.fullmatch(r"0|[1-9][0-9]*", segment):
            raise ValueError("invalid JSON Pointer array index")
        segment = segment.replace("~1", "/").replace("~0", "~")
        document = (
            document[int(segment)] if isinstance(document, list) else document[segment]
        )
    return document


def numeric(value) -> float:
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric metric")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("metric must be finite")
    return result


def validate_prepared(manifest_path: Path, inputs: Path) -> dict:
    m = json.loads(manifest_path.read_text())
    e = json.loads((inputs / "evidence_manifest.json").read_text())
    if (
        m.get("schema") not in {"prepared-paper@1", "prepared-paper@2"}
        or e.get("schema") != "assembled-evidence@1"
    ):
        raise ValueError("prepared/assembled schema differs")
    if set(m["claim_ids"]) != set(e["claim_ids"]) or not e["claim_ids"]:
        raise ValueError("prepared claim set differs from assembled claims")
    if m["input_sha256"] != e["input_sha256"]:
        raise ValueError("assembled input hashes differ")
    for name, expected in e["input_sha256"].items():
        if digest(safe_file(inputs, name).read_bytes()) != expected:
            raise ValueError(f"assembled input changed: {name}")

    root = manifest_path.parent
    names = [m["paper"], *m.get("assets", [])]
    if m["schema"] == "prepared-paper@1" and m["paper"] != "paper.tex":
        raise ValueError("prepared paper entry must be paper.tex")
    if len(set(names)) != len(names) or set(m["files_sha256"]) != set(names):
        raise ValueError("prepared file allowlist differs")
    metrics_name = m.get("metrics_tex", "metrics.tex")
    if (
        metrics_name in names
        or Path(metrics_name).is_absolute()
        or ".." in Path(metrics_name).parts
    ):
        raise ValueError("generated metrics asset must be reserved")
    files = {}
    for name in names:
        p = safe_file(root, name)
        data = p.read_bytes()
        if digest(data) != m["files_sha256"][name]:
            raise ValueError(f"prepared asset changed: {name}")
        files[name] = data
    if m["schema"] == "prepared-paper@2":
        from .paper_qa import png_metadata

        if metrics_name != Path(metrics_name).as_posix() or Path(metrics_name).suffix != ".tex":
            raise ValueError("invalid generated metrics filename")
        if any(Path(name).suffix in {".aux", ".bbl", ".blg", ".log"} for name in names):
            raise ValueError("prepared assets include compiler intermediates")
        entries = [m["paper"], *(v["paper"] for v in m.get("variants", []))]
        if any(Path(entry).suffix != ".tex" or entry not in files for entry in entries):
            raise ValueError("invalid manuscript entry")
        if m.get("bibtex") and (m["bibtex"] not in files or Path(m["bibtex"]).suffix != ".bib"):
            raise ValueError("invalid bibliography")
        for item in m.get("media_previews", []):
            pdf, png = item["pdf"], item["png"]
            if (Path(pdf).suffix != ".pdf" or Path(png).suffix != ".png"
                    or not files[pdf].startswith(b"%PDF-")):
                raise ValueError("media preview requires PDF and PNG")
            png_metadata(files[png])
    allowed = set(names) | {metrics_name}
    for name, data in files.items():
        if Path(name).suffix != ".tex":
            continue
        text = data.decode("utf-8")
        if m["schema"] == "prepared-paper@2":
            text = re.sub(r"(?<!\\)%[^\n]*", "", text)
        if re.search(
            r"\\(?:write|openin|openout|read|directlua|catcode|csname|newread|immediate)\b",
            text,
        ):
            raise ValueError("unsafe TeX primitive in prepared source")
        if re.search(
            r"\\(?:newcommand|renewcommand|providecommand|def|let)\*?\s*\{?\\VD[A-Za-z]+",
            text,
        ):
            raise ValueError("prepared source overrides generated metric macro")
        matches = list(re.finditer(r"\\(?:input|include)\s*\{([^}]+)\}", text))
        if len(matches) != len(re.findall(r"\\(?:input|include)\b", text)):
            raise ValueError("dynamic TeX input is not allowed")
        for match in matches:
            target = match[1]
            if target not in allowed and target + ".tex" not in allowed:
                raise ValueError(f"unlisted TeX input: {target}")
        if m["schema"] == "prepared-paper@2":
            for group in re.findall(r"\\bibliography\s*\{([^}]+)\}", text):
                for entry in group.split(","):
                    bib = entry.strip().removesuffix(".bib") + ".bib"
                    if bib not in allowed:
                        raise ValueError(f"unlisted bibliography: {bib}")
        for target in re.findall(r"\\includegraphics(?:\[[^]]*\])?\{([^}]+)\}", text):
            if target not in allowed:
                raise ValueError(f"unlisted graphic asset: {target}")
    if m["schema"] == "prepared-paper@1" and m.get("ai_assisted") and "AI-assisted" not in files[m["paper"]].decode("utf-8"):
        raise ValueError("prepared AI-assisted draft lacks disclosure")

    blobs = {}
    sources = {}
    for artifact in m["artifacts"]:
        name, commit = artifact["path"], artifact["commit"]
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or not re.fullmatch(r"[0-9a-f]{40}", commit)
        ):
            raise ValueError(
                "artifact must name a relative path at an exact git commit"
            )
        proc = subprocess.run(
            ["git", "-C", artifact["repo"], "--no-optional-locks", "show", f"{commit}:{name}"],
            capture_output=True,
            timeout=30,
        )
        if proc.returncode or digest(proc.stdout) != artifact["sha256"]:
            raise ValueError(f"artifact git blob/hash differs: {artifact['id']}")
        if artifact["id"] in blobs:
            raise ValueError("duplicate artifact identity")
        blobs[artifact["id"]] = proc.stdout
        sources[artifact["id"]] = f"{name}@{commit}"
    claims = {c["claim_id"]: c for c in e["claims"]}
    if set(m["claim_bindings"]) != set(e["claim_ids"]):
        raise ValueError("claim evidence bindings are incomplete")
    for cid, ids in m["claim_bindings"].items():
        refs = {
            v["ref"] for v in claims[cid]["evidence"] if v["kind"] == "source_artifact"
        }
        if not ids or any(sources.get(i) not in refs for i in ids):
            raise ValueError(f"claim source binding differs: {cid}")

    metrics = {
        (r["result_id"], v["name"]): v["value"]
        for r in e["results"]
        for v in r.get("metrics", [])
    }
    lines, macros = [], set()
    raw = {}
    metric_rows = []
    for binding in m["metrics"]:
        macro = binding["macro"]
        if not re.fullmatch(r"VD[A-Za-z]+", macro) or macro in macros:
            raise ValueError("invalid/duplicate metric macro")
        macros.add(macro)
        source_value = pointer(json.loads(blobs[binding["artifact"]]), binding["pointer"])
        actual = numeric(source_value)
        raw[macro] = actual
        expected = numeric(metrics[binding["result_id"], binding["name"]])
        if actual != expected:
            raise ValueError(f"metric result/source mismatch: {macro}")
        scale, digits = numeric(binding.get("scale", 1)), binding.get("digits", 3)
        if not isinstance(digits, int) or not 0 <= digits <= 12:
            raise ValueError("metric precision out of bounds")
        formatted = f"{actual * scale:.{digits}f}"
        if not math.isfinite(actual * scale):
            raise ValueError("scaled metric is not finite")
        row = {k: binding[k] for k in ("macro", "name", "artifact", "pointer", "result_id", "scale", "digits", "unit") if k in binding}
        metric_rows.append(dict(row, raw=source_value, formatted=formatted))
        lines.append(f"\\newcommand{{\\{macro}}}{{{formatted}}}")
    if not lines:
        raise ValueError("prepared paper needs numeric result bindings")
    from .paper_qa import authored_text, bibliography_qa, check_sources, derived_display, derived_number, usage

    extra = {}
    derived_rows = []
    if m["schema"] == "prepared-paper@2":
        extra["render_manifest"] = m
        extra.update(check_sources(m, files))
        for binding in m.get("derived_metrics", []):
            macro = binding["macro"]
            if not re.fullmatch(r"VD[A-Za-z]+", macro) or macro in macros:
                raise ValueError("invalid/duplicate derived metric macro")
            macros.add(macro)
            value = derived_number(binding, raw)
            formatted = derived_display(binding, value)
            op, left, right = (binding[k] for k in ("op", "numerator", "denominator"))
            scale = binding.get("scale", 1)
            row = {k: binding[k] for k in ("macro", "op", "numerator", "denominator", "scale", "digits") if k in binding}
            derived_rows.append(dict(row, formula=f"{op}({left}, {right}) × {scale}",
                                     operands={left: raw[left], right: raw[right]},
                                     value=value, formatted=formatted))
            lines.append(f"\\newcommand{{\\{macro}}}{{{formatted}}}")
    elif any(Path(name).suffix.lower() == ".bib" for name in files):
        cited = usage(authored_text(m["paper"], files, metrics_name))[1]
        extra.update(bibliography_qa(files, cited, m.get("layout_qa", {})))
    sources_public = [{"id": a["id"], "repo_name": Path(a["repo"]).name,
                       "path": a["path"], "commit": a["commit"], "sha256": a["sha256"]}
                      for a in m["artifacts"]]
    return {
        **extra,
        "metrics": metric_rows, "derived_metrics": derived_rows, "sources": sources_public,
        "claims": [{k: c.get(k) for k in ("claim_id", "claim_tier", "type", "statement", "evidence")}
                   for c in e["claims"]],
        "files": files,
        "metrics_name": metrics_name,
        "metrics_tex": "\n".join(lines) + "\n",
        "claim_ids": sorted(e["claim_ids"]),
        "manifest_sha256": digest(manifest_path.read_bytes()),
        "artifact_sha256": {a["id"]: a["sha256"] for a in m["artifacts"]},
    }
