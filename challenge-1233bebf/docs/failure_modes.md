# Failure modes, and which check catches each

Ordered by how often they decide the outcome. Each row names the check that
fires, what the message tells you, and the cheapest repair.

## The arrows

| failure | caught by | repair |
|---|---|---|
| An arrow points the wrong way | `relation_fidelity` → `reversed_edges` | one regeneration with that line restated. The message names which end the arrowhead belongs on. Reported as *reversed*, not as missing-plus-extra, because the repair differs: the line is in the right place |
| An arrow connects the wrong object | `relation_fidelity` → `missing_edges` plus `extra_edges` | re-route; the two lists together tell you what to detach and where to attach it |
| An inhibition drawn with a triangular arrowhead | `relation_fidelity` → `arrow_type_mismatch` | change the arrowhead only. See the vocabulary table in `docs/reflow_recipes.md` §5 |
| A one-way relation drawn with two arrowheads | `relation_fidelity` → `direction_ambiguous` | remove one arrowhead. A reader cannot tell the direction from a double-headed arrow, so this is a failure, not an advisory |
| An arrow attached to something that is not a node | `relation_fidelity` → `unknown_endpoints` | usually a spelling drift between the figure and the relation list. Add an `aliases` entry if the short form is deliberate |
| The arrow semantics are right in the figure but absent from `layout.json` | `relation_fidelity` → `arrow_type_undeclared` (**warn**) | add `type` to the edge record. The figure is probably fine, so this does not block |

## The reflow

| failure | caught by | repair |
|---|---|---|
| A node dropped to make room | `node_inventory` → `missing_nodes` | add it back, then §2 of `docs/reflow_recipes.md`. This is the shortcut the task explicitly forbids and the most expensive single mistake available |
| Two boxes overlapping | `legibility` → `node_box_overlaps` | the message gives the overlap in pixels; move one box by at least that |
| A label covered by a box | `legibility` → `text_under_node_box` | move the text, or the box |
| An arrow running through a node it does not connect to | `legibility` → `arrow_through_unrelated_node` | route it through the empty strips, `docs/reflow_recipes.md` §3. A reader reads this as a connection, so it is a relation error disguised as a layout error |
| An arrow crossing a text label | `legibility` → `arrow_crosses_text` | move the text off the line, or put a white halo behind it. The arrow's **own** label is excluded from this check: an edge label rides its own line, and flagging it would be a false alarm on a correct figure |
| Text too small to read | `legibility` → `fonts_below_minimum` | raise the font; if that no longer fits, the canvas is too short |
| Still landscape, or the wrong aspect | `layout_target` | the message does the arithmetic and gives you two candidate canvas sizes |
| Content pushed off the canvas | `layout_target` → `boxes_outside_canvas` | resize the canvas. Never crop: content outside the canvas is content lost, which is the same violation as dropping a node |
| Content inside the margin band | `layout_target` (**warn**) | tighten if you can; otherwise state it |

## The record and the file

| failure | caught by | repair |
|---|---|---|
| `layout.json` describes a different image than the one saved | `plan_image_consistency` → `size_matches` false | correct the canvas in `layout.json`, or re-render at the declared size. Everything else measured is in the wrong frame until this is fixed |
| `layout.json` puts a node where the figure is blank | `plan_image_consistency` → `blank_node_boxes` | re-read the image and correct the coordinates. Do **not** "fix" it by deleting the node from the record — that converts a reporting error into a content error |
| The figure is missing | `figure_valid` | write it. This is the only failure that scores zero outright rather than partially |
| The figure is truncated or not an image | `figure_valid` | re-save |
| An SVG that is really a bitmap in a wrapper | `figure_valid` | emit real vector elements |
| The model returned JPEG and the contract wants PNG | handled, not failed | `finalize.py` re-encodes without resampling and discloses it |

## Failures of this Skill itself, that it will tell you about

| situation | what happens |
|---|---|
| The relation list is in a shape the parser does not recognise | `brief.json` → `relation_parse_warnings` names each entry it could not read, and `relation_fidelity` records `skipped` rather than passing an empty comparison. Never let a skipped relation check be reported as verified |
| The case's target page shape is not stated in words the parser knows | `layout_target` records `skipped` and prints the canvas it saw. Pass `--target` |
| Both orientations appear in the case text | the later mention is taken as the destination, and `target_layout.evidence` says so in as many words. Check it; override with `--target` |
| No `case.json` | the documented default contract is used and disclosed |
| Pillow or numpy absent | `plan_image_consistency` records `skipped`, `figure_valid` falls back to magic bytes, geometry still runs in full, and `status` is at best `partial` |
| Arrows with no declared route | the routing checks do not run for those arrows and say so. A centre-to-centre line is deliberately not assumed |

## What is deliberately not checked

* **Text content inside a box.** No OCR. A spelling the image model mangled
  would pass every check here. A human glance at the figure is still required,
  and `changes.md` says so in its own "what this does not prove" section.
* **Arrowhead shape in pixels.** No arrowhead detection. Direction and
  semantics are checked against the record you wrote about the figure, tied to
  the pixels by canvas size and per-box ink presence only.
* **Colour and style fidelity to the original.** Instructed in the prompt, not
  measured. Claiming otherwise would be a fabricated check.
* **Whether the relations are scientifically correct.** They come from the
  input and are never second-guessed. That is the task's own boundary.
