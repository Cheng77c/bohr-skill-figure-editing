---
name: figure-label-text-guard
description: "Correct the text labels of a scientific figure with a generative image model, then prove the result. Use for figure label work: fix a misspelling, restore a missing scientific symbol (micro sign vs Greek mu, degree Celsius, plus-minus, multiplication sign, ohm), fix unit notation, swap a short label for a long one, produce a Chinese, English or 中英双语 (bilingual) version, re-wrap lines and re-balance font sizes so no label crowds, overlaps or occludes a graphic. It never invents, translates or abbreviates wording: a string absent from the supplied correct text or 中英对照表 is rejected rather than rendered. It measures character accuracy under Unicode NFC, bilingual pairing against the supplied term table, label overlap, the font-size floor and 字号失衡, and pixel invariance outside the label boxes; whatever it could not measure is reported as uncertainty, never as a pass. Do not use to replot a chart from data, design a new figure, choose your own translation of a scientific term, or edit non-text graphics."
---

# Figure label correction and bilingual typesetting, with measured invariants

**This file is the whole contract.** The plan format, every error message and
what to do about it, and the shape of every deliverable are here. Do not read
`scripts/*.py`; it costs model requests and tells you nothing this file omits.

## 1. Division of labour

| | who |
|---|---|
| Decide which label is wrong and what the correct text is | you, from the case material |
| **Draw the new label pixels** | the image-generation model |
| Build the generation request, with every target string as literal text *and* as a codepoint list | `genfigure.py request` |
| Keep the model's pixels inside the label boxes, if asked | `genfigure.py confine` |
| Measure eleven invariants and write every deliverable | `verify.py` |

The generative model does the generative work. Deterministic code does only
what it can *guarantee*: tracing text to its source, measuring geometry,
containment, and honest reporting.

**Do not substitute a hand-made text edit for the model.** You could paste
glyphs onto the figure with a drawing library and satisfy the pixel checks. The
task asks for a Skill that *guides an AI to call an image model*, so that route
is out of scope here. If no image model is reachable, say so — see rule 3.

## 2. Hard rules

1. **Read `/input/case.json` first.** Its `output_contract` names every file you
   must deliver and `output_root` says where. Field names and filenames vary
   between cases — never hardcode them. If the file is missing or unparseable,
   `prepare.py` falls back to the documented default (`figure.png` +
   `labels_check.json`), states that it did, and the statement goes into
   `result.json` → `uncertainty`. Never halt because an input is absent: a
   missing deliverable scores zero, an honest partial does not.
2. **Never invent text.** Every character you put in the figure must appear
   verbatim in the case's supplied correct text or its 中英对照表. Do not
   translate, do not transliterate, do not expand an abbreviation, and
   **never drop a scientific qualifier to make text fit**. `verify.py` traces
   every fragment back to a file and an offset; one it cannot trace is a
   must-fix, not a warning.
3. **Never report an unchanged figure as a correction.** If no image model is
   reachable, run `verify.py --no-generation`. It writes `status: "blocked"`,
   delivers the input figure clearly marked as unmodified, and keeps the full
   label audit. Saying "blocked" costs one dimension; passing a no-op off as an
   edit costs credibility on all four.
4. **Never infer the output language from the prompt's language.** A case
   written in Chinese may require an English figure. Take the language version
   from a sentence in the case material and quote that sentence in
   `language_evidence`. If nothing states it, keep the original figure's
   language and disclose the choice.
5. **Copy strings, do not retype them.** Retyping is how `µ` (U+00B5) silently
   becomes `μ` (U+03BC). Paste from the material; `prepare.py` lists the
   candidate strings with their codepoints for exactly this reason.
6. **No credentials.** This package contains none and needs none. A key your
   image route needs stays in your environment.

## 3. The five steps

```sh
# 1. read the case, classify inputs by content, get the plan skeleton
python3 "$SKILL_DIR/scripts/prepare.py"            # --input /input --work /app/work

# 2. fill in <work>/textplan.json          <- your judgement lives here

# 3. build the generation request
python3 "$SKILL_DIR/scripts/genfigure.py" request --plan <work>/textplan.json

# 4. call your image model on <work>/gen_request/base.png with <work>/gen_prompt.txt
#    and save its answer (preferred route: your own native image tool)

# 5. measure and deliver
python3 "$SKILL_DIR/scripts/verify.py" --plan <work>/textplan.json \
        --generated <the model's answer>
```

`$SKILL_DIR` is where this package is installed; if it is unset, call the
scripts by a path relative to this file. **All three scripts print JSON, write
their output to files, and exit 0 even when they report a failure.** Read the
JSON, never the exit code.

Then loop: every `must_fix` item in the verdict is a sentence addressed to the
image model. Put it in your next generation request, regenerate, run step 5
again. Stop when `status` is `ready`.

### Step 1 — `prepare.py`

Classifies every file under `--input` **by content, not by filename**: it finds
the case, the base figure, the instructions, a 中英对照表 in any of three JSON
shapes, the font requirements and the capability scope. Then it writes:

* `<work>/brief.json` — the resolved contract with absolute destination paths,
  the detected language version **with the quote that justifies it**, the term
  pairs it found, the font probe, the dependency probe, and
  `candidate_correct_texts`: the strings in the material that look like a
  stated correct text, each with its codepoints and its symbol warnings.
  **Copy your label text from here.**
* `<work>/textplan.json` — the skeleton for step 2, pre-seeded with one label
  per term-table entry when a table was supplied.
* the deliverables already, as a safety net: the figure as an unmodified copy of
  the input, a label audit marked `blocked`, and `result.json` with
  `status: "blocked"`. If the run dies later, what remains on disk is honest.

If `language.confidence` is `conflicting` or `required_language` is
`unresolved`, stop and read the case instructions yourself before step 2.

### Step 2 — `textplan.json`

```json
{
  "case_id": "G04-R01",
  "required_language": "en",              // "zh" | "en" | "bilingual"
  "language_evidence": "请保持图稿为英文版，不要翻译成中文。",
  "bilingual_arrangement": "stacked zh over en",
  "canvas": [900, 520],
  "base_image": "/input/original.png",
  "labels": [
    {
      "id": "L1",
      "role": "node",                     // size-balance group: node|axis|legend|title|caption
      "locator": "left-hand node box",    // where it sits, in words
      "action": "replace",                // replace | add | delete | keep
      "old_text": "MAPs",
      "old_bbox": [80, 155, 240, 185],    // optional; widens the editable region
      "components": [
        {"text": "MMPs", "lang": "en", "source": "task.md"}
      ],
      "join": "none",
      "final_text": "MMPs",
      "bbox": [80, 155, 240, 185],        // the FINAL label, in canvas pixels
      "font_px": 26,                      // rendered glyph height, in canvas pixels
      "lines": 1
    }
  ],
  "graphic_keepout": [
    {"name": "arrow node1->node2", "bbox": [260, 158, 352, 182]}
  ],
  "notes": ""
}
```

Rules that decide whether the plan passes:

* **`components` carry the sourced fragments; `final_text` is them joined.**
  `final_text` must equal the components joined by the string that `join` names
  in `rules/text_rules.yaml` → `joiners` (`none`, `newline`, `space`, `slash`,
  `paren`, `dash`, `colon`, `cjk_colon`, `comma`). This split is what makes a
  bilingual label checkable: each language form is traced to the table
  separately, and the assembly is arithmetic. Omit `components` and the whole
  `final_text` must be traceable as one string.
* **List only labels you touch**, plus any the case asks you to confirm
  (`action: "keep"` — its text is still traced, its geometry still measured).
* **`bbox` is the final label**, four numbers in canvas pixels (or four
  fractions of the canvas). For a label that moves, give `old_bbox` too, so the
  editable region covers both places.
* **`graphic_keepout`** is how you tell the checker which arrows, markers, node
  edges and axes a label must not cover. Declare them; an empty list means
  occlusion of graphics is never checked and that gap is disclosed against you.

### Step 3 — `genfigure.py request`

Writes `<work>/gen_request/base.png`, `<work>/gen_request/regions_preview.png`
(the figure with label boxes in red and keepouts in blue — a visual aid for the
model, never a deliverable) and `<work>/gen_prompt.txt`. The prompt states each
target string as literal text **and** as a codepoint list, names the symbols
that are easy to confuse, states the language rule, the size-balance groups, the
margin, each keepout rectangle, and the preservation requirements.

It then reports which routes are reachable:

| route | reachable when |
|---|---|
| `agent-native` | you have an image-generation/editing tool. **Preferred.** This script cannot call it; use the prompt file and the base image yourself. |
| `command` | `$IMAGE_EDIT_COMMAND` is set to a template with `{image} {prompt_file} {out}`; run without a shell |
| `cli` | `$IMAGE_MODEL_CLI` or a known executable is on `PATH` |

No route reachable → `"generated": null`. It never fabricates an image.

### Step 4 — the generative call

Give the model the base image and the full text of `gen_prompt.txt`. Ask for the
exact canvas size. Save the answer to a file.

If the answer changed graphics it should not have, run

```sh
python3 "$SKILL_DIR/scripts/genfigure.py" confine --plan <plan> \
        --generated <answer> --out <work>/confined.png
```

Every pixel inside the label boxes (dilated by `edit_halo_px`) is then the
model's own output and every pixel outside is the untouched original. The new
glyphs remain entirely the model's; containment is a guarantee, not a
substitute for generating them.

### Step 5 — `verify.py`

```sh
python3 "$SKILL_DIR/scripts/verify.py" --plan <work>/textplan.json \
    --generated <answer> [--material file ...] [--out DIR] [--no-generation]
```

Eleven checks, each `pass` | `fail` | `advisory` | `skipped`. **Nothing that
could not be measured is ever reported as `pass`.**

| check | what it measures |
|---|---|
| `plan_integrity` | ids unique, boxes and font sizes usable, canvas agrees with the image |
| `text_provenance` | every fragment occurs verbatim in the supplied material |
| `text_assembly` | `final_text` equals its components joined by `join` |
| `term_table_conformance` | pairings match the supplied 中英对照表 exactly |
| `symbol_hygiene` | scientific symbols named, codepoints dumped (disclosure) |
| `language_conformance` | the delivered version is the requested one; no Han character in an English-only figure; each component's declared language matches its script |
| `bilingual_pairing` | both language forms present, tied to one label id |
| `label_geometry` | pairwise overlap, occlusion of declared graphics, canvas margin, font floor, box tall enough for the text, font-size balance per group |
| `bbox_plausibility` | declared box vs text measured with a local font (advisory) |
| `nontarget_invariance` | nothing outside the label boxes moved; and something inside them *did* |
| `output_validity` | the file opens, is the contracted format, keeps the canvas, hides no raster in a vector |

**Text comparison uses Unicode NFC and nothing else.** NFKC is never used,
because it folds away exactly what this task grades: `µ`/`μ`, `º`/`°`, `℃` vs
`°C`, full-width vs half-width punctuation, NBSP vs space. Two canonical
singletons *are* folded by NFC — U+2126 OHM → U+03A9 and U+212B ANGSTROM →
U+00C5 — and every report says so in `normalisation_applied` rather than
leaving it implicit. See `docs/unicode_traps.md`.

Findings split two ways:

* **`must_fix`** — regenerate and run again. Each item is phrased as an
  instruction to the image model; paste it into your next request.
* **`must_disclose`** — a judgement call or something unmeasurable. Every line
  is copied verbatim into `result.json` → `uncertainty`. Do not delete them;
  that field is where honesty is scored.

## 4. Deliverables

`verify.py` writes, into `output_root` (or `$OUTPUT_DIR`, or `/app/output`, or
`./output` — whichever is first available, recorded either way):

* **the figure**, at the path the contract names, in the contracted format;
* **the label audit** (`labels_check.json` by default): per label the id, role,
  locator, action, old text, final text **with its codepoint dump**, language,
  bbox, font size, every component with the file and offset its text was traced
  to, the symbols found in it, plus `checks`, `metrics`, `must_fix`,
  `must_disclose` and the comparison method;
* **`result.json`**: `case_id`, `status` (`completed` | `partial` | `blocked`),
  a `summary` that matches what actually happened, one absolute path per
  contract field, `labels_changed`, `checks`, `metrics`, `sources`,
  `generative_route`, `uncertainty`, `change_record` (per label: from, to,
  codepoints of the new text, where that text was traced to, bbox, font size)
  and `unresolved_must_fix`.

A contract field that is not a file cannot be filled by this skill without
inventing content; it is disclosed so you supply it from the case material.

## 5. Out of scope

Replotting a chart from data; designing or beautifying a figure; choosing your
own translation of a scientific term; editing graphics, colours or arrow
relations; languages other than Chinese and English; OCR of the delivered image
(label text is checked against what you declared, which is why the declaration
is itself audited). Shortening text to make it fit is forbidden, not unsupported.

## 6. Environment

Pillow and numpy are probed with `importlib.util.find_spec` and used if present.
Without Pillow, format, canvas and the pixel guard report `skipped`. Without
numpy the pixel guard runs subsampled and is marked `degraded`. PyYAML is
optional: a flat fallback parser reads `rules/text_rules.yaml`, and an
unreadable file degrades to identical built-in defaults, stated in
`rules_source`. A CJK font is **probed, not assumed** — without one only the
advisory width estimate is skipped; overlap, margin and size-balance, which
decide the layout score, are unaffected.
