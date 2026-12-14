#!/usr/bin/env python3
"""Verify the four invariants of a local figure edit. Always exits 0.

The verdict lives in a file (--verdict, default <work>/verdict.json) and on
stdout. Exit code is 0 even when an invariant fails, because the caller is a
model reading a verdict, not a shell reacting to a signal.

  pixel_guard     no pixel changed outside the target region, and none changed
                  inside a declared protect region.
  target_changed  the target region actually changed. A no-op reported as a
                  success is the worst failure mode this task has.
  inheritance     the base image used this round is the version the input
                  named, and it matches the previous round's recorded output.
  figure_valid    the deliverable opens, is the format the contract asked for,
                  keeps the canvas size, and hides no raster inside a vector.

Usage (works on any base/output pair, not only ones this skill produced):

  python3 scripts/verify.py --base base.png --output figure.png \\
          --target-bbox 100,200,480,560 [--protect-bbox 120,210,300,250] \\
          [--plan editplan.json] [--manifest edit_manifest.json] \\
          [--expect-format PNG] [--verdict verdict.json]

Any input it cannot measure is recorded as `skipped`, never as `pass`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import editlib as E  # noqa: E402


def _bbox_arg(text: str) -> Dict[str, Any]:
    parts = [p.strip() for p in text.replace(" ", ",").split(",") if p.strip()]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("bbox must be x0,y0,x1,y1")
    vals = [float(p) for p in parts]
    units = "frac" if all(0.0 <= v <= 1.0 for v in vals) and any(
        v != int(v) for v in vals) else "px"
    return {"kind": "bbox", "coords": vals, "units": units}


def collect_regions(args: argparse.Namespace) -> Dict[str, List[Dict[str, Any]]]:
    target: List[Dict[str, Any]] = []
    protect: List[Dict[str, Any]] = []
    if args.plan:
        plan = E.read_json(args.plan)
        target += plan.get("target_regions") or []
        protect += plan.get("protect_regions") or []
    target += list(args.target_bbox or [])
    protect += list(args.protect_bbox or [])
    return {"target": target, "protect": protect}


def check_pixel_guard(v: E.Verdict, base: Path, out: Path, regions: Dict[str, List[Dict[str, Any]]],
                      tolerance: int) -> Optional[Any]:
    """Returns the editable mask when measurable, else None."""
    _Image, np = E.require_imaging()
    try:
        changed, bsize, osize = E.changed_mask(base, out, tolerance)
    except Exception as exc:  # noqa: BLE001 -- any decode failure on either side
        # means the pixel invariants are unmeasurable, which is `skipped`, not
        # `pass` and not a crash. figure_valid reports the file itself.
        for name in ("pixel_guard", "target_changed"):
            v.record(name, "skipped",
                     {"error": f"{type(exc).__name__}: {exc}"},
                     f"Could not compare {base.name} and {out.name} as rasters "
                     f"({type(exc).__name__}). If the deliverable is a vector file, the pixel "
                     f"invariants need both sides rasterised at the same DPI; do that and "
                     f"re-run, or rely on figure_valid plus a visual check and say so.")
        return None
    if changed is None:
        v.record("pixel_guard", "fail", {"base_size": list(bsize), "output_size": list(osize)},
                 f"The deliverable is {osize[0]}x{osize[1]} but the base version is "
                 f"{bsize[0]}x{bsize[1]}. Regenerate at the base canvas size: ask the image "
                 f"model for the region crop only, then let scripts/finalize.py paste it back. "
                 f"Never resize or re-crop the whole figure.")
        v.record("target_changed", "skipped", {}, "Canvas size mismatch; nothing comparable.")
        return None
    if not regions["target"]:
        v.record("pixel_guard", "skipped", {"changed_px": int(changed.sum())},
                 "No target region was supplied (--target-bbox or --plan), so "
                 "'changed outside the target' is undefined. Supply the region to get a verdict.")
        return None

    size = (bsize[0], bsize[1])
    tmask = E.build_mask(regions["target"], size, "target")
    pmask = (E.build_mask(regions["protect"], size, "protect")
             if regions["protect"] else np.zeros(tmask.shape, dtype=bool))
    editable = E.effective_mask(tmask, pmask)

    outside = int((changed & ~tmask).sum())
    in_protect = int((changed & pmask).sum())
    overlap = int((tmask & pmask).sum())
    metrics = {
        "changed_px": int(changed.sum()),
        "target_px": int(tmask.sum()),
        "protect_px": int(pmask.sum()),
        "editable_px": int(editable.sum()),
        "changed_outside_target_px": outside,
        "changed_inside_protect_px": in_protect,
        "target_protect_overlap_px": overlap,
        "tolerance": int(tolerance),
    }
    if outside or in_protect:
        bits = []
        if outside:
            bb = E.mask_bbox(changed & ~tmask)
            bits.append(f"{outside} pixel(s) changed outside the target region "
                        f"(first offending bbox {list(bb)})")
        if in_protect:
            bb = E.mask_bbox(changed & pmask)
            bits.append(f"{in_protect} pixel(s) changed inside a protect region "
                        f"(offending bbox {list(bb)})")
        v.record("pixel_guard", "fail", metrics,
                 "; ".join(bits) + ". Do not hand-edit the figure. Re-run "
                 "scripts/finalize.py so the generated pixels are composited through the "
                 "editable mask: that path cannot touch anything outside it. If the offending "
                 "bbox is where you meant to edit, your target_regions coordinates are wrong -- "
                 "fix editplan.json and re-run finalize.")
    else:
        v.record("pixel_guard", "pass", metrics,
                 "Every changed pixel lies inside the target region and outside every "
                 "protect region.")
    if overlap and regions["protect"]:
        v.record("effective_edit_area", "warn",
                 {"target_protect_overlap_px": overlap, "editable_px": int(editable.sum()),
                  "target_px": int(tmask.sum())},
                 f"A protect region sits inside the target, so the edit was confined to "
                 f"{int(editable.sum())} of the target's {int(tmask.sum())} px. This is a "
                 f"disclosure, not a problem: state the effective area in the change record so a "
                 f"reviewer knows the protected sub-area was held at its base values "
                 f"deliberately.")
    return editable


def check_target_changed(v: E.Verdict, base: Path, out: Path, editable: Optional[Any],
                         tolerance: int, min_frac: float) -> None:
    if editable is None:
        if "target_changed" not in v.checks:
            v.record("target_changed", "skipped", {},
                     "No editable mask available, so 'did the target change' is undefined.")
        return
    Image, np = E.require_imaging()
    changed, _b, _o = E.changed_mask(base, out, tolerance)
    inside = int((changed & editable).sum())
    total = int(editable.sum())
    frac = (inside / total) if total else 0.0
    with Image.open(base) as b:
        arr_b = np.asarray(b.convert("RGB"), dtype="int16")
    with Image.open(out) as o:
        arr_o = np.asarray(o.convert("RGB"), dtype="int16")
    mean_delta = float(np.abs(arr_o - arr_b)[editable].mean()) if total else 0.0
    metrics = {"changed_inside_editable_px": inside, "editable_px": total,
               "changed_frac": round(frac, 6),
               "mean_abs_delta_inside": round(mean_delta, 3),
               "min_changed_frac": float(min_frac)}
    if total == 0:
        v.record("target_changed", "skipped", metrics,
                 "The editable mask is empty; see pixel_guard.")
    elif inside == 0:
        v.record("target_changed", "fail", metrics,
                 "The deliverable is byte-identical to the base version inside the target "
                 "region: nothing was edited. Do not report this as a completed edit. Call the "
                 "image model on work/gen_input/region.png with the prompt in "
                 "work/gen_prompt.txt, save its answer, and re-run scripts/finalize.py "
                 "--generated <that file>. If the model is unreachable, say so in result.json "
                 "status and uncertainty rather than shipping an unchanged figure.")
    elif frac < float(min_frac):
        v.record("target_changed", "warn", metrics,
                 f"Only {frac:.2%} of the editable region changed (threshold "
                 f"{float(min_frac):.0%}). That is plausible for a thin-stroke or small-marker "
                 f"edit and is not treated as a failure, but state the changed fraction in the "
                 f"change record so a reviewer can judge whether the whole requested change "
                 f"landed.")
    else:
        v.record("target_changed", "pass", metrics,
                 f"{frac:.2%} of the editable region changed (mean per-channel delta "
                 f"{mean_delta:.1f}).")


def check_inheritance(v: E.Verdict, base: Path, plan_path: Optional[str],
                      manifest_path: Optional[str], out: Path) -> None:
    base_sha = E.sha256_file(base)
    metrics: Dict[str, Any] = {"base_sha256": base_sha, "base_path": str(base.resolve())}
    plan = E.read_json(plan_path) if plan_path and Path(plan_path).is_file() else {}
    declared = (plan.get("base_version") or {}).get("sha256")
    version_id = (plan.get("base_version") or {}).get("id")
    round_no = plan.get("round")
    metrics.update({"declared_base_sha256": declared, "base_version_id": version_id,
                    "round": round_no})

    problems: List[str] = []
    notes: List[str] = []
    if declared:
        if str(declared).lower() != base_sha:
            problems.append(
                f"The input names base version {version_id!r} with sha256 "
                f"{str(declared)[:16]}..., but the image used hashes {base_sha[:16]}.... "
                f"You edited the wrong base. Re-read the version list, pick the file whose "
                f"sha256 matches, and re-run scripts/prepare.py --base <that file>.")
    else:
        notes.append("The input declared no sha256 for the required base version, so the base "
                     "could only be matched by the version record itself. State in the change "
                     "record which file you treated as the base and why.")

    prev: Dict[str, Any] = {}
    if manifest_path and Path(manifest_path).is_file():
        try:
            man = E.read_json(manifest_path)
            rounds = man.get("rounds") or []
            if isinstance(round_no, int):
                prev = next((r for r in rounds if r.get("round") == round_no - 1), {})
            elif rounds:
                prev = rounds[-1]
        except (json.JSONDecodeError, OSError) as exc:
            notes.append(f"Edit manifest at {manifest_path} is unreadable ({exc}); "
                         "round-to-round continuity could not be checked.")
    if prev.get("output_sha256"):
        metrics["previous_round"] = prev.get("round")
        metrics["previous_output_sha256"] = prev["output_sha256"]
        if str(prev["output_sha256"]).lower() != base_sha:
            problems.append(
                f"Round {round_no} was built on an image hashing {base_sha[:16]}..., but round "
                f"{prev.get('round')} recorded its confirmed output as "
                f"{str(prev['output_sha256'])[:16]}.... Earlier confirmed edits are being "
                f"dropped. Use the previous round's output file as this round's base unless the "
                f"input explicitly names an older version.")
    else:
        metrics["previous_round"] = None
        if isinstance(round_no, int) and round_no > 1:
            notes.append(
                f"This is round {round_no}, but no record of round {round_no - 1}'s confirmed "
                f"output was available, so continuity with the earlier round could not be "
                f"verified from inside this run. Say so rather than implying it was checked.")

    if problems:
        v.record("inheritance", "fail", metrics, " ".join(problems))
    elif declared:
        v.record("inheritance", "pass", metrics,
                 f"The edited base matches the declared base version {version_id!r} "
                 f"({base_sha[:16]}...)." + (" " + " ".join(notes) if notes else ""))
    else:
        v.record("inheritance", "skipped", metrics, " ".join(notes))
    if notes and v.checks["inheritance"]["status"] != "skipped":
        v.record("inheritance_disclosure", "warn", {}, " ".join(notes))


def check_figure_valid(v: E.Verdict, out: Path, base: Path, expect_format: Optional[str],
                       svg_area_frac: float) -> None:
    metrics: Dict[str, Any] = {"path": str(out.resolve()),
                               "bytes": out.stat().st_size if out.is_file() else 0,
                               "suffix": out.suffix.lower()}
    if not out.is_file() or metrics["bytes"] == 0:
        v.record("figure_valid", "fail", metrics,
                 f"The deliverable {out} is missing or empty. Write it before reporting a "
                 f"status, and put its absolute path in result.json.")
        return
    if out.suffix.lower() in E.VECTOR_SUFFIXES:
        rep = E.svg_report(out, svg_area_frac)
        metrics.update(rep)
        if not rep["parsed"]:
            v.record("figure_valid", "fail", metrics,
                     f"The SVG deliverable does not parse: {rep.get('parse_error')}. "
                     f"Emit well-formed XML.")
        elif rep["suspect_full_canvas_raster"]:
            v.record("figure_valid", "fail", metrics,
                     f"This .svg carries {rep['embedded_images']} raster <image> element(s), at "
                     f"least one covering {svg_area_frac:.0%}+ of the canvas: the figure is a "
                     f"bitmap wearing a vector extension. Apply the edit in the vector source "
                     f"and keep the untouched elements as vector geometry, or deliver the raster "
                     f"under its true extension and say so in the change record.")
        else:
            v.record("figure_valid", "pass", metrics,
                     f"SVG parses (<{rep['root_tag']}>) with no full-canvas raster layer.")
        return
    try:
        Image, _np = E.require_imaging()
        with Image.open(out) as im:
            im.load()  # full decode: catches truncation that open() tolerates
            fmt, size, mode = im.format, im.size, im.mode
        metrics.update({"format": fmt, "size": list(size), "mode": mode})
    except E.DepMissing as exc:
        v.record("figure_valid", "skipped", metrics, str(exc))
        return
    except Exception as exc:  # noqa: BLE001 -- any decoder error is the same
        # verdict for the caller: the file is not a usable figure.
        v.record("figure_valid", "fail", metrics,
                 f"The deliverable will not decode ({type(exc).__name__}: {exc}). Re-save it "
                 f"with scripts/finalize.py instead of copying bytes from a model response.")
        return
    problems: List[str] = []
    want = (expect_format or {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG",
                               ".tif": "TIFF", ".tiff": "TIFF", ".webp": "WEBP",
                               ".bmp": "BMP"}.get(out.suffix.lower()))
    metrics["expected_format"] = want
    if want and fmt != want:
        problems.append(f"The contract asks for {out.name} but the bytes are {fmt}. Re-save as "
                        f"{want}; a reviewer's tool may refuse a mislabelled file.")
    try:
        with Image.open(base) as b:
            bsize = b.size
        metrics["base_size"] = list(bsize)
        if size != bsize:
            problems.append(f"Canvas changed from {bsize[0]}x{bsize[1]} to {size[0]}x{size[1]}. "
                            f"A local edit must keep the canvas; re-run finalize.py.")
    except Exception as exc:  # noqa: BLE001 -- base unreadable is reported, not raised
        metrics["base_size_error"] = f"{type(exc).__name__}: {exc}"
    if problems:
        v.record("figure_valid", "fail", metrics, " ".join(problems))
    else:
        v.record("figure_valid", "pass", metrics,
                 f"{fmt} {size[0]}x{size[1]} {mode}, fully decodable, canvas unchanged.")


def _seal_audit(result_path: Path) -> int:
    """Re-hash the deliverables a result.json claims to have verified.

    A verdict is a statement about particular bytes. Nothing stopped a deliverable
    from being edited after the guards passed, which leaves result.json asserting
    `verified: true` about a file that no longer exists. Always exits 0: the answer
    is the report, not the exit code.
    """
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 -- unreadable result is the finding
        print(f"E_SEAL_UNREADABLE: {result_path} could not be read as JSON "
              f"({type(exc).__name__}: {exc}).")
        return 0
    ver = result.get("verification") or {}
    sealed = ver.get("verified_artifact_sha256") or {}
    if not sealed:
        print("E_SEAL_ABSENT: this result.json records no verified_artifact_sha256, so "
              "whether the delivered bytes are the verified bytes cannot be decided. "
              "Re-run finalize.py to seal the deliverables.")
        return 0
    drift, missing, ok = [], [], []
    for field, want in sealed.items():
        target = result.get(field)
        if not isinstance(target, str):
            missing.append((field, "no path recorded"))
            continue
        p = Path(target)
        if not p.is_file():
            missing.append((field, f"{p} is gone"))
            continue
        got = E.sha256_file(p)
        (ok if got == want else drift).append((field, want, got))
    for field, want, got in ok:
        print(f"  {field}: unchanged since verification ({want[:16]}...)")
    for field, why in missing:
        print(f"  {field}: NOT CHECKABLE -- {why}")
    for field, want, got in drift:
        print(f"  {field}: CHANGED AFTER VERIFICATION -- verified {want[:16]}..., "
              f"delivered {got[:16]}...")
    if drift:
        print(f"\nE_SEAL_BROKEN: {len(drift)} deliverable(s) differ from what was verified, "
              f"so verification.all_pass and verification.verified in {result_path.name} do "
              f"not describe the delivered files. Re-run finalize.py, then verify.py, and "
              f"do not edit a deliverable afterwards.")
    elif not missing:
        print(f"\nSEAL INTACT: every sealed deliverable still matches the bytes that were "
              f"verified.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seal", metavar="RESULT_JSON",
                    help="audit mode: re-hash the deliverables that RESULT_JSON records as "
                         "verified and report any that changed since. Use this alone; "
                         "--base/--output are not needed.")
    ap.add_argument("--base", help="the base-version image this round edited")
    ap.add_argument("--output", help="the edited figure deliverable")
    ap.add_argument("--plan", help="editplan.json holding target/protect regions and base_version")
    ap.add_argument("--manifest", help="edit_manifest.json with earlier rounds' recorded outputs")
    ap.add_argument("--target-bbox", action="append", type=_bbox_arg,
                    help="x0,y0,x1,y1 target region; repeatable; 0..1 values are read as fractions")
    ap.add_argument("--protect-bbox", action="append", type=_bbox_arg,
                    help="x0,y0,x1,y1 protect region inside the target; repeatable")
    ap.add_argument("--expect-format", help="override the format implied by the output extension")
    ap.add_argument("--rules", help="path to edit_rules.yaml")
    ap.add_argument("--verdict", help="where to write the verdict JSON")
    args = ap.parse_args(argv)

    if args.seal:
        return _seal_audit(Path(args.seal))
    if not args.base or not args.output:
        print("E_ARGS: --base and --output are required unless --seal is given.")
        return 0

    rules = E.load_rules(args.rules)
    v = E.Verdict()
    base, out = Path(args.base), Path(args.output)

    if not base.is_file():
        v.record("inputs_present", "fail", {"base": str(base)},
                 f"Base image {base} does not exist. Resolve the base version from the input "
                 f"version list before verifying.")
    if not E.have("PIL") or not E.have("numpy"):
        for name in ("pixel_guard", "target_changed", "figure_valid"):
            v.record(name, "skipped", E.dep_report(),
                     "Pillow and/or numpy are unavailable, so this invariant could not be "
                     "measured at all. It is recorded as skipped, never as a pass. Copy this "
                     "into result.json uncertainty and do not claim the protected area was "
                     "verified.")
        if base.is_file():
            check_inheritance(v, base, args.plan, args.manifest, out)
    elif base.is_file() and out.is_file():
        regions = collect_regions(args)
        try:
            editable = check_pixel_guard(v, base, out, regions, int(rules["pixel_tolerance"]))
            check_target_changed(v, base, out, editable, int(rules["pixel_tolerance"]),
                                 float(rules["min_target_changed_frac"]))
        except (E.PlanError, E.DepMissing) as exc:
            v.record("pixel_guard", "fail", {}, str(exc))
            v.record("target_changed", "skipped", {}, "Region spec unusable; see pixel_guard.")
        check_inheritance(v, base, args.plan, args.manifest, out)
        check_figure_valid(v, out, base, args.expect_format,
                           float(rules["svg_embedded_raster_area_frac"]))
    else:
        missing = [str(p) for p in (base, out) if not p.is_file()]
        for name in ("pixel_guard", "target_changed", "figure_valid"):
            if name not in v.checks:
                v.record(name, "skipped", {"missing": missing},
                         f"Missing input(s): {', '.join(missing)}.")
        if base.is_file():
            check_inheritance(v, base, args.plan, args.manifest, out)

    report = v.as_dict()
    dest = Path(args.verdict) if args.verdict else E.resolve_work_dir() / "verdict.json"
    E.write_json(dest, report)
    report["verdict_path"] = str(dest.resolve())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
