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

## Progressive guides (v0.5.0)

A guide uses the same Git evidence and derived arithmetic as a prepared manuscript.
The guide compiler reads the following JSON contract. The full build needs
`site_root` and at least one edition. The metrics bootstrap reads only the schema,
artifact and metric bindings, optional TeX path, and forbidden patterns.

~~~json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": ["schema", "artifacts", "metrics", "site_root", "editions"],
  "properties": {
    "schema": {"const": "guide-spec@1"},
    "site_root": {"type": "string"},
    "artifacts": {"type": "array", "items": {"$ref": "#/$defs/source"}},
    "metrics": {"type": "array", "items": {"$ref": "#/$defs/raw"}},
    "derived_metrics": {"type": "array", "items": {"$ref": "#/$defs/derived"}},
    "metrics_tex": {"type": "string", "pattern": "\\.tex$"},
    "code_refs": {"type": "array", "items": {"allOf": [
      {"$ref": "#/$defs/source"},
      {"type": "object", "required": ["symbols"], "properties": {
        "symbols": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}}
      }}
    ]}},
    "required_zoom_levels": {"type": "array", "minItems": 1,
      "items": {"enum": ["Z0", "Z1", "Z2", "Z3"]}, "default": ["Z0", "Z1", "Z2", "Z3"]},
    "docs_portal": {"type": "object", "additionalProperties": false, "required": ["search_index"],
      "properties": {
        "min_doc_pages_per_edition": {"type": "integer", "minimum": 1, "default": 1},
        "require_sidebar_nav": {"type": "boolean", "default": true},
        "require_toc_nav": {"type": "boolean", "default": true},
        "require_prev_next_chain": {"type": "boolean", "default": true},
        "require_lang_switch_mirror": {"type": "boolean", "default": true},
        "search_index": {"type": "string", "minLength": 1},
        "exclude_from_portal_chrome": {"type": "array", "items": {"type": "string"}, "default": []}
      }},
    "editions": {"type": "array", "minItems": 1, "items": {"type": "object",
      "required": ["id", "entry"], "properties": {
        "id": {"$ref": "#/$defs/id"}, "entry": {"type": "string"},
        "pages": {"type": "array", "items": {"type": "string"}},
        "require_metric_parity": {"type": "boolean", "default": true},
        "require_code_ref_parity": {"type": "boolean", "default": true}
      }}},
    "deliverables": {"type": "array", "items": {"type": "object",
      "required": ["id", "kind", "path"], "properties": {
        "id": {"$ref": "#/$defs/id"}, "kind": {"enum": ["pdf", "pptx"]}, "path": {"type": "string"},
        "min_pages": {"type": "integer", "minimum": 1, "default": 1},
        "min_slides": {"type": "integer", "minimum": 1, "default": 1}
      }}},
    "forbid_patterns": {"type": "array", "items": {"type": "string"}}
  },
  "$defs": {
    "id": {"type": "string", "minLength": 1, "pattern": "^[^/\\\\]+$"},
    "macro": {"type": "string", "pattern": "^VD[A-Za-z]+$"},
    "source": {"type": "object", "required": ["id", "repo", "commit", "path"],
      "properties": {"id": {"$ref": "#/$defs/id"}, "repo": {"type": "string"},
        "commit": {"type": "string", "pattern": "^(HEAD|[a-fA-F0-9]{40})$"}, "path": {"type": "string"}}},
    "binding": {"type": "object", "required": ["macro"],
      "properties": {"macro": {"$ref": "#/$defs/macro"}, "scale": {"type": "number", "default": 1},
        "digits": {"type": "integer", "minimum": 0, "maximum": 12}, "unit": {"type": "string", "default": ""}}},
    "raw": {"allOf": [{"$ref": "#/$defs/binding"}, {"type": "object",
      "required": ["artifact", "pointer"], "properties": {"artifact": {"$ref": "#/$defs/id"},
        "pointer": {"type": "string"}, "digits": {"default": 3}}}]},
    "derived": {"allOf": [{"$ref": "#/$defs/binding"}, {"type": "object",
      "required": ["op", "numerator", "denominator"], "properties": {
        "op": {"enum": ["ratio", "diff", "sum", "product", "abs_diff", "pct_reduction"]},
        "numerator": {"$ref": "#/$defs/macro"}, "denominator": {"$ref": "#/$defs/macro"},
        "digits": {"default": 2}
      }}]}
  }
}
~~~

IDs are unique within each collection. Raw and derived bindings share one macro
namespace. A relative repository or site root resolves from the spec directory.
Source paths are repository-relative. Edition entries, pages and downloads are
site-relative. Place build outputs outside the publication tree during assembly.

~~~json
{
  "schema": "guide-spec@1",
  "site_root": "public",
  "artifacts": [{"id":"sample","repo":".","commit":"HEAD","path":"data/sample.json"}],
  "metrics": [
    {"macro":"VDBefore","artifact":"sample","pointer":"/before"},
    {"macro":"VDAfter","artifact":"sample","pointer":"/after"}
  ],
  "derived_metrics": [{"macro":"VDChange","op":"pct_reduction","numerator":"VDBefore",
    "denominator":"VDAfter","unit":"%"}],
  "metrics_tex": "tex/metrics.tex",
  "code_refs": [{"id":"reader","repo":".","commit":"HEAD","path":"src/reader.py","symbols":["read_sample"]}],
  "required_zoom_levels": ["Z0","Z1","Z2","Z3"],
  "editions": [
    {"id":"en","entry":"index.html","pages":["detail.html"]},
    {"id":"fr","entry":"fr/index.html","require_metric_parity":true,"require_code_ref_parity":true}
  ],
  "deliverables": [
    {"id":"book","kind":"pdf","path":"downloads/book.pdf","min_pages":1},
    {"id":"deck","kind":"pptx","path":"downloads/deck.pptx","min_slides":2}
  ],
  "forbid_patterns": ["/srv/synthetic-leak"]
}
~~~

1. Generate the metric inputs for the site, paper and slides.

   ~~~sh
   python3 -m veridraft compile-guide guide.json --data-dir build/bootstrap --worktree --emit-metrics-only
   ~~~

   With `{"before":20,"after":15}`, the `VDChange` entry in `metrics.json` is
   `{"value":25.0,"formatted":"25.00","unit":"%"}`. TeX macros contain the formatted
   number. Derived operations use the unscaled, unrounded raw operands. Percentage
   reduction computes `100 * (numerator - denominator) / numerator`. Each binding
   applies its own scale before formatting.

2. Build the editions and downloads from those files, commit the inputs referenced
   by `HEAD`, and check the assembled site.

   ~~~sh
   python3 -m veridraft compile-guide guide.json --data-dir build/review --sync-out build/export
   ~~~

The full command writes `metrics.json`, the configured TeX file,
`guide_provenance.json` and a self-contained `guide_gallery.html` to both output
directories. Pinned commits always supply Git blobs. With `HEAD`, the default
checks the working file against the resolved commit. A full `--worktree` build
reads current bytes for `HEAD` and labels the review `"sealed": false`. Sealing
covers the declared evidence and code inputs. Site files are inspected as built.

Across each edition's entry and pages, mark levels with `data-zoom="Z0"` through
`Z3`. A transition such as `data-zoom-next="detail.html#method"` inherits the
enclosing level and must reach a deeper element. Use relative URLs for assets
and local navigation. Display metrics with markup such as
`<span data-vd="VDChange">25.00 %</span>` and cite registered code IDs with
`data-code-ref="reader"`. Participating editions must use equal sets of metric
and code IDs. Each parity flag defaults to true and opts its edition into the
corresponding comparison.

The public-file sweep includes unlisted site files, PNG text chunks, XML and
relationships inside slide decks, and PDF page text and metadata. PDF checks
require the Poppler commands `pdftotext` and `pdfinfo`. Each forbidden pattern
uses Python regular expression syntax.

### Documentation portals

Add `docs_portal` to enable portal validation during a full build.
The metrics-only bootstrap can run before any HTML or search files exist.
Supply `search_index` as a file path relative to `site_root`.
List each edition's entry once in `entry`, followed by its other documents in
reading order in `pages`. Each registered file belongs to one edition.
Use `exclude_from_portal_chrome` for registered supplementary pages such as
a slide deck. Paths resolve from `site_root` and entries must remain included.
Ordinary guide checks still cover supplementary pages.

After exclusions, each edition must meet `min_doc_pages_per_edition` and cover
all required zoom levels across its documents. Each page lies beneath its
entry's parent directory. Removing this directory prefix yields the ordered
slug list, which must match across editions.

- Put a search control such as `<button data-docs-search>Search</button>` on every document.
- In `data-docs-sidebar`, link directly to every document of the current edition, including the current page.
- In `data-docs-toc`, use local fragment links to body H2 or H3 IDs. Cover every H2 when a page has two or more. Place download links outside this container.
- Mark a single link to each existing neighbor with `data-docs-prev` or `data-docs-next`. Omit the marker for a missing neighbor.
- Use `data-docs-lang-switch` links to reach the corresponding slug in each other edition.

Each `require_*` flag controls its named navigation check independently.
Search controls and search coverage are always required. For the UTF-8 search
index, use the following JSON Schema.

~~~json
{
  "type": "object",
  "required": ["version", "entries"],
  "properties": {
    "version": {"const": 1},
    "entries": {"type": "array", "items": {
      "type": "object", "required": ["edition", "path", "anchor", "title", "text"],
      "properties": {
        "edition": {"type": "string"}, "path": {"type": "string"},
        "anchor": {"type": "string"}, "title": {"type": "string", "minLength": 1},
        "text": {"type": "string", "minLength": 1}
      }
    }}
  }
}
~~~

Use the edition ID and canonical site-root-relative document path for each
row (e.g. `en/notes/start.html`). Include one row with an empty anchor per
document and one row per body H2 ID. Additional rows may address body H3 IDs.
Write the bare ID without a leading hash. Each edition, path and anchor tuple
must be unique. Both title and excerpt must occur in the document body after
whitespace normalization. Navigation, scripts, styles and templates supply no
searchable text. The index is subject to the guide's forbidden patterns.
Successful builds record page counts per edition and the search row count in
`guide_provenance.json` and `guide_gallery.html`.
