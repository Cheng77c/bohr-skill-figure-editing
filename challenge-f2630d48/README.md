# figure-label-text-guard

A reusable Skill that guides an AI agent to correct the **text labels** of a
scientific figure with a generative image model — fixing spelling, scientific
symbols and unit notation, swapping short labels for long ones, and producing
Chinese, English or 中英双语 versions — and then *measures* the result instead
of asserting it.

Entry point: **`SKILL.md`**. It is the complete operating contract; the scripts
need no reading.

## Layout

```
SKILL.md                   the contract: steps, plan format, every check, deliverables
SUBMISSION.md              competition submission note (好任务 / 好作品 / 好效果)
README.md                  this file
rules/text_rules.yaml      every measurement threshold, with the reasoning for each number
scripts/textlib.py         shared library: NFC comparison, confusable classification,
                           provenance search, geometry, font and dependency probes
scripts/prepare.py         stage 1: read the case, classify inputs by content, plan
                           skeleton, honest safety-net deliverables
scripts/genfigure.py       stage 2: build the generation request and dispatch it;
                           `confine` keeps the model's pixels inside the label boxes
scripts/verify.py          stage 3: measure eleven invariants, write every deliverable
docs/unicode_traps.md      why the comparison is NFC and nothing else
docs/bilingual_layout.md   long labels, bilingual arrangement, the geometry thresholds
docs/failure_modes.md      each failure mode and the named check that stops it
```

## Usage

```sh
python3 "$SKILL_DIR/scripts/prepare.py"                                   # 1
#   fill in <work>/textplan.json                                          # 2
python3 "$SKILL_DIR/scripts/genfigure.py" request --plan <work>/textplan.json   # 3
#   call your image model on gen_request/base.png with gen_prompt.txt     # 4
python3 "$SKILL_DIR/scripts/verify.py" --plan <work>/textplan.json \
        --generated <answer>                                              # 5
```

All three scripts print JSON, write their findings to files, and **exit 0 even
when they report a failure**. Read the JSON.

## Design commitments

* **The generative model does the generative work.** Deterministic code builds
  the request, confines the answer to the label boxes if asked, and measures.
  It never draws a glyph.
* **Never invent.** Every character in the figure must be traceable, verbatim,
  to a file the case supplied. The trace — file and offset — is in the
  deliverable.
* **Unicode NFC, never NFKC.** NFKC would merge `µ`/`μ`, `º`/`°`, `℃`/`°C`,
  full-width/half-width and NBSP/space, which is exactly what this task grades.
  The two canonical singletons NFC *does* fold are named in every report.
* **A check that fires on correct input is worse than no check.** Every
  invariant was built against a correct input and an incorrect one; see
  `SUBMISSION.md` → 好效果 for the measured behaviour of each.
* **Unmeasurable is not pass.** `skipped` and `advisory` are distinct states and
  both route into `result.json` → `uncertainty`.
* **No credentials, anywhere.** None stored, none printed, none read.

## Requirements

Python 3.8+. Pillow and numpy are used if present and probed with
`importlib.util.find_spec`; PyYAML is optional. A CJK font is probed, never
assumed. Every absence degrades to a stated, narrower result rather than a
failure or a guess.

## Out of scope

Replotting from data; figure design or beautification; choosing your own
translation of a scientific term; editing graphics, colours or arrow relations;
languages beyond Chinese and English; OCR of the delivered image. Shortening
text to make it fit is forbidden, not merely unsupported.
