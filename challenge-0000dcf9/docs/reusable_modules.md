# Reusing the pieces on your own figures

Every script runs standalone, reads only its arguments, and prints JSON. None
of them needs the rest of the pipeline to have run. All flags below were taken
from the scripts' own `--help`; all outputs below are real, from the run
recorded in `SUBMISSION.md` (1200×800 synthetic figure, legend recolour).

## `verify.py` — check a figure edit that this Skill did **not** produce

The most reusable piece. Give it two images and a region; it needs nothing else.

```
python3 scripts/verify.py \
    --base  original.png \
    --output edited.png \
    --target-bbox 860,90,1126,216 \
    --protect-bbox 920,96,1126,216 \
    --verdict verdict.json
```

Real output on a figure where the editor pasted a generated crop straight back
instead of compositing it:

```json
{
  "all_pass": false,
  "verified": false,
  "unmeasured": ["inheritance"],
  "checks": {"pixel_guard": "fail", "effective_edit_area": "warn",
             "target_changed": "pass", "inheritance": "skipped",
             "figure_valid": "pass"},
  "pixel_guard_metrics": {
    "changed_px": 74752, "target_px": 33516, "protect_px": 24720,
    "editable_px": 8796, "changed_outside_target_px": 46707,
    "changed_inside_protect_px": 20365, "target_protect_overlap_px": 24720,
    "tolerance": 0}
}
```

Note `inheritance: skipped` and `unmeasured: ["inheritance"]`: without a plan
or a manifest there is no declared version to compare against, so it records
*not measured* rather than a pass. Add `--plan` and `--manifest` to measure it.

Flags: `--base --output --plan --manifest --target-bbox --protect-bbox
--expect-format --rules --verdict`. `--target-bbox` and `--protect-bbox` repeat.
Values in 0–1 with a decimal point are read as fractions of the canvas.
**Exit code is always 0**; the verdict is the JSON.

## `prepare.py` — resolve a base version out of a pile of inputs

```
python3 scripts/prepare.py --input ./inputs --work-dir ./work --output-dir ./out
```

Classifies every file by content: an image is anything Pillow can open, a
version list is any JSON carrying `versions`/`base_version`/`rounds`/`history`,
a case file is any JSON carrying `output_contract` or `case_id`. Filenames are
never used. It harvests every 64-hex-character string in the case and version
files and matches images against them, so `version_resolution.confidence` can
report `declared-hash-match` rather than a guess.

Flags: `--input --case --base --round --output-dir --work-dir --rules`.
`--input` repeats.

Useful on its own when you have a directory of figure revisions and need to
know which one a version record actually refers to.

## `genimage.py` — build a containment-aware prompt for any image model

```
python3 scripts/genimage.py --plan editplan.json --margin 64 --dispatch none
```

`--dispatch none` writes the request packet and skips every scripted route, so
you can use it purely as a prompt builder for a model it knows nothing about.
What you get: the context crop, an outlined preview of the editable rectangle,
a mask, and a prompt that already contains the crop-local coordinates and the
full preservation list.

Flags: `--plan --work-dir --rules --margin --dispatch {auto,none} --timeout`.

## `finalize.py` — composite any image through a protection mask

```
python3 scripts/finalize.py --plan editplan.json --generated answer.png \
        --method generative-region
```

Works with any source of pixels: your model's answer, another tool's output, a
replacement asset. Whatever you give it, only the editable mask moves.

Flags: `--plan --generated --no-generation --method --input --case
--output-dir --work-dir --rules --confirm`.

## `editlib.py` — the primitives

Import it if you want the pieces rather than the pipeline:

| function | does |
|---|---|
| `discover_inputs(roots)` | content-based classification of a directory tree |
| `build_mask(shapes, size)` | bbox / polygon / ellipse / mask-file / whole-canvas → boolean mask |
| `effective_mask(target, protect)` | `target & ~protect` |
| `crop_for_model(base, mask, margin)` | context crop + its box |
| `feather_alpha(mask, px)` | alpha smooth inside the mask, exactly 0 outside |
| `composite(base, gen, mask, box, feather, out)` | the containment step |
| `changed_mask(a, b, tol)` | per-pixel difference mask |
| `before_after(base, out, mask, dest)` | contrast sheet with the region outlined |
| `svg_report(path, frac)` | parse an SVG, find a smuggled full-canvas raster |
| `Verdict` | the must-fix / must-disclose / skipped bookkeeping |

`have("PIL")` / `have("numpy")` probe with `importlib.util.find_spec`; every
entry point degrades to `skipped` rather than crashing when they are absent.

## Tuning without touching code

`rules/edit_rules.yaml` holds every threshold with its rationale:
`context_margin_px`, `feather_px`, `min_target_changed_frac`,
`pixel_tolerance`, `svg_embedded_raster_area_frac`, `max_repair_rounds`, and
the route configuration. Pass `--rules <path>` to any script to override the
file. If it is missing or unparseable, the built-in defaults apply and the
fallback is reported in `brief.json`.
