---
name: local-figure-edit-guard
description: "Edit one specified region of a scientific figure with a generative image model while every other pixel stays byte-identical, across multiple confirmed rounds. Use for local figure edits: recolour, material or shape change, legend/marker/arrow swap, replacement-asset insertion, protected background, a named base version, round-by-round version lineage, before-after contrast sheet, change record, result.json. It guides the image-model call, then composites the model's answer through a protection mask and verifies four invariants - pixel_guard, target_changed, inheritance, figure_valid - before any success is reported, and routes anything it could not measure into result.json uncertainty instead of inventing a pass. Do not use for whole-figure redesign, replotting a chart from data, grouped-text or multilingual layout, or an edit whose protected region and base version are not stated in the input."
---

# Local figure edit with continuous version protection

**This file is the complete contract.** Everything you need — the plan format,
every error message and what to do about it, the deliverable shapes — is here.
Do not open `scripts/` or read the source: it costs requests and tells you
nothing this file does not.

## 1. What the machine does and what you do

| | who |
|---|---|
| Decide **what** the target object is and **where** it sits in pixels | you |
| Decide which sub-areas inside the target must be protected | you |
| **Invent the new pixels** for the target region | the image-generation model |
| Crop the region with context, write the generation prompt | `genimage.py` |
| Composite the model's answer so nothing outside the editable mask moves | `finalize.py` |
| Measure the four invariants and write every deliverable | `finalize.py` |

The generative model does the generative work. Deterministic code does only
what it can *guarantee*: containment, version lineage, and measurement. That
split is deliberate. Do not replace the model with a hand-made crop-and-paste —
the task asks for a generated edit, and the containment guarantee comes from
the compositor, not from avoiding the model.

## 2. Hard rules

1. **Read `/input/case.json` first.** Its `output_contract` names every file you
   must deliver. If it is missing or unparseable, `prepare.py` falls back to the
   documented default (`figure.png`, `before_after.png`, `changes.md`) and says
   so in `brief.json` → copy that statement into `result.json` `uncertainty`.
   Never halt because a case file is absent: in this track a missing artifact
   scores zero, an honest partial does not.
2. **Never hand-edit the figure.** Every pixel that reaches the deliverable goes
   through `finalize.py`. That is the only path that cannot violate the
   protected area.
3. **Never report an unchanged figure as an edit.** If no image model is
   reachable, run `finalize.py --no-generation`; it writes honest `blocked`
   deliverables. Saying "blocked" costs you one dimension. Claiming a no-op is
   a completed edit costs you credibility on all four.
4. **Never invent experimental detail.** Do not add data points, error bars,
   numbers, units, axis values, labels, captions or sample sizes that are not
   already visible in the base image. If the requested change seems to require
   data you do not have, say so in `uncertainty` and change only what you can see.
5. **No credentials.** This package contains none and needs none. If your
   environment has an image-model key it stays in your environment.

## 3. The five steps

```
1  python3 "$SKILL_DIR/scripts/prepare.py"          # brief + plan skeleton + safety net
2  edit <work>/editplan.json                        # your judgement goes here
3  python3 "$SKILL_DIR/scripts/genimage.py" --plan <work>/editplan.json
4  call the image model on the crop it prepared     # the generative step
5  python3 "$SKILL_DIR/scripts/finalize.py" --plan <work>/editplan.json \
         --generated <the model's answer>
```

`$SKILL_DIR` is where this package is installed; if it is unset, call the
scripts by a path relative to this file. All three scripts print JSON, write
their output to files, and **exit 0 even when they report a problem** — read the
JSON, not the exit code.

### Step 1 — `prepare.py`

Scans `/input` (override with `--input`), classifies every file **by content,
not by filename**, resolves which image is this round's base version, and writes:

* `<work>/brief.json` — the resolved output contract with absolute destination
  paths, every input image with size and sha256, the version records it found,
  the chosen base and *how confident* that choice is, a 3×3 grid of pixel
  coordinates to anchor a verbal region description, and the next commands;
* `<work>/editplan.json` — the skeleton you fill in at step 2;
* the deliverables already, as a safety net: the figure as a copy of the base,
  a change record that says *no edit has been applied yet*, and `result.json`
  with `status: "blocked"`. If the run dies at any later point, what remains on
  disk is honest rather than absent.

Read `brief.json` → `version_resolution.confidence`:

| value | meaning | what to do |
|---|---|---|
| `declared-hash-match` | an image's sha256 equals the base version the input named | proceed |
| `declared-in-input` | the input declares this file, but not as *the* base | check the version list yourself before proceeding |
| `only-image-present` | exactly one image exists | proceed, and say so in the change record |
| `largest-image-guess` | nothing identified a base | **stop and read the task text**; re-run with `--base <path>` |
| `operator-forced` | you passed `--base` | proceed |

### Step 2 — fill in `editplan.json`

This is the only step that needs your judgement. Read the case's task text,
then replace every `<...>` and delete the `_how_to_fill` key.

```json
{
  "round": 2,
  "case_id": "G03-R02",
  "base_version": {"id": "v2", "path": "/input/current.png", "sha256": "..."},
  "canvas": [1200, 800],
  "target_object": "the legend swatches in the upper-right legend box",
  "edit_instruction": "replace the three colour swatches with a greyscale ramp, same size and border",
  "target_regions": [
    {"kind": "bbox", "units": "px", "coords": [860, 90, 1126, 216],
     "note": "legend box, located from the task text"}
  ],
  "protect_regions": [
    {"kind": "bbox", "units": "px", "coords": [920, 96, 1126, 216],
     "note": "legend title and labels must not change"}
  ],
  "reference_assets": [{"path": "/input/reference.png"}],
  "generation_mode": "region",
  "expected_visual_result": "three grey swatches; text, border, curves and axes unchanged"
}
```

Field rules:

* `target_regions` — **required**, at least one. Shapes: `bbox` with
  `coords: [x0,y0,x1,y1]`, `polygon` with `points: [[x,y],...]`, `ellipse` with
  a bbox, `mask_file` with `path`, or `whole_canvas`. `units` is `"px"`
  (default) or `"frac"` (0–1). Origin is top-left; `x1`/`y1` are exclusive.
  Out-of-canvas coordinates are rejected with the clamped box you probably meant.
* `protect_regions` — only for areas **inside** the target that must not change.
  Everything outside `target_regions` is protected automatically, by the
  compositor, and that protection is enforced rather than requested. Where the
  two overlap, protect wins.
* `reference_assets` — replacement material supplied by the case. Attach these
  files to your model call alongside the region crop.
* `generation_mode` — `"region"` (default; the model gets a crop) or
  `"fullframe"` (the model returns a whole frame and only mask pixels are taken
  from it). Use `fullframe` only if your image tool cannot accept a crop.
* `round` — which round of the case this is. `prepare.py` infers it from
  `edit_manifest.json`; correct it if the input says otherwise.

**Locating a region from words.** Use `brief.json` → `coordinate_anchors`
(top-left … bottom-right, in pixels) as a first bracket, then tighten it by
looking at the figure. After step 3, open `<work>/gen_input/region_outlined.png`:
it shows exactly what you selected, outlined in red. Checking that preview
costs nothing and is cheaper than a wasted generation.

### Step 3 — `genimage.py`

Validates the plan, rasterises the masks, and writes the request packet:

* `<work>/gen_input/region.png` — the crop to send (target + context margin),
* `<work>/gen_input/region_outlined.png` — the same crop with the changeable
  rectangle outlined, for your sanity check,
* `<work>/gen_input/editable_mask.png` — a mask, if your tool accepts one,
* `<work>/gen_prompt.txt` — **the prompt to send, verbatim**. It already states
  the exact output size, the crop-local coordinates of the changeable
  rectangle, the protected sub-area, and the full preservation list (line
  weight, typeface, background tone, grid, anti-aliasing, no new elements, no
  invented experimental detail). Do not rewrite it; add the case's wording to
  it if something is missing.

It also reports which generative routes exist (`routes` in its JSON) and
invokes a configured one if there is one. See `docs/generative_routes.md`.
If `generated` comes back `null`, **that is your cue to call your own image
tool** — attach `region.png` (plus any `reference_assets`), send
`gen_prompt.txt`, and save the returned image to the path it printed as
`save_the_answer_to`.

### Step 4 — the generative call

Your own image-generation / image-editing tool is the preferred route; this
package cannot see it. Requirements on what you save:

* a raster image file, same aspect as the crop (an exact size match is best;
  a mismatch is resampled and disclosed),
* the model's actual output — never a copy of the input, never a file you drew.

### Step 5 — `finalize.py`

Composites through the editable mask (so the model's inevitable drift in the
context margin and in protected areas is discarded), measures the four
invariants, and writes every contract deliverable plus `result.json` and
`<output>/edit_manifest.json`. Then read `verification.must_fix`.

## 4. The four invariants, and what each failure means

`finalize.py` prints them; `<work>/verdict.json` holds the full record. Each
check is `pass` / `fail` / `warn` / `skipped`. **`fail` blocks. `warn` does not
block — copy it into `result.json` `uncertainty`. `skipped` means it could not
be measured and is never counted as a pass.**

| check | fails when | what to do |
|---|---|---|
| `pixel_guard` | any pixel changed outside `target_regions`, or inside a `protect_regions` area | you bypassed the compositor, or your coordinates are wrong. Re-run `finalize.py`; if the reported offending bbox is where you *meant* to edit, fix `target_regions` first |
| `target_changed` | the target region is byte-identical to the base | nothing was edited. Call the image model and re-run; or report `blocked` honestly |
| `inheritance` | the base you edited is not the version the input named, or not round N−1's confirmed output | you picked the wrong base and are dropping confirmed work. Re-run `prepare.py --base <the right file>` |
| `figure_valid` | the deliverable is missing, truncated, the wrong format, a different canvas size, or an SVG that is really a full-canvas bitmap | re-save via `finalize.py`; for a vector contract, edit the vector source |

Advisories you will commonly see, which are **not** failures:

* `effective_edit_area` — a protect region sits inside the target, so the edit
  covered fewer pixels than the target. State the effective area in the record.
* `target_changed` as `warn` — under 2% of the editable region changed. Normal
  for a thin stroke or one small marker. State the fraction.
* `inheritance_disclosure` — round N > 1 with no record of round N−1. Say that
  continuity could not be verified from inside this run.

### Repair loop

At most **3** repair attempts (`max_repair_rounds` in `rules/edit_rules.yaml`),
then deliver the honest partial. Each `finalize.py` run rewrites all
deliverables, so a complete, truthful set exists from the first attempt onward.
Budget: 64 model requests / 900 s / 16384 tokens per response — a figure edit
should need 1–3 image calls, not 10.

## 5. Multi-round cases

`<output>/edit_manifest.json` is the lineage record. Each round appends
`base_sha256`, `output_sha256`, the regions, the instruction, the method and a
`confirmed` flag. Round N's base **must** hash to round N−1's `output_sha256`
unless the input deliberately names an older version.

For round N > 1: set `base_version.path` to the previous round's output (or to
whatever version the input names), set `round: N`, and pass
`--manifest <output>/edit_manifest.json` if you run `verify.py` by hand.
`finalize.py` reads the manifest automatically. If the input names an *older*
version on purpose, `inheritance` will fail — that is correct behaviour; in
that one case record `--confirm` and explain in `uncertainty` that the input
required it.

## 6. `result.json`

Written to `<output_root>/result.json` on **every** branch, with absolute paths.
It always contains `case_id`, every key the `output_contract` named, and:

* `status` — `completed` (all four invariants measured and held) / `partial`
  (deliverables written, something unresolved) / `blocked` (no edit applied);
* `method` — `generative-region`, `generative-fullframe`, `reference-paste`, or
  `none`, with a one-line note saying exactly what that means;
* `sources` — base version, generated image, reference assets, case file, each
  with sha256;
* `uncertainty` — every advisory and every unresolved must-fix, in words;
* `change_record` — regions, instruction, editable pixel count, and the round
  table with each round's hashes;
* `verification` — per-check status, `all_pass`, `verified`, `unmeasured`.

## 7. When something is missing

| situation | behaviour |
|---|---|
| no `case.json` | documented default contract; disclosed in `uncertainty` |
| no image under `/input` | `brief.json.blocking_problem`; find the figure, re-run with `--base`. Do not invent one |
| no image model reachable | `finalize.py --no-generation` → `status: blocked`, figure is the untouched base, change record says so |
| no image model but the case supplies a replacement asset | `finalize.py --generated <asset> --method reference-paste` → `status: partial`, recorded as a documented degradation, *not* as this Skill's method |
| Pillow or numpy absent | masks and invariants cannot be built; every affected check is `skipped`, `status` is at best `partial`, and the reason is in `uncertainty` |
| contract asks for a vector output | `figure_valid` parses it and rejects a smuggled full-canvas bitmap; the pixel invariants record `skipped` because they need two rasters at one DPI |

## 8. Out of scope

Grouped-text and multilingual layout (that is G04), replotting a chart from its
underlying data, whole-figure restyling, deciding *what* a figure should show,
and inventing any experimental content not visible in the base image.

After every deliverable is written, run `scripts/verify.py --seal <output>/result.json` as the last step. A verdict is a statement about particular bytes; if you edit a deliverable after the guards pass, `verified: true` describes a file that no longer exists. If the seal is broken, re-run finalize.py — do not hand-patch the figure.
