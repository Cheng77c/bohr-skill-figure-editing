# relation-diagram-reflow-guard

Correct the arrows in an existing scientific relation diagram and re-lay it out
for a new page shape — by calling an image-generation model, then measuring
what it produced against the case's relation list and against geometry.

Entry point: **`SKILL.md`**. It is the complete contract; you should not need
to read any script source.

## Five steps

```sh
python3 "$SKILL_DIR/scripts/prepare.py"                                 # 1
python3 "$SKILL_DIR/scripts/genimage.py" --brief <work>/brief.json      # 2
# 3  call your image model on <work>/gen_prompt.txt, attaching the original
# 4  write <work>/layout.json describing what it actually drew
python3 "$SKILL_DIR/scripts/finalize.py" --brief <work>/brief.json \
        --layout <work>/layout.json --generated <the model's answer>     # 5
```

Every script prints JSON, writes its results to files, and **exits 0 even when
it reports a problem.** Read the JSON, not the exit code.

No image model reachable? `finalize.py --no-generation` writes an honest
`status: "blocked"` set rather than passing off the untouched original as a
finished re-layout.

## Layout

| path | what it is |
|---|---|
| `SKILL.md` | the contract: steps, `layout.json` fields, every failure message and its fix, `result.json` shape, degradation behaviour |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果 — task choice, design, and what was actually verified |
| `scripts/relmap.py` | shared library: content-based input discovery, relation-list parsing, geometry, pixel probes, verdict record |
| `scripts/prepare.py` | step 1 — read the case, write the plan, and write an honest safety-net set of deliverables up front |
| `scripts/genimage.py` | step 2 — compute and self-check the portrait reflow skeleton, write the verbatim prompt, probe the generative routes |
| `scripts/verify.py` | the six invariants. Usable standalone on any relations + `layout.json` + figure |
| `scripts/finalize.py` | step 5 — place the figure, measure, write `changes.md` and `result.json` |
| `rules/layout_rules.yaml` | every threshold, each with the reason for its value |
| `docs/reflow_recipes.md` | how to turn a landscape relation diagram into a portrait one |
| `docs/generative_routes.md` | how the image model gets called, and what to do when it cannot be |
| `docs/failure_modes.md` | failure → the check that catches it → the cheapest repair |

## Standalone verification

`verify.py` does not depend on anything this Skill produced:

```sh
python3 "$SKILL_DIR/scripts/verify.py" \
    --relations <the case's relation list> \
    --layout    <layout.json> \
    --figure    <the figure> \
    --target    portrait --target-aspect 3:4
```

Omit `--figure` for a free structural pre-check before spending a generation.

## Requirements

Python 3.8+. Pillow and numpy are **optional**, probed with
`importlib.util.find_spec`; without them the two pixel-level checks record
`skipped` (never `pass`), the four geometric ones run in full, and `status`
caps at `partial` with the reason stated in `result.json` `uncertainty`.
PyYAML is optional too — a small flat-YAML reader handles the rules file
without it.

## What this does not do

No OCR, no arrowhead detection in pixels, no colour-fidelity measurement, and
no judgement about whether the relations are scientifically right — they come
from the input and are never second-guessed. `SKILL.md` §6 states the boundary
in full, and every generated `changes.md` repeats it.
