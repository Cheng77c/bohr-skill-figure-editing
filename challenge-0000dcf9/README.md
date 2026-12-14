# local-figure-edit-guard

A reusable Skill for **局部修改与连续版本保护**: it guides an AI agent to call a
generative image model on one specified region of a scientific figure, then
proves — pixel by pixel — that nothing else moved and that this round was built
on the version it was supposed to be built on.

Start with `SKILL.md`. This file is the map.

## Contents

| file | role |
|---|---|
| `SKILL.md` | the agent-facing contract: five steps, the plan format, every error and its repair instruction. Self-contained; the agent never needs to read the code |
| `SUBMISSION.md` | 好任务 / 好作品 / 好效果 for the reviewer, with the measured verification results |
| `scripts/prepare.py` | stage 1: resolve the case, the inputs and the base version; emit a paste-able plan skeleton and an honest safety-net deliverable set |
| `scripts/genimage.py` | stage 2: crop the region with context, write the generation prompt, report and dispatch generative routes |
| `scripts/finalize.py` | stage 3: composite the model's answer through the protection mask, verify, write every deliverable |
| `scripts/verify.py` | the four invariants, standalone — runs on any base/output pair, including figures this Skill did not produce |
| `scripts/editlib.py` | shared deterministic primitives: discovery, masks, compositing, measurement, the verdict object |
| `rules/edit_rules.yaml` | every threshold, with its rationale, plus route configuration |
| `docs/generative_routes.md` | exactly how the image model is reached, and what happens when it is not |
| `docs/reusable_modules.md` | standalone commands with real output |
| `docs/failure_modes.md` | each failure the task names → the mechanism that stops it |

12 UTF-8 text files. Dependencies: Pillow and numpy, both probed at runtime
with `importlib.util.find_spec` and degraded to `skipped` checks when absent.
PyYAML is optional (built-in defaults apply without it). No network access is
required, and the package contains no credential of any kind.

## The design decision worth stating up front

Deterministic Pillow/numpy region edits would make "不该改的地方保持原样"
trivially perfect without ever calling an image model. This package does not do
that, because the task says twice that the Skill's purpose is to guide an AI to
call a generative image model, and a package that quietly replaced the method
would be measuring a proxy rather than solving the problem.

So the split is: **generative where the task asks for generative, deterministic
where it buys a guarantee.** The image model invents the new pixels for the
target region. Deterministic code then composites them through the editable
mask — `target_regions` minus `protect_regions` — so every other pixel keeps
the base image's exact bytes, and verifies four invariants before any success
is reported.

This is not a hedge. It is the only arrangement where the protection claim is a
*guarantee* rather than a hope: generative models do not honour "change nothing
else", and in the verification run below one altered 93% of the crop it was
given, including the protected legend text.

## The four invariants

| check | asks |
|---|---|
| `pixel_guard` | did any pixel change outside the target region, or inside a protected one? Must be 0 |
| `target_changed` | did the target actually change? A no-op claimed as a success is the worst failure here |
| `inheritance` | is this round's base the version the input named, and does it hash to round N−1's confirmed output? |
| `figure_valid` | does the deliverable decode, in the contract's format, at the base canvas size, with no bitmap smuggled into a vector? |

They return a verdict **in a file at exit 0**. Messages are repair instructions
addressed to the model ("re-run finalize.py so the pixels go through the mask",
"fix these coordinates in editplan.json"), not diagnostics. Must-fix items block
the `completed` status; must-disclose items never block and are copied verbatim
into `result.json` `uncertainty`. A check with no measurement records `skipped`,
and `verified` is false whenever any core invariant was skipped — "not measured"
can never read as "verified".

## Quick start

```
python3 scripts/prepare.py                                  # read the case, pick the base
#   fill in <work>/editplan.json
python3 scripts/genimage.py --plan <work>/editplan.json     # crop + prompt + routes
#   call your image model on <work>/gen_input/region.png with <work>/gen_prompt.txt
python3 scripts/finalize.py --plan <work>/editplan.json --generated <answer>
```

Deliverables land at `OUTPUT_DIR` → `case.json:output_root` → `/app/output` →
`./output`, in that order, with absolute paths written into `result.json` on
every branch including the blocked one.

## Out of scope

Grouped-text and multilingual layout (G04), replotting a chart from its
underlying data, whole-figure restyling, deciding what a figure should show,
and inventing any experimental content not visible in the base image.

## Known limits

* The pixel invariants need two rasters at one DPI. For a vector deliverable
  they record `skipped`, and only `figure_valid` and `inheritance` are measured.
* Region selection is the agent's judgement. The Skill makes a wrong selection
  *visible* (an outlined preview before the call, the offending bbox after it)
  but cannot make it correct.
* Round-to-round continuity is verified from `edit_manifest.json`. If an earlier
  round ran outside this Skill and left no manifest, continuity is recorded as
  unverified rather than assumed.
* Verification was done on a synthetic figure built for the purpose and on a
  simulated model answer; the organiser's own case images are not published, so
  no claim is made about them.
