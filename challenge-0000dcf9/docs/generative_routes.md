# How the generative model is reached, and what happens when it is not

This Skill's method is generative: an image-generation model invents the new
pixels for the target region. The deterministic code around it exists to make
that call *containable* and *checkable*, not to replace it. This page says
exactly how the call is wired, because "call a generative model" is the part a
reusable Skill most often leaves vague.

## The routes, in preference order

`scripts/genimage.py` reports all four in its `routes` array every run, with
the evidence for each.

### 1. `agent-native` — your own image tool (preferred)

The harness agent that loads this Skill normally has its own image-generation
or image-editing tool. No script can invoke that for you, so `genimage.py`
prepares the request and hands it over:

| what | where |
|---|---|
| image to send | `<work>/gen_input/region.png` |
| extra material to attach | the `reference_assets` paths it echoes |
| prompt to send verbatim | `<work>/gen_prompt.txt` |
| where to save the answer | `<work>/gen/round<N>_generated.png` |

Then: `finalize.py --plan <plan> --generated <that file>`.

Reported as `"reachable": "caller-decides"` — this package will not claim a
capability it cannot observe.

### 2. `command` — `$IMAGE_EDIT_COMMAND`

A command template the environment sets, for example:

```
export IMAGE_EDIT_COMMAND='my-image-tool edit --in {image} --prompt-file {prompt_file} --out {out}'
```

Placeholders: `{image}` `{prompt_file}` `{mask}` `{out}`. The template is split
with `shlex` and run **without a shell**. The call carries whatever credentials
that command finds in its own environment; this package neither supplies,
reads, logs nor stores any. An HTTP endpoint is reachable this way too — point
the template at `curl` — which is why no bespoke HTTP client is shipped.

### 3. `cli` — a named executable

`rules/edit_rules.yaml: cli_candidates` (empty by default, on purpose: the
package does not guess at binaries that may not exist) and `$IMAGE_MODEL_CLI`.
Resolved with `shutil.which` and invoked as:

```
<cli> --image <crop> --prompt-file <prompt> --out <dest>
```

### 4. `env-hints` — evidence only

`genimage.py` reports which image-model environment variable **names** are set
(`IMAGE_MODEL_ENDPOINT`, `IMAGE_MODEL_API_KEY`, `IMAGE_MODEL`, … — configurable
in `rules/edit_rules.yaml`). It never reads, prints or stores a value. This
exists so that a run log can show what the environment offered without turning
the log into a credential leak.

## What the model is actually asked

`gen_prompt.txt` is generated from the plan and the measured geometry. It
states, in this order: the crop size and its offset in the full figure; the
replacement material if any; the target object and the requested change in the
case's own words; the **crop-local** rectangle that may change and the
protected sub-area inside it; then the preservation list —

> exact output size, reproduce every pixel outside the changeable rectangle,
> identical line weight / stroke colour / typeface / font size / background
> tone / grid / tick labels / anti-aliasing, add-remove-move-relabel nothing,
> alter no number unit axis value legend text or caption, invent no
> experimental detail, improve nothing you were not asked to change

— and finally the expected visual result as one checkable sentence.

Those instructions are a request, not a guarantee. The guarantee comes next.

## Why the composite step exists

Generative models do not honour "change nothing else". In the verification run
in `SUBMISSION.md`, a simulated model answer altered **74,741 of 80,364 crop
pixels (93%)** — the requested swatch recolour, plus ±3 drift everywhere, plus
a hallucinated `n=12` annotation inside the protected legend text.

`finalize.py` composites that answer through the editable mask
(`target_regions` minus `protect_regions`). The seam is softened by blurring
the mask and multiplying it by itself, so alpha is smooth inside and **exactly
zero outside**; untouched pixels are then snapped back to the base image's
bytes, because a float round-trip can otherwise move a value by one LSB and
that would be a real protection violation.

Result on that run: **7,678 pixels changed, 0 outside the target region, 0
inside the protected region.** The drift and the hallucination were discarded
by construction.

## When no model is reachable

| situation | command | reported |
|---|---|---|
| no image tool at all | `finalize.py --plan <plan> --no-generation` | `status: blocked`, figure is the untouched base, `target_changed: fail`, change record headed *NOT YET EDITED*, reason in `uncertainty` |
| no image tool, but the case supplies replacement material | `finalize.py --plan <plan> --generated <asset> --method reference-paste` | `status: partial`, `method_note` says in full that no model was reachable and that this is a documented degradation, **not** the method this Skill prescribes |

Neither branch ever reports `completed`. The second is deliberately narrow: it
only applies when the case itself supplied the material, and it is labelled as
a fallback in `result.json`, in `changes.md` and in `edit_manifest.json`. There
is no generic "deterministic edit" path, because substituting one for the
generative method would satisfy the pixel checks while sidestepping the task.
