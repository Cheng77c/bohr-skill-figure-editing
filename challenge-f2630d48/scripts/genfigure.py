#!/usr/bin/env python3
"""Stage 2: ask the image model to redraw the labels, and (optionally) confine
its answer to the label regions.

The generative model does the figure work. This script does not draw glyphs and
does not patch text into the figure itself -- it builds the request, reports
which generative routes are actually reachable, and dispatches one if it can.

Two subcommands, both always exit 0:

  request   validate the plan, write the request packet (base image, a region
            preview, and the prompt with every target string given as literal
            text AND as a codepoint list), list the routes, dispatch if one is
            configured.
  confine   composite the model's returned image so that only pixels inside the
            declared label boxes (dilated by edit_halo_px) come from the model
            and every other pixel comes from the base. Use this when verify.py
            reports non-target drift. The new label pixels are still entirely
            the model's -- containment is a guarantee, not a substitute.

Credentials: this package stores none, prints none, and reads none from any
file. If a route needs a key it comes from the operator's own environment.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # keep the installed skill directory clean

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import textlib as T  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent

PROMPT = """\
You are correcting the TEXT LABELS of a scientific figure. Return an image, not text.

THE IMAGE
  A {w}x{h} scientific figure. Every pixel of it must survive except inside the
  label rectangles listed below.

REQUIRED LANGUAGE VERSION: {lang}
{lang_rule}

LABELS TO PRODUCE
{labels}

TYPOGRAPHY
{font_rules}
  * Render each label at the stated glyph height, within the stated rectangle.
  * Break lines only where the label text already contains a newline. Do not
    rewrap, do not hyphenate, do not abbreviate, and never drop a scientific
    qualifier to make the text fit. If a label genuinely cannot fit, enlarge the
    rectangle into empty background or move the whole label block -- never
    shorten the words.
  * Keep font size consistent inside each label group listed above. Labels in
    the same group must look like the same size to the eye.
  * Leave at least {margin} px between any label and the canvas edge, and do not
    let a label touch, cover or crowd any of these graphic elements:
{keepout}

CHARACTER FIDELITY -- this is the most heavily graded part
  * Reproduce each target string character for character. The codepoint list
    under each label is authoritative; if your rendering of a symbol would
    differ from it, the rendering is wrong.
  * These pairs are different characters and are graded as different: MICRO SIGN
    U+00B5 vs GREEK SMALL LETTER MU U+03BC; DEGREE SIGN U+00B0 vs MASCULINE
    ORDINAL U+00BA; DEGREE CELSIUS U+2103 vs U+00B0 followed by C;
    MULTIPLICATION SIGN U+00D7 vs the letter x; MINUS SIGN U+2212 vs
    HYPHEN-MINUS U+002D; full-width CJK punctuation vs its ASCII form.
  * Do not add, translate, transliterate or invent any text that is not listed
    above. Do not add a caption, a watermark, a signature or a border.

WHAT MUST NOT CHANGE
  * Canvas size stays exactly {w}x{h}.
  * Every line, arrow, arrowhead, node, box, axis, tick, data point, colour,
    fill and gradient stays exactly as it is. The direction and attachment of
    every arrow and connector stays as it is.
  * Labels not listed above keep their current text, size and position.
  * Background tone, line weight, typeface of untouched text, and overall
    sharpness stay as they are.

Return the edited {w}x{h} image only.
"""


# --------------------------------------------------------------------------- #
# plan validation
# --------------------------------------------------------------------------- #


def load_plan(path: str, rules: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    plan = T.read_json(path)
    problems: List[str] = []
    if "_how_to_fill" in plan:
        raise T.PlanError(
            f"{path} is still the skeleton: the key \"_how_to_fill\" is present. Fill in every "
            "label, delete that key, and run this again.")

    def placeholder(v: Any) -> bool:
        return isinstance(v, str) and v.strip().startswith("<")

    lang = plan.get("required_language")
    if lang not in ("zh", "en", "bilingual"):
        problems.append(
            f"required_language is {lang!r}. Set it to \"zh\", \"en\" or \"bilingual\" from the "
            "case instructions, and quote the sentence you relied on in language_evidence. "
            "Never infer it from the language the prompt was written in.")
    canvas = plan.get("canvas")
    if not (isinstance(canvas, (list, tuple)) and len(canvas) == 2
            and all(isinstance(x, (int, float)) for x in canvas)):
        base = plan.get("base_image")
        size = T.image_size(base) if base else None
        if size:
            plan["canvas"] = [size[0], size[1]]
            problems.append(f"canvas was not numeric; taken from {base} as {size[0]}x{size[1]}.")
        else:
            raise T.PlanError(
                f"{path}: canvas must be [width, height] in pixels, and base_image must be a "
                "readable image so it can be checked. Neither was usable.")
    labels = plan.get("labels") or []
    if not labels:
        raise T.PlanError(f"{path}: `labels` is empty. List every label you will change.")
    ids: Dict[str, int] = {}
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    joiners = rules["joiners"]
    for i, lab in enumerate(labels):
        who = f"labels[{i}] (id={lab.get('id')!r})"
        lid = str(lab.get("id") or "")
        if not lid:
            raise T.PlanError(f"{who}: every label needs a non-empty `id`.")
        if lid in ids:
            raise T.PlanError(f"{who}: duplicate id {lid!r}, already used by labels[{ids[lid]}].")
        ids[lid] = i
        for key in ("final_text", "locator", "role"):
            if placeholder(lab.get(key)):
                raise T.PlanError(
                    f"{who}: `{key}` is still the placeholder {lab[key]!r}. Replace it with the "
                    "case's own wording.")
        if lab.get("action") == "delete":
            continue
        if not isinstance(lab.get("final_text"), str) or not lab["final_text"]:
            raise T.PlanError(f"{who}: `final_text` must be the non-empty string to render.")
        jn = lab.get("join", "none")
        if jn not in joiners:
            raise T.PlanError(
                f"{who}: join={jn!r} is not one of {sorted(joiners)}. "
                "Add it to rules/text_rules.yaml:joiners or pick an existing key.")
        bb = T.norm_bbox(lab.get("bbox") or [], cv)
        if bb is None:
            raise T.PlanError(
                f"{who}: bbox must be four numbers [x0,y0,x1,y1] in canvas pixels "
                f"(canvas is {cv[0]}x{cv[1]}), or four fractions of the canvas. Got "
                f"{lab.get('bbox')!r}.")
        if T.bbox_area(bb) <= 1.0:
            raise T.PlanError(f"{who}: bbox {lab['bbox']!r} has no area.")
        try:
            fp = float(lab.get("font_px"))
        except (TypeError, ValueError):
            raise T.PlanError(
                f"{who}: font_px must be a number -- the rendered glyph height in canvas "
                f"pixels. Got {lab.get('font_px')!r}.")
        if fp <= 0:
            raise T.PlanError(f"{who}: font_px must be positive, got {fp}.")
    base = plan.get("base_image")
    if not base or not Path(str(base)).is_file():
        raise T.PlanError(
            f"{path}: base_image {base!r} is not a readable file. Point it at the original "
            "figure named in the case input.")
    size = T.image_size(base)
    if size and (size[0], size[1]) != cv:
        problems.append(
            f"canvas {cv[0]}x{cv[1]} in the plan disagrees with {base} at "
            f"{size[0]}x{size[1]}. The image wins; bboxes are interpreted on "
            f"{size[0]}x{size[1]}.")
        plan["canvas"] = [size[0], size[1]]
    return plan, problems


# --------------------------------------------------------------------------- #
# prompt construction
# --------------------------------------------------------------------------- #


def render_labels_block(plan: Dict[str, Any], rules: Dict[str, Any]) -> str:
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    by_role: Dict[str, List[Dict[str, Any]]] = {}
    for lab in plan["labels"]:
        by_role.setdefault(str(lab.get("role") or "ungrouped"), []).append(lab)
    out: List[str] = []
    for role, labs in by_role.items():
        out.append(f"  GROUP \"{role}\" -- all labels in this group share one font size:")
        for lab in labs:
            bb = T.norm_bbox(lab.get("bbox") or [], cv) or (0, 0, 0, 0)
            act = lab.get("action", "replace")
            out.append(f"    [{lab['id']}] at {lab.get('locator')}")
            out.append(f"       rectangle: ({bb[0]:.0f}, {bb[1]:.0f}) to ({bb[2]:.0f}, {bb[3]:.0f})"
                       f"   glyph height: {float(lab.get('font_px', 0)):.0f} px")
            if act == "delete":
                out.append("       ACTION: REMOVE this text entirely. Repaint the rectangle with "
                           "the surrounding background. Do not leave a gap, a box or a smudge, "
                           "and do not move any neighbouring element into the space.")
                if lab.get("old_text"):
                    out.append(f"       text being removed: {lab['old_text']!r}")
                continue
            if lab.get("old_text"):
                out.append(f"       currently reads: {lab['old_text']!r}")
            for ln_i, line in enumerate(str(lab["final_text"]).split("\n"), 1):
                out.append(f"       line {ln_i}: {line}")
                out.append(f"         codepoints: {T.codepoint_dump(line)}")
            hits = T.watchlist_hits(str(lab["final_text"]))
            for h in hits:
                out.append(f"         NOTE {h['why']}")
            comps = lab.get("components") or []
            if len(comps) > 1:
                langs = ", ".join(f"{c.get('lang')}=“{c.get('text')}”" for c in comps)
                out.append(f"       language parts: {langs}")
    return "\n".join(out)


LANG_RULES = {
    "en": ("  The figure must be ENGLISH ONLY. Do not translate any label into Chinese, "
           "and do not add a Chinese gloss, even though these instructions are partly "
           "in Chinese. Any Han character in a label is a failure."),
    "zh": ("  The figure must be CHINESE. Use exactly the Chinese wording given for each "
           "label. Keep Latin-script symbols, units, variable names and chemical formulae "
           "as they are -- translating a symbol is an error."),
    "bilingual": ("  The figure must be BILINGUAL. Every listed label carries both its "
                  "Chinese and its English form, arranged as stated, and both must be fully "
                  "visible. Neither form may be dropped, abbreviated or overlapped by the "
                  "other."),
}


def build_prompt(plan: Dict[str, Any], rules: Dict[str, Any],
                 font_rules_text: str) -> str:
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    keep = plan.get("graphic_keepout") or []
    lines = []
    for k in keep:
        bb = T.norm_bbox(k.get("bbox") or [], cv)
        if bb:
            lines.append(f"      - {k.get('name')}: ({bb[0]:.0f}, {bb[1]:.0f}) to "
                         f"({bb[2]:.0f}, {bb[3]:.0f})")
    if not lines:
        lines.append("      - (none declared: still keep every graphic element clear of text)")
    lang = str(plan.get("required_language"))
    arr = plan.get("bilingual_arrangement")
    rule = LANG_RULES.get(lang, "  Language version unresolved -- stop and resolve it first.")
    if lang == "bilingual" and arr and arr != "none":
        rule += f"\n  Arrangement: {arr}."
    return PROMPT.format(
        w=cv[0], h=cv[1], lang=lang, lang_rule=rule,
        labels=render_labels_block(plan, rules),
        font_rules=font_rules_text,
        margin=rules["margin_px"], keepout="\n".join(lines))


def read_font_rules(path: Optional[str]) -> str:
    if not path or not Path(path).is_file():
        return ("  * Keep the figure's existing typeface, weight and colour for every label. "
                "No font requirement file was supplied, so changing the typeface is out of "
                "scope.")
    data = T.try_read_json(path)
    body = json.dumps(data, ensure_ascii=False, indent=2) if data is not None else \
        Path(path).read_text(encoding="utf-8", errors="replace")
    return ("  * The case states these font requirements; follow them exactly and change "
            "nothing else about the typography:\n"
            + "\n".join("      " + ln for ln in body.splitlines()[:40]))


# --------------------------------------------------------------------------- #
# region preview (an input aid for the model, never a deliverable)
# --------------------------------------------------------------------------- #


def write_preview(plan: Dict[str, Any], dest: Path, rules: Dict[str, Any]) -> Optional[str]:
    if not T.DEPS["PIL"]:
        return None
    try:
        from PIL import Image, ImageDraw
        cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
        with Image.open(plan["base_image"]) as im:
            canvas = im.convert("RGB")
        d = ImageDraw.Draw(canvas)
        wide = max(2, int(round(min(cv) / 400)))
        for lab in plan["labels"]:
            bb = T.norm_bbox(lab.get("bbox") or [], cv)
            if bb:
                d.rectangle(bb, outline=(255, 0, 0), width=wide)
        for k in plan.get("graphic_keepout") or []:
            bb = T.norm_bbox(k.get("bbox") or [], cv)
            if bb:
                d.rectangle(bb, outline=(0, 128, 255), width=wide)
        dest.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(dest)
        return str(dest.resolve())
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# route discovery and dispatch
# --------------------------------------------------------------------------- #

CLI_CANDIDATES = ("image-edit", "imagegen", "img-edit", "sd-edit", "figure-edit")


def discover_routes() -> List[Dict[str, Any]]:
    routes: List[Dict[str, Any]] = [{
        "route": "agent-native",
        "reachable": "caller-decides",
        "how": ("If you have an image-generation or image-editing tool, call it with "
                "gen_request/base.png (and gen_request/regions_preview.png as a visual "
                "aid) plus the text of gen_prompt.txt, and save its answer to a file. "
                "This is the preferred route."),
    }]
    cmd = os.environ.get("IMAGE_EDIT_COMMAND")
    routes.append({
        "route": "command",
        "reachable": bool(cmd),
        "how": ("Set $IMAGE_EDIT_COMMAND to a command template containing {image} "
                "{prompt_file} {out}; it is run without a shell. This package supplies no "
                "credentials; any the command needs come from your own environment."),
        "template": cmd,
    })
    found = [c for c in (os.environ.get("IMAGE_MODEL_CLI"), *CLI_CANDIDATES)
             if c and shutil.which(c)]
    routes.append({
        "route": "cli",
        "reachable": bool(found),
        "how": "<cli> --image <base> --prompt-file <prompt> --out <dest>",
        "found": found,
    })
    return routes


def dispatch(routes: List[Dict[str, Any]], base: Path, prompt_file: Path,
             dest: Path) -> Dict[str, Any]:
    rec: Dict[str, Any] = {"attempted": None, "generated": None, "detail": None}
    cmd_route = next((r for r in routes if r["route"] == "command" and r["reachable"]), None)
    if cmd_route:
        tmpl = str(cmd_route["template"])
        argv = [a.format(image=str(base), prompt_file=str(prompt_file), out=str(dest),
                         mask="", prompt="") for a in tmpl.split()]
        rec["attempted"] = "command"
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=600)
            rec["detail"] = {"returncode": p.returncode, "stderr": p.stderr[-800:]}
            if dest.is_file():
                rec["generated"] = str(dest.resolve())
        except Exception as exc:
            rec["detail"] = f"{type(exc).__name__}: {exc}"
        return rec
    cli_route = next((r for r in routes if r["route"] == "cli" and r["reachable"]), None)
    if cli_route:
        exe = cli_route["found"][0]
        rec["attempted"] = f"cli:{exe}"
        try:
            p = subprocess.run([exe, "--image", str(base), "--prompt-file", str(prompt_file),
                                "--out", str(dest)], capture_output=True, text=True, timeout=600)
            rec["detail"] = {"returncode": p.returncode, "stderr": p.stderr[-800:]}
            if dest.is_file():
                rec["generated"] = str(dest.resolve())
        except Exception as exc:
            rec["detail"] = f"{type(exc).__name__}: {exc}"
        return rec
    rec["detail"] = ("No route this script can invoke is configured. If you have a native "
                     "image tool, use it now (route \"agent-native\"). If you do not, you "
                     "cannot complete this case: run verify.py --no-generation to write "
                     "honest blocked deliverables rather than passing the unedited figure "
                     "off as an edit.")
    return rec


# --------------------------------------------------------------------------- #
# confine
# --------------------------------------------------------------------------- #


def confine(plan: Dict[str, Any], generated: Path, dest: Path,
            rules: Dict[str, Any]) -> Dict[str, Any]:
    """Keep the model's pixels inside the label regions; keep the base elsewhere."""
    rec: Dict[str, Any] = {"ok": False, "out": None}
    if not T.DEPS["PIL"]:
        rec["error"] = "Pillow is absent, so the model's answer cannot be composited."
        return rec
    from PIL import Image, ImageDraw
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    with Image.open(plan["base_image"]) as b:
        base = b.convert("RGBA")
    with Image.open(generated) as g:
        gen = g.convert("RGBA")
    if gen.size != base.size:
        rec["error"] = (f"The model returned {gen.size[0]}x{gen.size[1]} but the figure is "
                        f"{base.size[0]}x{base.size[1]}. Rescaling would blur the whole figure, "
                        "so nothing was written. Ask the model again for the exact canvas size.")
        return rec
    mask = Image.new("L", base.size, 0)
    d = ImageDraw.Draw(mask)
    halo = float(rules["edit_halo_px"])
    boxes: List[List[float]] = []
    for lab in plan["labels"]:
        bb = T.norm_bbox(lab.get("bbox") or [], cv)
        if not bb:
            continue
        if lab.get("old_text"):
            ob = T.norm_bbox(lab.get("old_bbox") or [], cv)
            if ob:
                bb = (min(bb[0], ob[0]), min(bb[1], ob[1]), max(bb[2], ob[2]), max(bb[3], ob[3]))
        bb = T.dilate(bb, halo, cv)
        d.rectangle(bb, fill=255)
        boxes.append([round(x, 1) for x in bb])
    out = Image.composite(gen, base, mask).convert(
        "RGB" if Path(dest).suffix.lower() in (".jpg", ".jpeg") else base.mode)
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    out.save(dest)
    rec.update(ok=True, out=str(Path(dest).resolve()), regions=boxes, halo_px=halo,
               note=("Every pixel inside these rectangles is the image model's own output; "
                     "every pixel outside them is the untouched base figure. The new label "
                     "glyphs were invented by the model, not by this script."))
    return rec


# --------------------------------------------------------------------------- #


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("request")
    r.add_argument("--plan", required=True)
    r.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))
    r.add_argument("--font-rules", default=None)
    r.add_argument("--dispatch", default="auto", choices=("auto", "none"))
    r.add_argument("--rules", default=None)
    c = sub.add_parser("confine")
    c.add_argument("--plan", required=True)
    c.add_argument("--generated", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--rules", default=None)
    args = ap.parse_args(argv)

    rules = T.load_rules(SKILL_DIR, args.rules)
    report: Dict[str, Any] = {"stage": f"genfigure.{args.cmd}", "ok": True, "problems": []}
    try:
        plan, probs = load_plan(args.plan, rules)
    except T.PlanError as exc:
        T.emit({"stage": f"genfigure.{args.cmd}", "ok": False, "plan_error": str(exc),
                "advice": "Fix the plan and run this again. Nothing was written."})
        return 0
    except Exception as exc:
        T.emit({"stage": f"genfigure.{args.cmd}", "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "advice": f"{args.plan} could not be read as JSON."})
        return 0
    report["problems"] += probs

    if args.cmd == "confine":
        report["confine"] = confine(plan, Path(args.generated), Path(args.out), rules)
        report["ok"] = bool(report["confine"].get("ok"))
        report["next"] = ("Run verify.py --generated <this output> again; the non-target "
                          "pixel guard should now pass by construction.")
        T.emit(report)
        return 0

    work = Path(args.work)
    gen_dir = work / "gen_request"
    gen_dir.mkdir(parents=True, exist_ok=True)
    base_copy = gen_dir / ("base" + Path(plan["base_image"]).suffix)
    try:
        shutil.copy2(plan["base_image"], base_copy)
    except Exception as exc:
        report["problems"].append(f"could not stage the base image: {exc}")
        base_copy = Path(plan["base_image"])
    preview = write_preview(plan, gen_dir / "regions_preview.png", rules)
    font_rules_path = args.font_rules
    if font_rules_path is None:
        brief = T.try_read_json(work / "brief.json") or {}
        font_rules_path = (brief.get("inputs") or {}).get("font_rules")
    prompt = build_prompt(plan, rules, read_font_rules(font_rules_path))
    prompt_file = work / "gen_prompt.txt"
    prompt_file.write_text(prompt, encoding="utf-8")

    routes = discover_routes()
    report.update(
        base_image=str(base_copy.resolve()),
        regions_preview=preview,
        prompt_file=str(prompt_file.resolve()),
        prompt_chars=len(prompt),
        font_rules_used=font_rules_path,
        labels=len(plan["labels"]),
        required_language=plan.get("required_language"),
        routes=routes,
    )
    dest = work / "model_output.png"
    report["dispatch"] = ({"attempted": None, "generated": None,
                           "detail": "dispatch disabled by --dispatch none"}
                          if args.dispatch == "none" else
                          dispatch(routes, base_copy, prompt_file, dest))
    report["next"] = [
        "Call the image model with the prompt file and the base image.",
        "Save its answer, then: verify.py --plan <plan> --generated <answer>",
        "If verify.py reports non-target drift, run "
        "`genfigure.py confine --plan <plan> --generated <answer> --out <figure>` "
        "and verify again.",
    ]
    T.emit(report)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        T.emit({"stage": "genfigure", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        sys.exit(0)
