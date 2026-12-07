"""Project a paper specification onto the evidence ledger and prepared engine."""

from collections import defaultdict
from contextlib import contextmanager
import fcntl
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .confidentiality import Ruleset
from .harness import Harness
from .paper_qa import blind_scan, pdf_text
from .prepared import digest, numeric, pointer, safe_file


class PendingExperiment(ValueError):
    pass


def project_evidence(spec, parent):
    artifacts, docs, refs = [], {}, {}
    heads = {}
    for source in spec["artifacts"]:
        repo = (parent / source["repo"]).resolve()
        name, key, commit = source["path"], source["id"], source["commit"]
        if key in refs or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("duplicate artifact or invalid Git path")
        git = ["git", "-C", repo, "--no-optional-locks"]
        at_head = commit == "HEAD"
        if at_head:
            if repo not in heads:
                heads[repo] = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
            commit = heads[repo]
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("expected HEAD or exact commit SHA")
        blob = subprocess.check_output([*git, "show", f"{commit}:{name}"])
        sha = digest(blob)
        if at_head and safe_file(repo, name).read_bytes() != blob:
            raise ValueError(f"working tree differs from HEAD: {name}")
        if source.get("sha256", sha) != sha:
            raise ValueError(f"artifact hash differs: {key}")
        artifacts.append(dict(id=key, repo=str(repo), path=name, commit=commit, sha256=sha))
        refs[key] = f"{name}@{commit}"
        docs[key] = blob
    results = defaultdict(list)
    bindings = set()
    for m in spec["metrics"]:
        key = (m["result_id"], m["name"])
        value = numeric(pointer(json.loads(docs[m["artifact"]]), m["pointer"]))
        if key in bindings:
            raise ValueError("duplicate result metric binding")
        bindings.add(key)
        results[m["result_id"]].append({"name": m["name"], "value": value, "unit": m.get("unit", "")})
    claims = []
    for c in spec["claims"]:
        claim = {k: c[k] for k in ("claim_id", "statement", "type", "result_refs")}
        if any(r not in results for r in claim["result_refs"]):
            raise ValueError("unbound claim result")
        claim.update(claim_tier=c.get("claim_tier", "empirical_measured"),
                     evidence=[{"id": str(i), "kind": "source_artifact", "ref": refs[a]}
                               for i, a in enumerate(c["artifact_ids"])])
        if spec.get("boundary") == "public_safe":
            claim.update(boundary="public", visibility="team")
        claims.append(claim)
    return artifacts, {"bundle_id": spec["bundle_id"], "boundary": spec["boundary"], "claims": claims,
                       "results": [{"result_id": r, "metrics": ms} for r, ms in results.items()]}


def stage_manifest(stage, spec, root, artifacts, envelope):
    fields = ("paper", "metrics_tex", "metrics", "derived_metrics", "variants", "ai_assisted",
              "double_blind", "layout_qa", "media_previews", "bibtex")
    m = {k: spec[k] for k in fields if k in spec}
    names = [spec["paper"], *spec.get("assets", []), *(v["paper"] for v in spec.get("variants", []))]
    if spec.get("bibtex"):
        names.append(spec["bibtex"])
    for item in spec.get("media_previews", []):
        names.extend((item["pdf"], item["png"]))
    hashes = {}
    for name in dict.fromkeys(names):
        data = safe_file(root, name).read_bytes()
        if name != Path(name).as_posix() or name == "prepared-manifest.json":
            raise ValueError("noncanonical or reserved asset path")
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[name] = digest(data)
    m.update(schema="prepared-paper@2", assets=[n for n in hashes if n != m["paper"]],
             claim_ids=envelope["claim_ids"], input_sha256=envelope["input_sha256"],
             files_sha256=hashes, artifacts=artifacts,
             claim_bindings={c["claim_id"]: c["artifact_ids"] for c in spec["claims"]})
    (stage / "prepared-manifest.json").write_text(json.dumps(m, ensure_ascii=False))


def export_files(final, spec, rules):
    paths = [final / "metrics.tex", final / "prepared_provenance.json", final / "paper.pdf"]
    paths.extend(final / f"paper-{v['id']}.pdf" for v in spec.get("variants", []))
    qa = spec.get("layout_qa", {})
    if qa.get("emit_visual_gallery"):
        paths.extend([final / "visual_gallery.html", final / "media_manifest.json"])
        paths.extend((final / "media").glob("*.png"))
    if qa.get("render_pages_png"):
        paths.extend((final / "pages").glob("*/page-*.png"))
    for path in paths:
        name = path.relative_to(final).as_posix()
        if path.suffix == ".pdf":
            _, text = pdf_text(path)
        elif path.suffix == ".png":
            from .paper_qa import png_metadata
            text = png_metadata(path.read_bytes())
        else:
            text = path.read_text()
            if path.suffix == ".html":
                text += "\n" + html.unescape(text)
            if path.suffix in {".html", ".json"} and re.search(r"/(?:home|Users)/[^/\s]+/", text):
                raise ValueError(f"local account path in export: {name}")
        blind_scan(name + "\n" + text, spec.get("double_blind", {}), name)
        if rules.scan(name) or rules.scan(text):
            raise ValueError(f"confidential content in export: {name}")
    return paths


@contextmanager
def directory_lock(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def sync_files(final, paths, out, *, prune_paper=True):
    out.mkdir(parents=True, exist_ok=True)
    out = out.resolve()
    # Only prune previously exported bytes. Preserve unrelated files in a shared destination.
    with directory_lock(out), tempfile.TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp)
        current = {source.relative_to(final) for source in paths}
        previous = out / "prepared_provenance.json"
        obsolete = set()
        if prune_paper and previous.is_file() and not previous.is_symlink():
            previous_hashes = json.loads(previous.read_text()).get("export_sha256", {})
            for name, expected in previous_hashes.items():
                rel = Path(name)
                if rel in current:
                    continue
                if not re.fullmatch(r"paper-[\w-]+\.pdf|pages/[\w-]+/page-[0-9]+\.png|"
                                    r"media/[^/]+\.png|visual_gallery\.html|media_manifest\.json", name):
                    continue
                path = out / rel
                if path.resolve() == path and path.is_file() and digest(path.read_bytes()) == expected:
                    obsolete.add(rel)
        for rel in current:
            if (out / rel).resolve() != out / rel:
                raise ValueError("export path contains a symlink")
            new = stage / "new" / rel
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(final / rel, new)
        installed, saved = [], []
        try:
            for rel in sorted(current | obsolete):
                dest = out / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    if not dest.is_file():
                        raise ValueError("export target is not a file")
                    backup = stage / "old" / rel
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    dest.rename(backup)
                    saved.append((backup, dest))
                if rel in current:
                    (stage / "new" / rel).rename(dest)
                    installed.append(dest)
        except BaseException:
            for dest in installed:
                dest.unlink()
            for backup, dest in saved:
                backup.rename(dest)
            raise


def compile_paper(path, cfg, sync_out=None, submission_ready=False):
    path = Path(path).resolve()
    spec = json.loads(path.read_text())
    if spec.get("schema") != "paper-spec@1" or spec.get("target_audience") != "public":
        raise ValueError("expected public target in paper-spec@1")
    for key, settings in ((spec, ("ai_assisted",)),
                          (spec.get("double_blind", {}), ("enabled",)),
                          (spec.get("layout_qa", {}), ("render_pages_png", "emit_visual_gallery", "forbid_orphan_cites"))):
        if any(type(key[setting]) is not bool for setting in settings if setting in key):
            raise ValueError("expected boolean paper-spec setting")
    if spec["venue"] not in {"asplos", "micro", "hpca", "isca", "mlsys"}:
        raise ValueError("unsupported paper-spec venue")
    if submission_ready and any(c.get("claim_tier") == "pending_experiment" for c in spec["claims"]):
        raise PendingExperiment("submission-ready blocked: pending_experiment claim")
    bid = spec["bundle_id"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", bid):
        raise ValueError("invalid bundle id")
    root = (path.parent / spec["manuscript_root"]).resolve()
    template, guidelines = (safe_file(path.parent, spec[k]) for k in ("template", "guidelines"))
    artifacts, bundle = project_evidence(spec, path.parent)
    data = Path(cfg.data_dir).resolve()
    data.mkdir(parents=True, exist_ok=True)
    # Serialize lifecycle operations sharing a ledger and workspace.
    with (data / ".compile-paper.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(dir=data, prefix="staging-") as tmp:
            stage = Path(tmp)
            bundle_path = stage / "bundle.json"
            bundle_path.write_text(json.dumps(bundle))
            manuscript = stage / "manuscript"
            manuscript.mkdir()
            cfg.adapters["writing_engine"] = {"id": "prepared-latex", "enabled": True, "config": {
                "manifest": str(manuscript / "prepared-manifest.json"), "renderer": spec["renderer"]}}
            h = Harness(cfg)
            try:
                h.import_bundle(str(bundle_path))
                report = h.run_gate(bid)
                if report.blocked_claim_ids:
                    raise ValueError(f"evidence gate blocked claims: {report.blocked_claim_ids}")
                assembled = h.assemble_inputs(bid, template, guidelines, spec["title"], "public")
                inputs = Path(assembled["inputs_dir"])
                envelope = json.loads((inputs / "evidence_manifest.json").read_text())
                stage_manifest(manuscript, spec, root, artifacts, envelope)
                h.draft(bid)
                h.run_review(bid)
                h.check_submission_readiness(bid, spec["venue"])
                published = h.publish(bid, "public", venue=spec["venue"])
                if not published["published"]:
                    raise ValueError(f"publish blocked: {published['reason']}")
                final = inputs.parent / "final"
                rules = Ruleset.load(cfg.adapter_config("sink").get("redaction"))
                paths = export_files(final, spec, rules)
                if sync_out:
                    sync_files(final, paths, Path(sync_out))
                return final
            finally:
                h.close()
