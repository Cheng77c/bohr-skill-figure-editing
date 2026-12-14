#!/usr/bin/env python3
"""Stage 2: build the generation request for the image model, and dispatch it.

This is the only script that reaches outside the process. It does three things:

  1. validates the filled-in edit plan and rasterises the masks,
  2. writes the request packet the image model needs -- the region crop with
     context (work/gen_input/region.png), an outline preview, any reference
     asset, and the full prompt (work/gen_prompt.txt),
  3. reports which generative routes are actually reachable and invokes one if
     it is configured.

Routes, in preference order:

  agent-native   The calling agent's own image-generation / image-editing tool.
                 This script cannot invoke it; it prints the exact arguments
                 and the file to save the answer to. Preferred, because the
                 harness model normally has such a tool.
  command        $IMAGE_EDIT_COMMAND, a command template the operator sets, with
                 {image} {prompt_file} {mask} {out} placeholders. Run without a
                 shell. Credentials, if any, come from the operator's own
                 environment -- this package stores none and prints none.
  cli            An executable named in rules/edit_rules.yaml:cli_candidates or
                 in $IMAGE_MODEL_CLI, called as
                 <cli> --image <crop> --prompt-file <prompt> --out <dest>.

No route reachable: this script says so and exits 0 with
`"generated": null`. It never synthesises an image and calls it generated.

Usage:
  python3 scripts/genimage.py --plan <work>/editplan.json [--dispatch auto|none]
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import editlib as E  # noqa: E402

PROMPT_TEMPLATE = """\
You are editing one region of a scientific figure. Return an image, not text.

WHAT YOU ARE GIVEN
  The attached image is a {crop_w}x{crop_h} crop taken from a {canvas_w}x{canvas_h}
  scientific figure at offset ({crop_x0}, {crop_y0}). It includes surrounding
  context on purpose, so that you can match the figure's style exactly.
{reference_block}
WHAT TO CHANGE
  Target object: {target_object}
  Requested change: {edit_instruction}
  Inside this crop, the region you may change is the rectangle
  ({rel_x0}, {rel_y0}) to ({rel_x1}, {rel_y1}) (crop-local pixel coordinates).
{protect_block}
WHAT TO PRESERVE -- this is the graded part
  * Return exactly {crop_w}x{crop_h} pixels. Do not crop, pad, rotate or rescale.
  * Reproduce every pixel outside the changeable rectangle unchanged, including
    the context margin. Matching it is what makes the seam invisible.
  * Keep the figure's drawing style identical: line weight, stroke colour of
    unrelated strokes, typeface, font size, background tone, grid, axis ticks,
    tick labels, anti-aliasing softness and overall sharpness.
  * Do not add, remove, move or relabel any element -- no new data points, no
    new text, no new arrows, no watermark, no signature, no border.
  * Do not alter any number, unit, axis value, legend text or caption, and do
    not invent experimental detail that is not already visible in the image.
  * Do not "improve" anything you were not asked to change.

EXPECTED RESULT
  {expected_visual_result}

Return the edited {crop_w}x{crop_h} image only.
"""


def load_plan(path: str) -> Dict[str, Any]:
    plan = E.read_json(path)
    if "_how_to_fill" in plan:
        raise E.PlanError(
            f"{path} is still the skeleton: the key \"_how_to_fill\" is present. Fill in "
            "target_object, edit_instruction and target_regions with real values, delete that "
            "key, and run this script again.")
    leftovers = [k for k in ("target_object", "edit_instruction", "expected_visual_result")
                 if isinstance(plan.get(k), str) and plan[k].strip().startswith("<")]
    if leftovers:
        raise E.PlanError(
            f"{path} still has placeholder text in: {', '.join(leftovers)}. Replace each "
            "<...> with the case's own wording before generating.")
    if not plan.get("target_regions"):
        raise E.PlanError(
            f"{path} has no target_regions. Give at least one region -- "
            '{"kind":"bbox","units":"px","coords":[x0,y0,x1,y1]} -- naming the area the case '
            "asked you to change.")
    for shape in plan["target_regions"]:
        for c in shape.get("coords", []) or []:
            if isinstance(c, str):
                raise E.PlanError(
                    f"{path}: coordinate {c!r} is a string placeholder. Coordinates must be "
                    "numbers in pixels on the base canvas (or 0..1 with \"units\":\"frac\").")
    bv = plan.get("base_version") or {}
    if not bv.get("path") or not Path(str(bv["path"])).is_file():
        raise E.PlanError(
            f"{path}: base_version.path {bv.get('path')!r} is not a readable file. Set it to the "
            "image the input named as this round's base version.")
    return plan


def discover_routes(rules: Dict[str, Any]) -> List[Dict[str, Any]]:
    routes: List[Dict[str, Any]] = [{
        "route": "agent-native",
        "reachable": "caller-decides",
        "evidence": "This script cannot see the calling agent's toolset. If you have an "
                    "image-generation or image-editing tool, this is the route to use.",
    }]
    cmd = os.environ.get("IMAGE_EDIT_COMMAND")
    routes.append({
        "route": "command",
        "reachable": bool(cmd),
        "evidence": ("$IMAGE_EDIT_COMMAND is set" if cmd else
                     "$IMAGE_EDIT_COMMAND is not set in this environment"),
        "template_placeholders": ["{image}", "{prompt_file}", "{mask}", "{out}"],
    })
    cands: List[str] = []
    env_cli = os.environ.get("IMAGE_MODEL_CLI")
    if env_cli:
        cands.append(env_cli)
    cands += [str(c) for c in (rules.get("cli_candidates") or [])]
    found = [(c, shutil.which(c)) for c in cands]
    hit = next((p for _c, p in found if p), None)
    routes.append({
        "route": "cli",
        "reachable": bool(hit),
        "resolved": hit,
        "evidence": (f"found {hit}" if hit else
                     f"none of {cands or ['(no candidates configured)']} is on PATH"),
    })
    # Names only. Values are never read, logged or written by this package.
    env_seen = [k for k in (list(rules.get("endpoint_env_vars") or [])
                            + list(rules.get("key_env_vars") or [])
                            + list(rules.get("model_env_vars") or []))
                if os.environ.get(k)]
    routes.append({
        "route": "env-hints",
        "reachable": bool(env_seen),
        "evidence": ("these image-model environment variable NAMES are set (values are never "
                     "read or stored by this package): " + ", ".join(env_seen)) if env_seen
                    else "no known image-model environment variable is set",
    })
    return routes


def dispatch(routes: List[Dict[str, Any]], crop: Path, prompt_file: Path, mask: Path,
             dest: Path, timeout: int) -> Dict[str, Any]:
    sub = {"image": str(crop), "prompt_file": str(prompt_file), "mask": str(mask),
           "out": str(dest)}
    attempts: List[Dict[str, Any]] = []
    cmd_tmpl = os.environ.get("IMAGE_EDIT_COMMAND")
    plans: List[List[str]] = []
    if cmd_tmpl:
        try:
            plans.append([part.format(**sub) for part in shlex.split(cmd_tmpl)])
        except (KeyError, ValueError) as exc:
            attempts.append({"route": "command", "ok": False,
                             "error": f"$IMAGE_EDIT_COMMAND template is unusable ({exc}). "
                                      "Use only the placeholders {image} {prompt_file} "
                                      "{mask} {out}."})
    cli = next((r.get("resolved") for r in routes if r["route"] == "cli" and r.get("resolved")), None)
    if cli:
        plans.append([cli, "--image", sub["image"], "--prompt-file", sub["prompt_file"],
                      "--out", sub["out"]])
    for argv in plans:
        rec: Dict[str, Any] = {"route": "command" if argv[0] != cli else "cli",
                               "argv": argv}
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                  check=False)
            rec["returncode"] = proc.returncode
            rec["stderr_tail"] = (proc.stderr or "")[-600:]
            rec["ok"] = proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
            if rec["ok"]:
                attempts.append(rec)
                return {"generated": str(dest.resolve()), "attempts": attempts}
        except (OSError, subprocess.SubprocessError) as exc:
            rec["ok"] = False
            rec["error"] = f"{type(exc).__name__}: {exc}"
        attempts.append(rec)
    return {"generated": None, "attempts": attempts}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", required=True, help="the filled-in editplan.json")
    ap.add_argument("--work-dir", help="override the scratch directory")
    ap.add_argument("--rules", help="path to edit_rules.yaml")
    ap.add_argument("--margin", type=int, default=None, help="context margin in pixels")
    ap.add_argument("--dispatch", choices=("auto", "none"), default="auto",
                    help="auto: run a configured command/cli route; none: only write the packet")
    ap.add_argument("--timeout", type=int, default=300, help="seconds for a dispatched route")
    args = ap.parse_args(argv)

    rules = E.load_rules(args.rules)
    work = Path(args.work_dir).resolve() if args.work_dir else E.resolve_work_dir()
    report: Dict[str, Any] = {"schema": "local-figure-edit-genrequest/v1",
                              "skill": {"name": E.SKILL_NAME, "version": E.SKILL_VERSION},
                              "deps": E.dep_report()}
    try:
        plan = load_plan(args.plan)
    except (E.PlanError, json.JSONDecodeError, OSError) as exc:
        report.update({"ok": False, "must_fix": [str(exc)], "generated": None})
        E.write_json(work / "gen_request.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    routes = discover_routes(rules)
    report["routes"] = routes
    base_path = Path(str(plan["base_version"]["path"]))

    if not (E.have("PIL") and E.have("numpy")):
        report.update({"ok": False, "generated": None,
                       "must_fix": ["Pillow and numpy are unavailable, so the region crop and "
                                    "the protection mask cannot be built. Report status=blocked "
                                    "with this reason in result.json uncertainty."]})
        E.write_json(work / "gen_request.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    Image, np = E.require_imaging()
    with Image.open(base_path) as im:
        canvas = im.size
    try:
        tmask = E.build_mask(plan["target_regions"], canvas, "target_regions")
        pmask = (E.build_mask(plan.get("protect_regions") or [], canvas, "protect_regions")
                 if plan.get("protect_regions") else np.zeros(tmask.shape, dtype=bool))
        editable = E.effective_mask(tmask, pmask)
        margin = int(args.margin if args.margin is not None else rules["context_margin_px"])
        crop, box = E.crop_for_model(base_path, editable, margin)
    except E.PlanError as exc:
        report.update({"ok": False, "generated": None, "must_fix": [str(exc)]})
        E.write_json(work / "gen_request.json", report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    gi = work / "gen_input"
    gi.mkdir(parents=True, exist_ok=True)
    crop_path = gi / "region.png"
    crop.convert("RGB").save(crop_path, format="PNG")
    mask_path = gi / "editable_mask.png"
    Image.fromarray((editable[box[1]:box[3], box[0]:box[2]]).astype("uint8") * 255, "L") \
        .save(mask_path, format="PNG")
    # A preview with the changeable rectangle outlined, for a human or the agent
    # to sanity-check the coordinates before spending a generation call.
    preview = crop.convert("RGB").copy()
    from PIL import ImageDraw  # noqa: PLC0415
    ebb = E.mask_bbox(editable)
    rel = [ebb[0] - box[0], ebb[1] - box[1], ebb[2] - box[0], ebb[3] - box[1]]
    ImageDraw.Draw(preview).rectangle(rel, outline=(220, 30, 30),
                                      width=max(1, min(crop.size) // 200))
    preview_path = gi / "region_outlined.png"
    preview.save(preview_path, format="PNG")

    refs: List[str] = []
    for r in plan.get("reference_assets") or []:
        rp = Path(str(r.get("path") if isinstance(r, dict) else r))
        if rp.is_file():
            refs.append(str(rp.resolve()))
    reference_block = ""
    if refs:
        reference_block = ("\nREPLACEMENT MATERIAL\n  Also attached: "
                           + ", ".join(Path(p).name for p in refs)
                           + ".\n  Use it as the source of the new content for the target "
                             "region. Re-render it to match the figure's scale, resolution and "
                             "style; do not paste it at a different sharpness or colour cast.\n")
    protect_block = ""
    if plan.get("protect_regions"):
        pbb = E.mask_bbox(pmask)
        if pbb:
            protect_block = (
                f"  Within that rectangle, keep the sub-area ({pbb[0] - box[0]}, "
                f"{pbb[1] - box[1]}) to ({pbb[2] - box[0]}, {pbb[3] - box[1]}) exactly as it is "
                f"-- the case protects it explicitly.\n")

    prompt = PROMPT_TEMPLATE.format(
        crop_w=crop.size[0], crop_h=crop.size[1],
        canvas_w=canvas[0], canvas_h=canvas[1],
        crop_x0=box[0], crop_y0=box[1],
        reference_block=reference_block,
        target_object=plan.get("target_object", "(not stated)"),
        edit_instruction=plan.get("edit_instruction", "(not stated)"),
        rel_x0=rel[0], rel_y0=rel[1], rel_x1=rel[2], rel_y1=rel[3],
        protect_block=protect_block,
        expected_visual_result=plan.get("expected_visual_result", "(not stated)"),
    )
    prompt_path = work / "gen_prompt.txt"
    prompt_path.write_text(prompt, encoding="utf-8")

    dest = work / "gen" / f"round{int(plan.get('round', 1))}_generated.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    result = {"generated": None, "attempts": []}
    if args.dispatch == "auto":
        result = dispatch(routes, crop_path, prompt_path, mask_path, dest, args.timeout)

    report.update({
        "ok": True,
        "canvas": list(canvas),
        "crop_box": list(box),
        "crop_size": list(crop.size),
        "editable_rect_in_crop": rel,
        "editable_px": int(editable.sum()),
        "target_px": int(tmask.sum()),
        "protect_px": int(pmask.sum()),
        "request_packet": {
            "image_to_send": str(crop_path.resolve()),
            "outlined_preview": str(preview_path.resolve()),
            "editable_mask": str(mask_path.resolve()),
            "prompt_file": str(prompt_path.resolve()),
            "reference_assets": refs,
            "save_the_answer_to": str(dest.resolve()),
        },
        "generated": result["generated"],
        "dispatch_attempts": result["attempts"],
        "next_step": (
            f"python3 scripts/finalize.py --plan {args.plan} --generated {result['generated']}"
            if result["generated"] else
            "No scripted route produced an image. Call your own image tool with the prompt in "
            f"{prompt_path} and the image {crop_path}"
            + (f" plus {', '.join(refs)}" if refs else "")
            + f", save its answer to {dest}, then run: python3 scripts/finalize.py --plan "
              f"{args.plan} --generated {dest}. If you have no image tool at all, run "
              f"finalize.py --no-generation: it writes honest blocked deliverables instead of "
              f"an unchanged figure passed off as an edit."),
    })
    E.write_json(work / "gen_request.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
