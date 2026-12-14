# Failure modes, and the specific thing that stops each one

Left column: the failures named in task.md section 2 and section 5, plus the
ones found while testing this package. Right column: the check that fires, by
name. A row with nothing in the right column is a disclosed gap, not a silent
one.

| failure | what stops it |
|---|---|
| a misspelling survives the edit | `text_provenance` — the fragment must occur verbatim in the case material |
| a look-alike symbol is rendered (`μ` for `µ`, `º` for `°`, `℃` for `°C`, `x` for `×`, `-` for `−`) | `text_provenance`, confusable branch: names the index and both codepoints and quotes the source |
| the model invents, translates or abbreviates a term | `text_provenance` — not found in any supplied file, must-fix, with the searched files listed |
| the final label is retyped and drifts from the fragments it was built from | `text_assembly` — `final_text` must equal the components joined by `join` |
| a bilingual pairing uses a translation the 对照表 does not contain | `term_table_conformance` — compared character for character against the table |
| one language form is dropped to save space | `bilingual_pairing` |
| the two forms exist but belong to different labels | `bilingual_pairing` — both must hang off one label id |
| an English figure is turned Chinese because the prompt was Chinese | `language_conformance` — any Han character in an en-only figure is a must-fix. task.md names this mistake explicitly |
| a Chinese figure keeps an English term that should have been translated | disclosed, not failed: units, variable names, formulae and instrument names legitimately stay Latin, and this package cannot tell which is which |
| the language version is guessed from the prompt | `prepare.py` resolves it only from a quoted sentence and is **negation-aware**: `不要翻译成中文` counts as evidence for English, not Chinese. No sentence states it → `unresolved`, and the model must decide and disclose |
| a long label overflows or crowds its neighbour | `label_geometry` overlap test, on the smaller box |
| a label covers an arrow, marker, node edge or axis | `label_geometry` keepout test — **only for keepouts you declare**; declaring none is disclosed against you |
| text is shrunk to illegibility to make it fit | `label_geometry` font floor, absolute and canvas-relative |
| 字号失衡 — labels of one kind at different sizes | `label_geometry` per-`role` ratio test |
| the declared box physically cannot hold the declared text | `label_geometry` box-height arithmetic, no tolerance |
| a label runs off the canvas | `label_geometry` margin test |
| an arrow, connector or node is redrawn or displaced | `nontarget_invariance` — peak amplitude outside the label boxes |
| the whole figure is re-rendered, changing every line | `nontarget_invariance` fails; remedy is `genfigure.py confine`, after which the fraction is exactly zero |
| the model returns its own input and it is reported as an edit | `nontarget_invariance` inside-the-boxes test: zero changed pixels inside the regions you said you were correcting is a must-fix |
| the canvas is rescaled | `output_validity`, and `confine` refuses to composite rather than blurring the figure |
| the wrong file format is delivered | `output_validity`, against the extension the contract names |
| a bitmap is smuggled into an SVG deliverable | `output_validity` base64 scan |
| no image model is reachable and the unedited figure ships as a result | `verify.py --no-generation` → `status: "blocked"`, figure marked as an unmodified copy |
| the run dies halfway and leaves no deliverables | `prepare.py` writes honest blocked deliverables before anything else happens |
| the contract's filenames or field names differ from the usual ones | every path comes from `output_contract`; tested against a contract with renamed fields, nested paths and an `.md` field |

## A mistake this package made, and what it cost

The non-target pixel guard originally tiered on **area**: a change covering
less than 0.5% of the pixels outside the label boxes, with a low mean
difference, was disclosed as re-render drift rather than failed.

A test input that erased one arrow and redrew it 80 px lower **passed**. The
moved arrow covered 0.217% of the outside region, and its mean contribution
over the whole canvas was 0.47 levels. Both were inside the tolerance.

Area is the wrong discriminator. Re-render drift is low *amplitude* by nature —
resampling and recompression move pixels by a handful of levels. A redrawn
graphic moves them by hundreds. So the advisory tier now additionally requires
`outside_max_abs <= outside_structural_delta_level` (64). The same input now
reports a peak of 235 levels in the region `[550, 166, 640, 252]` and fails,
while a diffuse 30-level perturbation over 0.08% of the canvas is still
disclosed as drift rather than rejected.

The general lesson, which is why this section exists: **a tolerance must be
expressed in the quantity that distinguishes the two cases, not in whichever
quantity is easiest to measure.** A threshold on the wrong quantity is
indistinguishable from no threshold at all, and more expensive, because it
reads as a check that passed.

## Known limits

* **The figure's text is never read back from the image.** Every text check
  runs against what the plan declares, not against pixels. A model that
  returns an image whose glyphs disagree with the plan is caught only by the
  pixel guard's inside-the-boxes test (something changed) and by human review.
  Declared-vs-rendered agreement would need OCR; no OCR dependency is
  available and inventing one would be worse than disclosing the gap.
* `bbox_plausibility` measures text with a local font, which is not the
  figure's typeface. It is advisory in both directions and skipped entirely
  when no font is found.
* NFC folds U+2126 and U+212B (see `docs/unicode_traps.md`).
* Provenance is substring matching. A fragment that happens to occur in the
  material for an unrelated reason passes provenance. The term-table check and
  the assembly check narrow this; the locator and `change_record` make it
  reviewable.
