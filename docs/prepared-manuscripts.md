# Prepared manuscripts with exact repo evidence

`prepared-latex` is an opt-in experimental WritingEngine for a manuscript already written by an author or the current agent. It does not invoke writing agents or claim to run the automatic PaperOrchestra pipeline. Existing engines and defaults are unchanged.

The ordinary `import-bundle → gate → assemble → draft → review → publish` harness still owns admissibility, confidentiality, interlocks, readiness, and the lifecycle ledger. During assembly it emits `inputs/evidence_manifest.json` with the current claims, cited result metrics, and input hashes. Before a prepared draft the harness rechecks that envelope against its ledger.

The prepared renderer checks the manuscript/asset allowlist and hashes, exact Git commits and blob hashes, claim-to-source bindings, and JSON-Pointer metrics against the current assembled result values. It generates reserved `VD...` LaTeX numeric macros, then invokes a real compiler with shell escape disabled. A compilation error fails; this engine never substitutes a skeletal/builtin PDF. The generated `prepared_provenance.json` records actual output hashes.

Compilation uses a fresh owned build directory containing only the verified source/assets and generated metrics. A previous draft's unlisted local style file cannot be silently imported into a new build. Existing final artifacts are not used as compiler inputs.

## Configuration and manifest

```json
{"adapters":{"writing_engine":{"id":"prepared-latex","enabled":true,
"config":{"manifest":"/absolute/manuscript/manifest.json","renderer":"pdflatex"}}}}
```

The manifest schema is `prepared-paper@1`. It names `paper.tex`, an `assets` list, `files_sha256`, the assembled `claim_ids`/`input_sha256`, `artifacts` with `id/repo/path/commit/sha256`, `claim_bindings`, and `metrics` with `result_id/name/artifact/pointer/macro`. Optional metric `scale`/`digits` affect only display. The reserved `metrics_tex` filename is generated and cannot be supplied as an asset. A manuscript marked `ai_assisted` must contain its disclosure. Only exact 40-character commit hashes are allowed; source evidence refs use `relative/path@commit`.

This is mechanical validation, not semantic entailment, peer review, novelty clearance, or proof that the inputs report correct experiments. The author must keep interpretations within the source/evaluation scope. TeX input is trusted author input: the primitive denylist and asset allowlist reduce accidental or obvious injection, but do not constitute a complete TeX sandbox. No submission-readiness or human sign-off is fabricated.

Assembly also no longer automatically says that every claim was empirically observed to hold. It preserves the reported statement and states that evidence admission is not independent empirical validation. Negative/null findings can therefore enter the writing engine without a fabricated success sentence.

Tests: `python -B -m unittest discover -s tests -p test_prepared.py`; full regression: `python -B -m unittest discover -s tests`. The tests exercise real Git fixtures, stale inputs, changed result values, wrong hashes, source/claim mismatches, an altered ledger envelope, unsafe/unlisted paths, and a real compiler when installed.
