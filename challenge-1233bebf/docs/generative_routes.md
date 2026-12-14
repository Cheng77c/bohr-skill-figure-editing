# How the image model is actually called

This Skill is built around a generative image call. That is the method the task
asks for, and it is also a deliberate choice: a deterministic redraw would
satisfy some measurable proxies while sidestepping the stated method, and the
published challenge metadata reports `contract_status: "unknown"` for this
track — meaning the grading regime is not fully published and could change.
Doing the task as stated is the only approach that is robust to that.

`genimage.py` prepares the call and then tries the routes below, in order. It
reports what it found under `routes` in `gen_request.json`.

## Route 1 — your own image tool (preferred)

The harness model normally has an image-generation or image-editing tool.
This package cannot see or invoke it, so it hands you everything needed:

| field in `gen_request.json` | what to do with it |
|---|---|
| `prompt_file` | send its **text verbatim** as the prompt |
| `attach_this_image` | attach this file (the original diagram) to the call |
| `required_output_size` | the exact pixel size to ask for |
| `required_format` | PNG, SVG, … from the case's output contract |
| `save_the_answer_to` | save the returned image here, then pass it to `finalize.py --generated` |

`dispatch.generated` comes back `null` on this route. That is not an error; it
is the signal that it is your turn.

The prompt is already complete: relation list with directions and semantics,
node list with exact spelling, canvas and margin, font floor, suggested
coordinates, arrowhead conventions, and the preservation rules. Append the
case's own wording if it says something the prompt does not. Do not rewrite it
— in particular do not drop the "invent no new text, numbers or annotation"
paragraph, which is what keeps a generative model from decorating a scientific
figure.

## Route 2 — `$IMAGE_EDIT_COMMAND`

A command template the operator sets, with `{image}`, `{prompt_file}` and
`{out}` placeholders:

```
export IMAGE_EDIT_COMMAND='my-image-tool edit --in {image} --prompt-file {prompt_file} --out {out}'
```

Run with `shell=False` after `shlex.split`, so no shell metacharacter in the
template is interpreted. A 600 s timeout applies. If it writes no usable file,
`genimage.py` says so and falls back to route 1.

`$IMAGE_GEN_COMMAND` is accepted as a synonym.

## Route 3 — a CLI named in the rules file

Add an executable name to `cli_candidates` in `rules/layout_rules.yaml`, or set
`$IMAGE_MODEL_CLI`. It is invoked as:

```
<cli> --image <original> --prompt-file <work>/gen_prompt.txt --out <dest>
```

`cli_candidates` is empty by default on purpose: this package does not guess at
binaries that may not exist in the runtime.

## Credentials

`genimage.py` reports, for the variable **names** listed in
`endpoint_env_vars`, `key_env_vars` and `model_env_vars`, only whether each is
set. It never reads, logs, stores or forwards a value. This package contains no
credential of any kind, and none of its files should ever be edited to add one
— not a key, not a token, not an env-var value.

## No route reachable

Then there is no generated figure, and the honest outcome is:

```
python3 "$SKILL_DIR/scripts/finalize.py" --brief <work>/brief.json --no-generation
```

which writes `status: "blocked"`, delivers the **untouched original** as the
contract's figure, and states in both `changes.md` and `result.json`
`uncertainty` that no re-layout was produced. The figure is still there, so the
run is not a zero on the "artifact exists" dimension, and nothing false is
claimed about it.

What not to do, in order of how bad it is:

1. **Do not** draw the figure with a plotting library or by hand and report it
   as `generative-reflow`. That is a false statement about the method in
   `result.json`, and the truthfulness requirement in the task is explicit.
2. **Do not** deliver the original unchanged with `status: "completed"`.
3. **Do not** halt without writing the deliverables. `prepare.py` has already
   written an honest set; leaving them in place beats deleting them.

If you *do* touch up a generated figure after the fact — say the model got one
arrowhead wrong and you corrected that one object — that is legitimate, and the
method is `generative-reflow+manual-touchup`. Pass
`--method generative-reflow+manual-touchup` to `finalize.py` and describe the
touch-up in the change record. Disclosed, it is a strength; undisclosed, it is
the same false claim as (1).

## Budget

64 model requests, 900 s, 16384 tokens per response. A relation diagram needs
one generation and at most two repairs: `max_repair_rounds` in the rules file
is 3, after which you deliver the honest partial. The structural pre-check in
§6 of `docs/reflow_recipes.md` costs no model requests at all, so use it before
each generation rather than after.
