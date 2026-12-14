# The failure modes this Skill is built against

The task statement names the ways a local figure edit goes wrong. Each row
below names the mechanism that stops it, by file and function, and whether that
mechanism is a **blocking gate**, a **disclosure**, or a **structural
guarantee** (something that cannot go wrong because of how the pixels flow).

| failure named in the task | mechanism | kind |
|---|---|---|
| "本来只想换一个对象的颜色…其他区域却跟着变了" — the model changes more than the target | `editlib.composite()` writes only inside `target ∧ ¬protect`, with alpha exactly 0 outside the mask and untouched pixels snapped back to the base bytes | structural guarantee |
| the same, when a human or another tool produced the figure | `verify.check_pixel_guard` — `changed_outside_target_px` and `changed_inside_protect_px` must both be 0 | blocking gate |
| a protected object *inside* the target region is altered | `protect_regions` are subtracted from the target before anything is composited; overlap is reported as `effective_edit_area` | guarantee + disclosure |
| "连续修改几轮后…选错底图" — the wrong base version is edited | `verify.check_inheritance` compares the edited image's sha256 against the version the input declared | blocking gate |
| "把前面已经确认的修改结果弄丢" — an earlier confirmed round is dropped | `edit_manifest.json` records each round's `output_sha256`; round N's base must hash to round N−1's output | blocking gate |
| the edit silently did not happen and is reported as done | `verify.check_target_changed` — zero changed pixels inside the editable region is a failure at any threshold | blocking gate |
| the edit happened but is suspiciously small | the same check, below `min_target_changed_frac` (2%) | disclosure, never blocking |
| the deliverable is the wrong size, format, or truncated | `verify.check_figure_valid` — full decode, format vs contract extension, canvas vs base | blocking gate |
| a raster smuggled into a vector deliverable | `editlib.svg_report` — an `<image>` covering ≥50% of an SVG canvas | blocking gate |
| a visible seam at the edit boundary | the model is given a context margin and told to reproduce it; the composite is feathered *inside* the mask only | guarantee + prompt |
| "不得凭空捏造或恢复原图中不存在的真实实验细节" | the prompt forbids new data points, numbers, units, axis values, labels and captions; `SKILL.md` rule 4 repeats it | prompt + instruction |
| the wrong region is selected from a verbal description | `gen_input/region_outlined.png` previews the selection before a generation call is spent; out-of-canvas coordinates are rejected with the clamped box | disclosure |
| the run ends with no artifact | `prepare.py` writes the figure, change record and `result.json` before any model call; every later branch rewrites them | guarantee |
| no image model is reachable | `--no-generation` → `status: blocked` with an untouched figure and a change record headed *NOT YET EDITED* | honest degradation |
| Pillow or numpy absent | every affected check records `skipped`; `verified` is false; `status` is at best `partial` | honest degradation |

## Deliberate non-gates

Three things are measured but never block, because blocking them would mean
rejecting a correct deliverable:

1. **A small edit.** Under 2% of the editable region changing is normal for a
   thin stroke or a single marker. It is disclosed with the exact fraction.
2. **A protect region overlapping the target.** This is the intended way to say
   "change the legend box but not its text". It is disclosed with the effective
   pixel count so a reviewer knows the protected sub-area was held deliberately.
3. **A resampled model answer.** When the model returns a different size, the
   crop is resized to realign and the resampling is disclosed, because the
   alternative — rejecting the answer — costs a generation call to fix a
   cosmetic softness.

## The rule for adding a gate

A check may block only when all four hold: it measures a property of the
deliverable rather than inferring content correctness; it has been run against
a known-correct deliverable in the full pipeline with zero false alarms; its
message is an instruction ("re-run finalize.py", "fix these coordinates"), not
a diagnosis ("this looks wrong"); and it records `skipped` when it has no
measurement, never `pass`. `Verdict.verified` exists precisely so that a run
where everything was `skipped` cannot read as a run where everything passed.
