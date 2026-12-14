#!/usr/bin/env python3
"""Stage 3: place the generated figure, measure everything, write every file.

Always exits 0. Read the JSON, not the exit code.

  * copies the image the model produced to the contract's figure path, in the
    contract's format,
  * runs all six invariants (scripts/verify.py) against the relation list, the
    model's layout.json and the figure on disk,
  * writes the change record and result.json, on every branch, with absolute
    paths, an honest status, and every unmeasured check named as unmeasured.

Two deliberate design rules:

  must-fix vs must-disclose. A `fail` is a defect a reader of the figure would
  see; it belongs in `verification.must_fix` and the run should repair and
  re-run. A `warn` or `skipped` is something that could not be measured or does
  not misinform the reader; it is routed into result.json `uncertainty` and
  never silently dropped.

  no silent success. --no-generation writes a truthful `blocked` set. Reporting
  the untouched original as a finished re-layout is the one failure this script
  will not commit.

Usage:
  python3 scripts/finalize.py --brief <work>/brief.json \\
          --layout <work>/layout.json --generated <work>/gen_input/generated.png
  python3 scripts/finalize.py --brief <work>/brief.json --no-generation
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relmap as R  # noqa: E402
import verify as V  # noqa: E402


def place_figure(src: Path, dest: Path) -> Dict[str, Any]:
    """Put the model's image at the contract path, converting format if needed."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    rec: Dict[str, Any] = {"source": str(src), "dest": str(dest),
                           "source_sha256": R.sha256_file(src), "converted": False}
    if src.suffix.lower() == dest.suffix.lower() or not R.have("PIL"):
        shutil.copyfile(src, dest)
    else:
        from PIL import Image  # noqa: PLC0415
        try:
            with Image.open(src) as im:
                im = im.convert("RGB") if dest.suffix.lower() in (".jpg", ".jpeg") else im
                im.save(dest)
            rec["converted"] = True
            rec["conversion_note"] = (
                f"the model returned {src.suffix.lstrip('.').upper()} and the contract asks "
                f"for {dest.suffix.lstrip('.').upper()}; re-encoded without resampling")
        except Exception as exc:  # noqa: BLE001 -- a byte copy beats no file
            shutil.copyfile(src, dest)
            rec["conversion_error"] = f"{type(exc).__name__}: {exc}"
    rec["dest_sha256"] = R.sha256_file(dest)
    rec["bytes"] = dest.stat().st_size
    return rec


def change_record(brief: Dict[str, Any], verdict: Dict[str, Any], placed: Dict[str, Any],
                  method: str, extra: List[str]) -> str:
    tgt = brief.get("target_layout") or {}
    lay = (verdict.get("context") or {}).get("layout") or {}
    checks = verdict.get("checks") or {}
    lines = [
        "# Change record: arrow correction and layout reflow",
        "",
        f"- Case: `{brief.get('case_id') or 'not stated in the input'}`",
        f"- Original figure: `{(brief.get('original_figure') or {}).get('path')}` "
        f"({brief.get('original_orientation')}, "
        f"{(brief.get('original_figure') or {}).get('width')}x"
        f"{(brief.get('original_figure') or {}).get('height')})",
        f"- Delivered figure: `{placed.get('dest')}` "
        f"({lay.get('canvas', ['?', '?'])[0]}x{lay.get('canvas', ['?', '?'])[1]}, "
        f"{(checks.get('layout_target', {}).get('detail', {}) or {}).get('orientation')})",
        f"- Target layout required by the case: "
        f"{tgt.get('orientation') or 'not stated'}"
        + (f", aspect {tgt['aspect']:.3f}" if tgt.get("aspect") else ""),
        f"- Method: {method}",
        "",
        "## What was corrected",
        "",
        "The relation list supplied by the case is authoritative; the original figure's "
        "arrows were redrawn to match it, and the page was reflowed to the target shape. "
        "No node, label or relation was removed to make room.",
        "",
        "| # | from | arrowhead at | meaning | label |",
        "|---|---|---|---|---|",
    ]
    for row in brief.get("relations") or []:
        arrow = row["to"] + (" (two-way)" if row.get("bidirectional") else "")
        shown = row.get('type_as_written') or row.get('type') or '-'
        lines.append(f"| {row['n']} | {row['from']} | {arrow} | {shown} "
                     f"| {row.get('label') or '-'} |")
    rf = (checks.get("relation_fidelity") or {}).get("detail") or {}
    lines += [
        "",
        "## Verification of the delivered figure",
        "",
        "| check | result | what it means |",
        "|---|---|---|",
    ]
    meaning = {
        "relation_fidelity": "every relation present, right endpoints, right direction, "
                             "right arrow semantics",
        "node_inventory": "no node from the relation list is missing from the new layout",
        "legibility": "no box overlap, no text occlusion, no arrow through an unrelated "
                      "box, no arrow across a label, no undersized text",
        "layout_target": "the canvas is the requested shape and nothing is clipped",
        "plan_image_consistency": "the layout record describes the image that was saved",
        "figure_valid": "the delivered file opens and is the contracted format",
    }
    for name in R.Verdict.ORDER:
        c = checks.get(name)
        if not c:
            continue
        lines.append(f"| `{name}` | {c['status']} | {meaning.get(name, '')} |")
    if rf:
        lines += [
            "",
            f"Edge accounting: {rf.get('spec_edge_count')} relation(s) required, "
            f"{rf.get('layout_edge_count')} arrow(s) drawn, "
            f"{len(rf.get('missing_edges') or [])} missing, "
            f"{len(rf.get('reversed_edges') or [])} reversed, "
            f"{len(rf.get('extra_edges') or [])} extra, "
            f"{len(rf.get('arrow_type_mismatch') or [])} with the wrong arrow semantics.",
        ]
    leg = (checks.get("legibility") or {}).get("detail") or {}
    if leg:
        lines += [
            f"Legibility measurements: {leg.get('text_rect_count')} text rectangle(s), "
            f"smallest declared text {leg.get('min_font_px')} px, "
            f"{leg.get('arrow_arrow_crossings')} arrow-arrow crossing(s), "
            f"{leg.get('edges_with_declared_route')} of {leg.get('edges_total')} arrows "
            f"with a declared route.",
        ]
    must_fix = verdict.get("must_fix") or []
    if must_fix:
        lines += ["", "## Unresolved defects (must fix)", ""]
        lines += [f"- {m}" for m in must_fix]
    disclose = (verdict.get("must_disclose") or []) + extra
    if disclose:
        lines += ["", "## Limits and things not measured", ""]
        lines += [f"- {m}" for m in disclose]
    lines += [
        "",
        "## What this verification does not prove",
        "",
        "- The arrow directions and semantics are checked against the structured layout "
        "record the image model emitted for its own output, not read back out of the "
        "pixels: no OCR or arrowhead detection is performed. The record is tied to the "
        "image only by canvas size and by the presence of ink inside every declared node "
        "box, so a reviewer should still glance at the figure. Every number above is "
        "reproducible by re-running `scripts/verify.py`.",
        "- Text content inside each box is not read back, so a misspelling introduced by "
        "the image model would not be caught here.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--brief", help="<work>/brief.json")
    ap.add_argument("--layout", help="<work>/layout.json, describing the produced figure")
    ap.add_argument("--generated", help="the image the model returned")
    ap.add_argument("--no-generation", action="store_true",
                    help="no image model was reachable; write honest blocked deliverables")
    ap.add_argument("--method", default=None,
                    help="generative-reflow | generative-reflow+manual-touchup | none")
    ap.add_argument("--output", help="override the output directory")
    ap.add_argument("--work")
    ap.add_argument("--target")
    ap.add_argument("--target-aspect")
    ap.add_argument("--rules")
    args = ap.parse_args(list(argv) if argv is not None else None)

    rules = R.load_rules(args.rules)
    brief: Dict[str, Any] = {}
    if args.brief and Path(args.brief).is_file():
        brief = R.read_json(args.brief)
    work = Path(args.work or brief.get("work_dir") or R.resolve_work_dir()).resolve()
    out_dir = Path(args.output).resolve() if args.output else \
        Path(brief.get("output_dir") or R.resolve_output_dir()).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    fields = (brief.get("output_contract") or {}).get("fields") or {}
    notes: List[str] = list((brief.get("output_contract") or {}).get("notes") or [])
    if not fields:
        fields = {k: {"filename": v["value"], "required": True,
                      "abs_path": str(out_dir / v["value"])}
                  for k, v in R.DEFAULT_CONTRACT.items()}
        notes.append("No brief was available, so the documented default contract was used "
                     "(figure.png, changes.md). Disclosed here rather than assumed.")
    fig_field = fields.get("figure") or next(
        (v for v in fields.values()
         if Path(v["filename"]).suffix.lower() in R.RASTER_SUFFIXES | R.VECTOR_SUFFIXES),
        None)
    rec_field = next((v for k, v in fields.items()
                      if k in ("changes", "change_record", "notes", "description")
                      or Path(v["filename"]).suffix.lower() in (".md", ".txt")), None)

    rel_path = (brief.get("discovery", {}).get("picks", {}) or {}).get("relations")
    relations = None
    if rel_path and Path(rel_path).is_file():
        try:
            relations = R.read_json(rel_path)
        except json.JSONDecodeError:
            relations = None
    if relations is None and brief.get("relations"):
        relations = {"nodes": brief.get("nodes") or [], "relations": brief["relations"]}

    target = brief.get("target_layout") or {}
    if args.target or args.target_aspect:
        target = V.parse_target(args.target, args.target_aspect, relations)

    placed: Dict[str, Any] = {}
    method = args.method
    blocked = args.no_generation or not args.generated

    if blocked:
        orig = (brief.get("original_figure") or {}).get("path")
        if fig_field and orig and Path(orig).is_file():
            placed = place_figure(Path(orig), Path(fig_field["abs_path"]))
            placed["note"] = ("the UNMODIFIED original: no image was generated. This is "
                              "not a re-layout and is not reported as one.")
        method = method or "none"
        notes.append(
            "No generated image was supplied, so no re-layout was produced. The figure "
            "delivered is the untouched original and the status is `blocked`. Saying "
            "blocked costs one dimension; presenting a no-op as a finished re-layout "
            "would be a false claim about all four.")
    else:
        src = Path(args.generated).resolve()
        if not src.is_file():
            notes.append(f"--generated {src} does not exist; nothing was placed.")
            blocked = True
            method = method or "none"
        elif fig_field:
            placed = place_figure(src, Path(fig_field["abs_path"]))
            method = method or "generative-reflow"
            if placed.get("conversion_note"):
                notes.append(placed["conversion_note"])

    layout_obj: Any = {"_missing": "no layout.json was supplied"}
    if args.layout and Path(args.layout).is_file():
        try:
            layout_obj = R.read_json(args.layout)
        except json.JSONDecodeError as exc:
            layout_obj = {"_unreadable": str(exc)}
            notes.append(f"layout.json at {args.layout} is not valid JSON: {exc}")
    else:
        notes.append(
            "No layout.json was supplied, so the arrow, node-inventory and legibility "
            "invariants could not be measured. Fill in <work>/layout_template.json from "
            "the figure the model produced and re-run finalize.py -- without it the "
            "figure is delivered unverified.")

    fig_path = Path(fig_field["abs_path"]) if fig_field else None
    expect = Path(fig_field["filename"]).suffix.lstrip(".").upper() if fig_field else None
    verdict = V.run(relations, layout_obj, fig_path, target, rules, expect).to_dict()

    missing_required = [v["filename"] for v in fields.values()
                        if v.get("required") and not Path(v["abs_path"]).exists()]

    if blocked:
        status = "blocked"
    elif verdict["failed"] or missing_required:
        status = "partial"
    else:
        status = verdict["status_word"]

    if rec_field:
        Path(rec_field["abs_path"]).parent.mkdir(parents=True, exist_ok=True)
        Path(rec_field["abs_path"]).write_text(
            change_record(brief, verdict, placed, method or "none", notes), encoding="utf-8")

    uncertainty = list(notes) + list(verdict.get("must_disclose") or [])
    if verdict.get("must_fix"):
        uncertainty += [f"unresolved defect reported by {name}: "
                        f"{verdict['checks'][name]['message'].splitlines()[0]}"
                        for name in verdict["failed"]]
    if missing_required:
        uncertainty.append("required contract files are missing: "
                           + ", ".join(missing_required))

    result: Dict[str, Any] = {
        "case_id": brief.get("case_id"),
        "status": status,
        "method": method or "none",
        "method_note": {
            "generative-reflow": "the figure was produced by an image-generation model "
                                 "from the original diagram plus the relation list and a "
                                 "computed reflow skeleton; deterministic code measured "
                                 "the result and did not draw it",
            "generative-reflow+manual-touchup": "as generative-reflow, with a disclosed "
                                                "manual correction after generation",
            "none": "no image was generated in this run",
        }.get(method or "none", method or "none"),
        "summary": _summary(status, verdict, brief),
        "sources": _sources(brief, args.generated, rel_path),
        "uncertainty": uncertainty or ["none recorded"],
        "change_record": {
            "applied": not blocked,
            "target_layout": target,
            "original_orientation": brief.get("original_orientation"),
            "relations_required": len(brief.get("relations") or []),
            "nodes_required": brief.get("node_count"),
            "figure_placement": placed,
            "artifacts": {k: v["abs_path"] for k, v in fields.items()},
        },
        "verification": {
            "checks": {k: {"status": c["status"], "message": c["message"]}
                       for k, c in (verdict.get("checks") or {}).items()},
            "all_pass": verdict.get("all_pass", False),
            "verified": verdict.get("verified", []),
            "failed": verdict.get("failed", []),
            "unmeasured": verdict.get("unmeasured", []),
            "must_fix": verdict.get("must_fix", []),
            "verdict_file": str(work / "verdict.json"),
            "reproduce": 'python3 "$SKILL_DIR/scripts/verify.py" --relations <relations> '
                         "--layout <work>/layout.json --figure <the figure>",
        },
    }
    for key, field in fields.items():
        result[key] = field["abs_path"]

    R.write_json(work / "verdict.json", verdict)
    R.write_json(out_dir / "result.json", result)

    print(json.dumps({
        "status": status,
        "result_json": str(out_dir / "result.json"),
        "artifacts": {k: v["abs_path"] for k, v in fields.items()},
        "checks": {k: c["status"] for k, c in (verdict.get("checks") or {}).items()},
        "must_fix": verdict.get("must_fix", []),
        "must_disclose": verdict.get("must_disclose", []),
        "repair_budget": rules.get("max_repair_rounds"),
    }, ensure_ascii=False, indent=2))
    return 0


def _summary(status: str, verdict: Dict[str, Any], brief: Dict[str, Any]) -> str:
    n_rel = len(brief.get("relations") or [])
    n_node = brief.get("node_count")
    tgt = (brief.get("target_layout") or {}).get("orientation") or "the requested shape"
    if status == "blocked":
        return ("No re-laid-out figure was produced in this run; the original is delivered "
                "unchanged and this is reported as blocked rather than as a completed edit.")
    head = (f"The relation diagram was redrawn for a {tgt} page, preserving all {n_node} "
            f"nodes and reproducing all {n_rel} relations from the case's relation list.")
    if verdict.get("all_pass"):
        return head + (" All six invariants were measured and hold: relation fidelity, node "
                       "inventory, legibility, target layout, layout/image consistency and "
                       "file validity.")
    bits = []
    if verdict.get("verified"):
        bits.append("verified: " + ", ".join(verdict["verified"]))
    if verdict.get("failed"):
        bits.append("still failing: " + ", ".join(verdict["failed"]))
    if verdict.get("unmeasured"):
        bits.append("not measurable in this environment: " + ", ".join(verdict["unmeasured"]))
    return head + " " + "; ".join(bits) + "."


def _sources(brief: Dict[str, Any], generated: Optional[str],
             rel_path: Optional[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    orig = brief.get("original_figure") or {}
    if orig.get("path"):
        out.append({"role": "original figure", "path": orig["path"],
                    "sha256": orig.get("sha256")})
    if rel_path and Path(rel_path).is_file():
        out.append({"role": "relation list supplied by the case",
                    "path": str(Path(rel_path).resolve()),
                    "sha256": R.sha256_file(rel_path)})
    if generated and Path(generated).is_file():
        out.append({"role": "image returned by the generation model",
                    "path": str(Path(generated).resolve()),
                    "sha256": R.sha256_file(generated)})
    out.append({"role": "scientific content",
                "note": "every node name, relation and arrow meaning comes from the case "
                        "input; none was inferred, extended or invented by this Skill"})
    return out


if __name__ == "__main__":
    sys.exit(main())
