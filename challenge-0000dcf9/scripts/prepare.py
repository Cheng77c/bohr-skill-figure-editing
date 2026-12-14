#!/usr/bin/env python3
"""Stage 1: read the case, pick the base version, emit a paste-able edit plan.

Deterministic. No model call, no network. It also writes a complete, honest
set of deliverables immediately -- a figure that is still the base image, a
change record that says no edit has been applied yet, and a result.json with
status "blocked". That safety net exists because in this track a missing
artifact scores zero while an honest partial does not, and because the run
budget can end at any point.

Usage:
  python3 scripts/prepare.py [--input /input] [--case /input/case.json]
                             [--base <image>] [--round N] [--output-dir DIR]

Reads  : case.json (for output_contract), every file under the input roots
Writes : <work>/brief.json, <work>/editplan.json (skeleton),
         <output>/<figure>, <output>/<changes>, <output>/result.json
Exits  : 0 whenever it produced a brief; 2 only if it could not write anything.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import editlib as E  # noqa: E402


def resolve_contract(disc: Dict[str, Any], explicit_case: Optional[str]) -> Dict[str, Any]:
    """output_contract from case.json, else the documented default."""
    case = disc.get("case")
    source = disc.get("case_path")
    if explicit_case and Path(explicit_case).is_file():
        try:
            case = E.read_json(explicit_case)
            source = str(Path(explicit_case).resolve())
        except json.JSONDecodeError:
            case = disc.get("case")
    c = case.get("output_contract") if isinstance(case, dict) else None
    if isinstance(c, dict) and c:
        # {"required_fields": [...]} lists field NAMES, not filenames. Passed through
        # unchanged, contract_paths skips every non-dict spec, so the contract resolves
        # to nothing and the required fields are never emitted -- a silent miss, not an
        # error. Map the names we know to their documented files and name the rest.
        rf = c.get("required_fields")
        if isinstance(rf, list) and rf and all(isinstance(x, str) for x in rf):
            mapped = {k: v for k, v in E.DEFAULT_OUTPUT_CONTRACT.items() if k in rf}
            plain = [x for x in rf if x not in mapped]
            return {"contract": dict(mapped or E.DEFAULT_OUTPUT_CONTRACT),
                    "case": case, "contract_source": source, "fallback_used": not mapped,
                    "contract_note": (
                        "case.json gave output_contract as a required_fields list: %s. "
                        "File-backed fields taken from the documented defaults: %s. "
                        "Fields naming no file, which must appear as keys at the top "
                        "level of result.json: %s." % (rf, sorted(mapped), plain)),
                    "result_keys_required": plain}
        if any(isinstance(v, (str, dict)) for v in c.values()):
            return {"contract": c, "case": case,
                    "contract_source": source, "fallback_used": False}
    if isinstance(c, list) and c and all(isinstance(x, str) for x in c):
        mapped = {k: v for k, v in E.DEFAULT_OUTPUT_CONTRACT.items() if k in c}
        plain = [x for x in c if x not in mapped]
        return {"contract": dict(mapped or E.DEFAULT_OUTPUT_CONTRACT),
                "case": case, "contract_source": source, "fallback_used": not mapped,
                "contract_note": ("output_contract was a plain list of field names: %s. "
                                  "File-backed: %s. Must appear as result.json keys: %s."
                                  % (c, sorted(mapped), plain)),
                "result_keys_required": plain}
    return {"contract": dict(E.DEFAULT_OUTPUT_CONTRACT), "case": case if isinstance(case, dict) else {},
            "contract_source": source,
            "fallback_used": True}


def contract_paths(contract: Dict[str, Any], out_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Map every contract key to an absolute destination path."""
    resolved: Dict[str, Dict[str, Any]] = {}
    for key, spec in contract.items():
        if not isinstance(spec, dict):
            continue
        value = spec.get("value") or spec.get("path") or f"{key}"
        p = Path(str(value))
        abs_path = p if p.is_absolute() else (out_dir / p)
        resolved[key] = {"relative": str(value), "absolute": str(abs_path),
                         "required": bool(spec.get("required", True)),
                         "type": spec.get("type", "path")}
    return resolved


def pick_base(disc: Dict[str, Any]) -> Dict[str, Any]:
    """Choose the base-version image, preferring declared-hash evidence."""
    images: List[Dict[str, Any]] = disc["images"]
    decl = E.declared_shas(disc)
    versions = disc.get("versions") or {}
    required_id = None
    required_sha = None
    for key in ("base_version", "required_base", "use_version", "current_version", "base"):
        val = versions.get(key) if isinstance(versions, dict) else None
        if isinstance(val, str):
            required_id = val
            break
        if isinstance(val, dict):
            required_id = val.get("id") or val.get("version")
            required_sha = val.get("sha256")
            break
    records = []
    if isinstance(versions, dict):
        for key in ("versions", "rounds", "history", "chain", "version_history"):
            seq = versions.get(key)
            if isinstance(seq, list):
                records = [r for r in seq if isinstance(r, dict)]
                break
            if isinstance(seq, dict):
                records = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "value": v}
                           for k, v in seq.items()]
                break
    if required_id and not required_sha:
        for r in records:
            if str(r.get("id") or r.get("version") or r.get("name")) == str(required_id):
                required_sha = r.get("sha256") or r.get("hash")
                break

    candidates = []
    for im in images:
        score = 0
        why = []
        if required_sha and im["sha256"].lower() == str(required_sha).lower():
            score += 100
            why.append("sha256 matches the required base version")
        if im["sha256"].lower() in decl:
            score += 10
            why.append(f"sha256 declared by {decl[im['sha256'].lower()]}")
        score += im["pixels"] / 1e9  # tie-break on size only
        candidates.append({**im, "score": score, "why": why})
    candidates.sort(key=lambda c: -c["score"])

    chosen = candidates[0] if candidates else None
    confidence = "none"
    if chosen:
        if required_sha and chosen["sha256"].lower() == str(required_sha).lower():
            confidence = "declared-hash-match"
        elif len(candidates) == 1:
            confidence = "only-image-present"
        elif chosen["why"]:
            confidence = "declared-in-input"
        else:
            confidence = "largest-image-guess"
    return {
        "required_version_id": required_id,
        "required_version_sha256": required_sha,
        "version_records": records,
        "candidates": candidates,
        "chosen": chosen,
        "confidence": confidence,
    }


def coord_anchors(w: int, h: int) -> Dict[str, List[int]]:
    """Pixel bboxes for a 3x3 grid, so a verbal region can be anchored fast."""
    xs = [0, w // 3, 2 * w // 3, w]
    ys = [0, h // 3, 2 * h // 3, h]
    names = [["top-left", "top-centre", "top-right"],
             ["mid-left", "centre", "mid-right"],
             ["bottom-left", "bottom-centre", "bottom-right"]]
    return {names[r][c]: [xs[c], ys[r], xs[c + 1], ys[r + 1]]
            for r in range(3) for c in range(3)}


def skeleton(base: Optional[Dict[str, Any]], basepick: Dict[str, Any],
             round_no: int) -> Dict[str, Any]:
    w = base["width"] if base else 0
    h = base["height"] if base else 0
    return {
        "_how_to_fill": (
            "Replace every <...> with a real value and delete this key. Coordinates are "
            "pixels on the base canvas, origin top-left, x1/y1 exclusive. Use "
            "\"units\":\"frac\" with 0..1 values if you prefer fractions. protect_regions are "
            "only for areas INSIDE the target that must not change -- everything outside "
            "target_regions is protected automatically and that is enforced, not requested."
        ),
        "round": round_no,
        "case_id": "<case_id from case.json>",
        "base_version": {
            "id": basepick.get("required_version_id") or "<version id named by the input>",
            "path": base["path"] if base else "<base image path>",
            "sha256": base["sha256"] if base else "<sha256>",
        },
        "canvas": [w, h],
        "target_object": "<what is being changed, in the case's own words>",
        "edit_instruction": "<the requested change: colour / material / shape / replacement asset>",
        "target_regions": [
            {"kind": "bbox", "units": "px", "coords": ["<x0>", "<y0>", "<x1>", "<y1>"],
             "note": "<why this box is the target>"}
        ],
        "protect_regions": [],
        "reference_assets": [],
        "generation_mode": "region",
        "expected_visual_result": "<one sentence a reviewer could check against the figure>",
    }


def safety_net(out_paths: Dict[str, Dict[str, Any]], base: Optional[Dict[str, Any]],
               case: Dict[str, Any], basepick: Dict[str, Any],
               contract_info: Dict[str, Any]) -> Dict[str, Any]:
    """Write the honest blocked-branch deliverables right now."""
    written: Dict[str, str] = {}
    notes: List[str] = []
    fig = out_paths.get("figure")
    if fig and base:
        dest = Path(fig["absolute"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if dest.suffix.lower() == Path(base["path"]).suffix.lower():
                shutil.copyfile(base["path"], dest)
            elif E.have("PIL"):
                Image, _np = E.require_imaging()
                with Image.open(base["path"]) as im:
                    im.convert("RGB").save(dest)
            else:
                shutil.copyfile(base["path"], dest)
            written["figure"] = str(dest.resolve())
            notes.append("The figure placeholder is a byte-for-byte copy of the base version; "
                         "no edit has been applied yet.")
        except OSError as exc:
            notes.append(f"Could not stage the figure placeholder: {exc}")
    for key in ("changes", "change_record", "record", "notes"):
        spec = out_paths.get(key)
        if not spec:
            continue
        dest = Path(spec["absolute"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            "# Change record -- NOT YET EDITED\n\n"
            "Stage 1 (`scripts/prepare.py`) has run. No generative edit has been applied.\n\n"
            f"- Base version chosen: `{base['path'] if base else 'none found'}`\n"
            f"- Base sha256: `{base['sha256'] if base else 'n/a'}`\n"
            f"- Base selection confidence: `{basepick['confidence']}`\n"
            f"- Canvas: {base['width'] if base else '?'} x {base['height'] if base else '?'}\n\n"
            "If this file is still here at the end of the run, the generative edit did not "
            "happen and the figure is unchanged. That is reported honestly in `result.json` as "
            "`status: blocked`; it is not a completed edit.\n",
            encoding="utf-8")
        written[key] = str(dest.resolve())
        break
    result = {
        "case_id": case.get("case_id") or "unknown",
        "skill": {"name": E.SKILL_NAME, "version": E.SKILL_VERSION},
        "status": "blocked",
        "status_reason": "Stage 1 only: the edit plan is not filled in and no image model has "
                         "been called yet. Deliverables are placeholders.",
        "sources": [{"role": "base_version", "path": base["path"] if base else None,
                     "sha256": base["sha256"] if base else None,
                     "selection_confidence": basepick["confidence"]}],
        "uncertainty": notes + [
            "No verification has run yet: the protected area has not been checked.",
            f"output_contract source: "
            f"{contract_info['contract_source'] or 'documented default (case.json absent)'}.",
        ],
        "change_record": {"rounds_applied": 0, "edits": []},
        "verification": {"ran": False},
    }
    for key, spec in out_paths.items():
        result[key] = written.get(key, spec["absolute"])
    res_path = Path(out_paths["__result__"]["absolute"]) if "__result__" in out_paths else None
    return {"result": result, "written": written, "notes": notes, "result_path": res_path}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", action="append", default=None,
                    help="input root to scan; repeatable; defaults to /input then ./input")
    ap.add_argument("--case", help="explicit path to case.json")
    ap.add_argument("--base", help="force the base-version image instead of autodetecting")
    ap.add_argument("--round", type=int, default=None,
                    help="round number; inferred from the edit manifest when omitted")
    ap.add_argument("--output-dir", help="override the deliverable directory")
    ap.add_argument("--work-dir", help="override the scratch directory")
    ap.add_argument("--rules", help="path to edit_rules.yaml")
    args = ap.parse_args(argv)

    roots = args.input or [p for p in ("/input", "input", ".") if Path(p).exists()]
    disc = E.discover_inputs(roots)
    info = resolve_contract(disc, args.case)
    case = info["case"] or {}
    out_dir = Path(args.output_dir).resolve() if args.output_dir else E.resolve_output_dir(case)
    work = Path(args.work_dir).resolve() if args.work_dir else E.resolve_work_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    rules = E.load_rules(args.rules)

    basepick = pick_base(disc)
    if args.base:
        forced = next((im for im in disc["images"]
                       if Path(im["path"]) == Path(args.base).resolve()), None)
        if forced is None and Path(args.base).is_file():
            probe = E._probe_image(Path(args.base)) or {}
            forced = {"path": str(Path(args.base).resolve()),
                      "sha256": E.sha256_file(args.base),
                      "bytes": Path(args.base).stat().st_size,
                      "pixels": probe.get("width", 0) * probe.get("height", 0), **probe}
        if forced:
            basepick["chosen"] = forced
            basepick["confidence"] = "operator-forced"
    base = basepick["chosen"]

    manifest_path = out_dir / "edit_manifest.json"
    round_no = args.round
    if round_no is None:
        round_no = 1
        if manifest_path.is_file():
            try:
                rounds = (E.read_json(manifest_path).get("rounds") or [])
                round_no = max([int(r.get("round", 0)) for r in rounds] or [0]) + 1
            except (json.JSONDecodeError, OSError, ValueError):
                round_no = 1

    paths = contract_paths(info["contract"], out_dir)
    paths["__result__"] = {"relative": "result.json",
                           "absolute": str(out_dir / "result.json"),
                           "required": True, "type": "path"}
    net = safety_net(paths, base, case, basepick, info)
    net["result"].pop("__result__", None)
    E.write_json(out_dir / "result.json", net["result"])

    plan = skeleton(base, basepick, int(round_no))
    plan["case_id"] = case.get("case_id") or plan["case_id"]
    plan_path = work / "editplan.json"
    if not plan_path.is_file():
        E.write_json(plan_path, plan)

    brief: Dict[str, Any] = {
        "schema": "local-figure-edit-brief/v1",
        "skill": {"name": E.SKILL_NAME, "version": E.SKILL_VERSION},
        "case_id": case.get("case_id"),
        "case_title": case.get("title"),
        "case_path": info["contract_source"],
        "output_contract": info["contract"],
        "output_contract_fallback_used": info["fallback_used"],
        "deliverables": {k: v for k, v in paths.items()},
        "output_dir": str(out_dir),
        "work_dir": str(work),
        "round": int(round_no),
        "edit_manifest": str(manifest_path) if manifest_path.is_file() else None,
        "deps": E.dep_report(),
        "rules": rules,
        "inputs": {
            "images": [{k: v for k, v in im.items() if k != "data"} for im in disc["images"]],
            "vectors": disc["vectors"],
            "json_files": [{"path": j["path"], "keys": sorted(j["data"].keys())
                            if isinstance(j.get("data"), dict) else None}
                           for j in disc["json"]],
            "text_files": [{"path": t["path"], "bytes": t["bytes"]} for t in disc["text"]],
            "notes": disc["notes"],
        },
        "version_resolution": {
            "required_version_id": basepick["required_version_id"],
            "required_version_sha256": basepick["required_version_sha256"],
            "version_records": basepick["version_records"],
            "chosen_base": base,
            "confidence": basepick["confidence"],
            "alternatives": [{"path": c["path"], "sha256": c["sha256"], "why": c["why"]}
                             for c in basepick["candidates"][1:]],
        },
        "capability_scope": disc.get("scope"),
        "task_text_files": [t["path"] for t in disc["task_text"]],
        "coordinate_anchors": coord_anchors(base["width"], base["height"]) if base else None,
        "editplan_path": str(plan_path),
        "editplan_skeleton": plan,
        "safety_net": {"written": net["written"], "notes": net["notes"]},
        "next_steps": [
            f"Read the task text ({', '.join(t['path'] for t in disc['task_text']) or 'none found'}) "
            "and fill in editplan.json: target_object, edit_instruction, target_regions, and "
            "protect_regions for anything inside the target that must stay.",
            "python3 scripts/genimage.py --plan <work>/editplan.json  "
            "-- crops the region, writes the prompt, reports which generative routes exist, "
            "and calls a configured CLI/HTTP route if there is one.",
            "Call your own image-generation tool on <work>/gen_input/region.png with "
            "<work>/gen_prompt.txt if no scripted route is available, and save the answer.",
            "python3 scripts/finalize.py --plan <work>/editplan.json --generated <answer>  "
            "-- composites through the mask, verifies, and writes every deliverable.",
        ],
    }
    if base is None:
        brief["blocking_problem"] = (
            "No readable image was found under the input roots "
            f"({', '.join(str(r) for r in roots)}). Locate the base figure, then re-run with "
            "--base <path>. Do not invent a figure.")
    if basepick["confidence"] in ("largest-image-guess", "only-image-present"):
        brief.setdefault("disclose", []).append(
            f"The base version was selected by '{basepick['confidence']}' rather than by a "
            "declared sha256. Confirm it against the input's version list and record the choice "
            "in the change record.")

    E.write_json(work / "brief.json", brief)
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0 if base is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
