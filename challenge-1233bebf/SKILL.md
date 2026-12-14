---
name: relation-diagram-reflow-guard
description: "Fix wrong arrows in a scientific relation diagram and re-lay it out for a new page shape, by guiding an image-generation model and then measuring its output. Use for mechanism diagrams, pathway maps, framework figures and flowcharts whose input gives the correct node and relation list and asks for wrong endpoints reconnected, reversed arrows turned round, activation/inhibition arrowheads corrected, or a landscape figure reflowed to portrait without dropping a node or label. Computes a collision-free reflow skeleton, then measures six invariants: relation fidelity as ordered pairs, node inventory, overlap/occlusion geometry, target orientation and aspect, layout-record versus image, file validity. Missing, reversed, extra and wrong-semantics arrows become separate repair instructions; unmeasured checks go to result.json uncertainty, never an invented pass. Never invents a relation, node or label. Not for deciding what a figure shows, discovering a mechanism, replotting from data, or relations not given."
---

# Arrow correction and layout reflow for relation diagrams

**This file is the complete contract.** The plan format, every error message and
what to do about it, and the deliverable shapes are all here. Do not open
`scripts/` or read the source: it costs requests and tells you nothing this
file does not.

## 1. What the machine does and what you do

| | who |
|---|---|
| Read the relation list and decide nothing about it | nobody — it is given |
| Decide which original arrows are wrong | the relation list, mechanically |
| Compute a collision-free skeleton for the target page | `genimage.py` |
| **Draw the figure** — shapes, type, strokes, arrowheads, colour | the image-generation model |
| Report what was actually drawn, as `layout.json` | you, reading the model's output |
| Measure the six invariants and write every deliverable | `finalize.py` |

The generative model does the generative work. Deterministic code does only
what it can *guarantee*: arithmetic on the relation list and on geometry, and
measurement of the result. **Do not replace the model with a hand-drawn
figure.** The task asks for a Skill that guides an AI to call a generating
model; the correctness guarantee comes from the verifier, not from avoiding the
model. If no image model is reachable, say so (§7) — a disclosed `blocked`
costs one dimension, a fake "completed" costs credibility on all four.

## 2. Hard rules

1. **Read `/input/case.json` first.** Its `output_contract` names every file
   you must deliver. If it is missing or unparseable, `prepare.py` falls back
   to the documented default (`figure.png`, `changes.md`) and says so in
   `brief.json` → copy that statement into `result.json` `uncertainty`. Never
   halt because a case file is absent: in this track a missing artifact scores
   zero, an honest partial does not.
2. **The input's relation list is the only authority.** Where the original
   figure disagrees with it, the list wins. Never add a relation because it
   looks biologically plausible, never drop one because it is awkward to route,
   and never infer a mechanism. This Skill does not discover science.
3. **Nothing may be deleted to make room.** Every node, every label, every
   relation survives the reflow. If the portrait page is too tight: taller
   canvas, smaller boxes, two short nodes side by side, shorter line routes —
   in that order. `node_inventory` exists to catch exactly this shortcut.
4. **Never invent content.** No new numbers, units, panel letters, captions,
   legend entries, sample sizes or annotations. Keep the original's wording
   verbatim. If the requested layout seems to need text you cannot see, say so
   in `uncertainty` and change only what you can see.
5. **No credentials.** This package contains none and needs none. If your
   environment has an image-model key it stays in your environment;
   `genimage.py` reports only which variable *names* are set.

## 3. The five steps

```
1  python3 "$SKILL_DIR/scripts/prepare.py"                 # read the case, write the plan + safety net
2  python3 "$SKILL_DIR/scripts/genimage.py" --brief <work>/brief.json
3  call your image model on <work>/gen_prompt.txt           # the generative step
4  write <work>/layout.json describing what it drew         # your judgement goes here
5  python3 "$SKILL_DIR/scripts/finalize.py" --brief <work>/brief.json \
        --layout <work>/layout.json --generated <the model's answer>
```

`$SKILL_DIR` is where this package is installed; if it is unset, call the
scripts by a path relative to this file. Every script prints JSON, writes its
output to files, and **exits 0 even when it reports a problem** — read the
JSON, not the exit code.

### Step 1 — `prepare.py`

Scans `/input` (override with `--input`), classifies every file **by content,
not by filename**, and writes:

* `<work>/brief.json` — the resolved contract with absolute destination paths,
  the original figure with size/orientation/sha256, the relation list flattened
  into a numbered table of ordered pairs with arrow semantics, the resolved
  target page shape *and the evidence for it*, and any blocking problem;
* `<work>/layout_template.json` — the skeleton for step 4, with every node name
  pre-filled from the relation list;
* the deliverables already, as a safety net: the contract's figure as a copy of
  the original, a change record stating that **no edit has been applied yet**,
  and `result.json` with `status: "blocked"`. If the run dies later, what is on
  disk is honest rather than absent.

Read `brief.json` → `target_layout.evidence` before trusting the page shape.
When the case text names both orientations ("把横版改成竖版") the later mention
is taken as the destination; that is a heuristic and it says so. If it is
wrong, re-run with `--target portrait|landscape --target-aspect W:H`.

Read `brief.json` → `blocking_problems`. Each one names what to find and
re-run with. None of them is a reason to stop producing deliverables.

### Step 2 — `genimage.py`

Lays the relation graph out for the target page by longest-path layering —
layer *k* holds the nodes whose longest chain from a source is *k*, so arrows
run down the page and the reading order follows the mechanism. Box widths come
from the label text (full width for CJK), rows are packed to fit, and every
horizontal leg of a long arrow runs in a strip that is provably empty, so a
skip-level arrow cannot cut through a node between its endpoints. Then it runs
its own skeleton through the step-5 geometry checks and tells you the result.

It writes:

* `<work>/gen_prompt.txt` — **the prompt to send, verbatim.** It already states
  the relation list with directions and semantics, the node list with exact
  spelling, the canvas size, the margin and font floor, the suggested
  coordinates, the arrowhead conventions, and the full preservation list. Do
  not rewrite it; append the case's own wording if something is missing.
* `<work>/layout_suggestion.json` — the skeleton, in the same shape as
  `layout.json`. **Start step 4 from this file**, not from a blank template.
* `<work>/gen_request.json` — `attach_this_image`, `save_the_answer_to`,
  `required_output_size`, `required_format`, the route probe, and
  `skeleton_self_check`.

Check `skeleton_self_check`: if `collision_free` is `false`, its `must_fix`
lines say which arrow or box is the problem. Fix the suggestion (usually: a
taller canvas) before spending a generation on it.

### Step 3 — the generative call

Your own image-generation / image-editing tool is the preferred route and this
package cannot see it. `gen_request.json` → `dispatch.generated` is `null`
whenever no scriptable route was configured — **that is your cue to call your
own tool**: attach `attach_this_image`, send the text of `prompt_file`, save
the answer to `save_the_answer_to`. See `docs/generative_routes.md` for the two
scriptable routes (`$IMAGE_EDIT_COMMAND`, a CLI named in the rules file) and
for what to do when there are none.

What you save must be the model's actual output, at the required size, in the
required format — never a copy of the input, never a file you drew yourself.

### Step 4 — write `layout.json`

This is the only step that needs your judgement, and it is the step the whole
verification rests on. Copy `layout_suggestion.json`, then **look at the image
the model returned and correct every coordinate it moved.**

```json
{
  "canvas": {"width": 1200, "height": 1600},
  "nodes": [
    {"name": "AMPK", "box": [546, 766, 654, 834],
     "label_box": [570, 790, 630, 812], "font_px": 22}
  ],
  "edges": [
    {"from": "AMPK", "to": "SREBP-1c", "type": "inhibition",
     "points": [[600, 834], [600, 1062]]},
    {"from": "High-fat diet", "to": "Hepatic lipogenesis", "type": "promotes",
     "label": "lipid load", "font_px": 17,
     "label_box": [96, 770, 206, 792],
     "points": [[424, 208], [87, 208], [87, 1392], [457, 1392]]}
  ],
  "text_blocks": [{"text": "b", "box": [60, 60, 84, 84], "font_px": 24}]
}
```

Field rules:

* `canvas` — the **real** pixel size of the file you saved. A mismatch fails
  `plan_image_consistency`, because every other coordinate is then in the
  wrong frame.
* `nodes[].name` — the node's visible text, spelled as the relation list spells
  it. Add `"aliases": [...]` if the figure legitimately shows a short form.
* `nodes[].box` — `[x0,y0,x1,y1]`, origin top-left. `label_box` is the
  rectangle the text occupies; `font_px` is its height.
* `edges[].from` / `to` — `from` is the node the arrow **tail** leaves, `to` is
  the node the **arrowhead touches**. Direction is carried entirely by this
  pair. Add `"bidirectional": true` only for a genuinely two-way relation.
* `edges[].type` — the arrow's meaning, in the case's own vocabulary.
  `activation` / `促进` / `promotes` compare equal; an unknown word is
  compared literally rather than silently dropped.
* `edges[].points` — the waypoints **as drawn**. Optional, and worth the
  effort: without it the checks for an arrow running through a node box,
  crossing a label, or crossing another arrow cannot run and are reported as
  unmeasured. A centre-to-centre line is deliberately *not* assumed, because
  that would report defects a correctly routed figure does not have.
* `text_blocks` — panel letters, titles, legend text: anything that occupies
  space and must not be covered.

Describe what is there. A `layout.json` that restates the input instead of the
figure makes every check below meaningless, and `plan_image_consistency` is
what catches it.

### Step 5 — `finalize.py`

Copies the model's image to the contract path (converting format if the names
differ, and disclosing that), measures the six invariants, and writes the
figure, the change record, `result.json` and `<work>/verdict.json`. Then read
`must_fix`.

## 4. The six invariants, and what each failure means

Each check is `pass` / `fail` / `warn` / `skipped`. **`fail` blocks. `warn`
does not block — it is routed into `result.json` `uncertainty`. `skipped` means
it could not be measured and is never counted as a pass.**

| check | fails when | what to do |
|---|---|---|
| `relation_fidelity` | the drawn edge set differs from the case's list as ordered pairs | the detail splits this into `missing_edges`, `reversed_edges`, `extra_edges`, `arrow_type_mismatch` and `direction_ambiguous`. Each line names the fix. A reversed arrow is reported as reversed, not as missing-plus-extra |
| `node_inventory` | a node in the relation list has no box | you dropped a node, almost certainly to make room. Rule 3. Add it back and make the canvas taller |
| `legibility` | boxes overlap, text is covered, an arrow runs through an unrelated box, an arrow crosses a label, or text is under the font floor | each line names the two objects and the overlap in pixels. Move one of them and regenerate |
| `layout_target` | the canvas is the wrong orientation or aspect, or a box is outside it | a box outside the canvas is content lost, which is rule 3 again. Resize, do not crop |
| `plan_image_consistency` | the figure is not the size `layout.json` declares, or a declared node box is blank in the figure | your `layout.json` does not describe your figure. Re-read the image and correct the coordinates — do not "fix" it by deleting the box |
| `figure_valid` | the file is missing, empty, truncated, the wrong format, or an SVG wrapping a full-canvas bitmap | re-save. A missing figure is the one failure that scores zero outright |

Advisories you will commonly see, which are **not** failures:

* **arrow–arrow crossings.** Normal in a dense relation diagram. Counted and
  disclosed, never failed. State the count in the change record.
* **arrows with no declared route.** The routing checks did not run for them.
  Add `points` if you want them measured.
* **boxes closer than the gap threshold**, or reaching into the margin.
  Tight-but-readable is a judgement call, so it is yours to make.
* **`arrow_type_undeclared`.** The relation list gives a meaning and your edge
  record does not. Add `type`; the figure may well be right.

### Repair loop

At most **3** repair attempts (`max_repair_rounds` in
`rules/layout_rules.yaml`), then deliver the honest partial. Each `finalize.py`
run rewrites every deliverable, so a complete and truthful set exists from the
first attempt onward. Budget: 64 model requests / 900 s / 16384 tokens per
response — a relation diagram should need 1–3 image calls, not 10.

Cheapest repairs first: a reversed arrow or a wrong arrowhead is usually one
regeneration with the offending line restated; an overlap is usually a taller
canvas, which `genimage.py --canvas WxH` will re-skeleton for you.

## 5. `result.json`

Written to `<output_root>/result.json` on **every** branch, with absolute
paths. It always contains `case_id`, every key the `output_contract` named, and:

* `status` — `completed` (all six measured and holding) / `partial`
  (deliverables written, something unresolved or unmeasurable) / `blocked`
  (no figure was generated);
* `method` — `generative-reflow`, `generative-reflow+manual-touchup` or
  `none`, with `method_note` saying in one line exactly what that means;
* `sources` — original figure, relation list, the generated image, each with
  sha256, plus an explicit statement that all scientific content came from the
  input;
* `uncertainty` — every advisory, every unmeasured check and every unresolved
  defect, in words. Never empty when something was skipped;
* `change_record` — the target layout, the relation and node counts, the
  figure placement with both hashes, and the artifact paths;
* `verification` — per-check status and message, `all_pass`, `verified`,
  `failed`, `unmeasured`, `must_fix`, and the command to reproduce it.

## 6. What the verification does and does not prove

Say this in the change record; it is in the template already.

**Proved:** the relation list was parsed and compared as ordered pairs; the
node inventory is complete; the declared geometry has no overlap, occlusion or
undersized text; the canvas is the requested shape; the saved file is the
declared size, contains ink in every declared node box, opens, and is the
contracted format.

**Not proved:** no OCR and no arrowhead detection are performed. Arrow
direction and semantics are checked against the structured record *you* wrote
about the figure, tied to the pixels only by canvas size and per-box ink. A
misspelling the image model introduced inside a box would not be caught. This
is stated plainly rather than papered over — and every number is reproducible
with `scripts/verify.py`.

## 7. When something is missing

| situation | behaviour |
|---|---|
| no `case.json` | documented default contract (`figure.png`, `changes.md`); disclosed in `uncertainty` |
| no relation list found | `brief.json.blocking_problems` says what to look for. Find it; **never guess the relations** |
| no original figure found | blocking problem. Find it. Do not draw a replacement from imagination |
| target page shape unreadable | `layout_target` records `skipped` with the canvas it saw; pass `--target` |
| no image model reachable | `finalize.py --no-generation` → `status: blocked`, the figure is the untouched original, the change record says so |
| no `layout.json` | the figure is delivered, four checks record `skipped`, `status` is `partial`, and `uncertainty` says it went out unverified |
| Pillow or numpy absent | `plan_image_consistency` is `skipped` and `figure_valid` falls back to magic bytes; geometry still runs, `status` is at best `partial`, reason in `uncertainty` |
| the contract asks for SVG | `figure_valid` parses it and rejects a smuggled full-canvas bitmap; the ink probe records `skipped` |

## 8. Out of scope

Deciding what a figure should show; discovering or judging a mechanism;
replotting a chart from its underlying data; whole-figure restyling; grouped
text and multilingual typesetting; and any case where the correct relations are
not supplied by the input.
