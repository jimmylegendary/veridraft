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

## Declarative compilation in v0.4.0

Run `python -m veridraft compile-paper spec.json --data-dir build --sync-out review`.
The global `--data-dir build` spelling also works. The CLI prints the validated
final directory on success. Its ledger records import, gate, assembly, draft,
review and publication of the primary paper. The optional export contains the
PDF editions, generated metrics, provenance and enabled visual review files.
Use `--submission-ready` to reject any claim graded `pending_experiment` with
exit status 2.

A minimal specification for a single edition looks like this.

```json
{
  "schema": "paper-spec@1", "bundle_id": "duration-study", "title": "Duration study",
  "venue": "micro", "target_audience": "public", "boundary": "public_safe",
  "ai_assisted": false, "manuscript_root": "manuscript", "paper": "paper.tex",
  "renderer": "pdflatex", "bibtex": "refs.bib", "metrics_tex": "metrics.tex",
  "template": "manuscript/paper.tex", "guidelines": "guide.md",
  "assets": ["sections/results.tex"],
  "artifacts": [{"id": "data", "repo": "observations", "path": "timings.json", "commit": "HEAD"}],
  "metrics": [
    {"macro": "VDBefore", "artifact": "data", "pointer": "/before", "result_id": "times", "name": "before"},
    {"macro": "VDAfter", "artifact": "data", "pointer": "/after", "result_id": "times", "name": "after"}
  ],
  "derived_metrics": [
    {"macro": "VDSaving", "op": "pct_reduction", "numerator": "VDBefore", "denominator": "VDAfter", "digits": 1}
  ],
  "claims": [
    {"claim_id": "duration", "statement": "Duration decreased.", "type": "P1", "claim_tier": "empirical_measured",
     "artifact_ids": ["data"], "result_refs": ["times"]}
  ],
  "double_blind": {"enabled": true, "forbid_patterns": ["Example Laboratory"], "max_body_pages": 10, "max_total_pages": 12},
  "layout_qa": {"max_overfull_pt": 2.0, "render_pages_png": true, "dpi": 150, "emit_visual_gallery": true}
}
```

Resolve the manuscript root, template, guidelines and evidence repositories from
the spec directory. An evidence repository can also be absolute. Resolve all
edition entries, bibliography, generated metrics and assets from the manuscript
root. List included source files in `assets`. The compiler stages the verified
files beside a generated `prepared-paper@2` manifest. An artifact at `HEAD`
must match the committed bytes in the working tree. A pinned artifact uses
the exact 40-character commit. An optional `sha256` checks the blob digest.

Load the generated macros with `\input{metrics}`. Each name must match
`^VD[A-Za-z]+$` and be unique. The supported operations are `ratio`, `diff`,
`abs_diff`, `sum`, `product` and `pct_reduction`. The last computes
`(numerator - denominator) / numerator * 100`. Operands always refer to raw
unscaled metrics. Raw precision defaults to three decimal places and derived
precision to two. `claim_tier` defaults to `empirical_measured`. Use
`analytical_dse` for analytical estimates and `pending_experiment` for work
awaiting a measurement.

For a translation add `"variants": [{"id":"ko","paper":"paper-ko.tex","renderer":"lualatex"}]`.
Each edition builds in a fresh directory. Citation keys, labels and used metric
macros must agree across expanded manuscript bodies. Cite the bibliography
from each edition. BibTeX runs between the first and final two LaTeX passes.
For AI-assisted work, include a visible paragraph with the literal token
`AI-assisted`, the tool and its purpose, and the authors' responsibility.
The checks read the recursive source and the rendered text of every edition.

Register each chart with `media_previews`, for example
`[{"title":"Duration","pdf":"fig/duration.pdf","png":"fig/duration.png"}]`.
Render both from the same data and drawing. Use the vector PDF in the paper
and a high-resolution PNG for gallery review. Open `visual_gallery.html`
offline and compare the complete pages side by side. Inspect figure labels,
legends, clipping, overlaps, anonymity and translated captions visually.
The text and layout checks complement this review. They cannot identify names
drawn into image pixels or establish that two plot renderings mean the same thing.

## Offline evidence review in v0.4.1

The gallery and prepared provenance share verified source values, formatted
macros, derived operations and operands, claim warrants and per-edition layout
measurements. Body pages include a mixed body/references page. A measured
maximum of zero means the compiler log contained no positive overfull box.
Unavailable measurements and absent bibliographies are identified explicitly.

Set the preview fields as in this example.

~~~json
{"figure_id":"duration","caption":"Intervals by operating condition","pdf":"fig/duration.pdf",
 "png":"fig/duration.png","source_artifacts":["data"]}
~~~

The caption falls back to the older title field. The source digest identifies
the committed data used to draw the figure. The preview PDF and PNG have their
own digests. Compare editions by page number and enlarge any page or figure.
Search the binding and claim tables or filter by binding kind and claim tier.

The bibliography check reads the expanded manuscript body. With supplied BibTeX
files it rejects duplicate keys, undefined cited keys, malformed entries and
standalone TODO, TBD or PLACEHOLDER tokens in any field of a cited entry.
Each cited record requires nonempty author, title and year fields and at least
one of booktitle, journal, howpublished, eprint, archiveprefix, school,
institution, publisher, techreport or note. The reader accepts braced or quoted
values, nested braces, numeric literals, previously defined strings and value
concatenation. Delimited comments and preambles do not count as records.
Unused records appear in orphan_bib_keys. Set layout_qa.forbid_orphan_cites
to true to require every supplied record to be cited.
