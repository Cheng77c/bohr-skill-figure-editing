#!/usr/bin/env python3
"""Stage 1: read the case, state the relations, and leave honest artifacts.

Always exits 0. Writes, into the work directory:

  brief.json            the resolved output contract with absolute destination
                        paths, the original figure, the relation list as a flat
                        table of ordered pairs, the resolved target layout, and
                        the next command to run.
  layout_template.json  the skeleton layout.json the image model's output must
                        be described by. Node names are pre-filled from the
                        relation list -- dropping a node is the single most
                        common failure in a landscape-to-portrait reflow, so
                        the template will not let you forget one.

and, into the output directory, a complete set of HONEST deliverables before
any generation happens: the contract's figure as a copy of the original, a
change record that says no edit has been applied yet, and result.json with
status "blocked". If the run dies later, what is on disk is truthful rather
than absent -- which in this track is the difference between a partial and a
zero.

Usage:
  python3 scripts/prepare.py [--input /input] [--case /input/case.json]
                             [--work DIR] [--output DIR] [--original PATH]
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


def resolve_contract(case: Optional[Dict[str, Any]], out_dir: Path
                     ) -> Dict[str, Any]:
    notes: List[str] = []
    contract = None
    if isinstance(case, dict):
        c = case.get("output_contract")
        if isinstance(c, dict) and c:
            # Two shapes are seen in the wild. {field: filename} maps each field to the
            # file that carries it. {"required_fields": [...]} instead lists field NAMES
            # that result.json must hold, which is not a filename map at all: an earlier
            # version fell through to str(spec) and wrote a file literally called
            # "['case_id', 'figure', ...]", leaving the real contract fields unemitted.
            # A deliverable that silently names itself after its own schema is worse than
            # one that says it did not understand the contract.
            rf = c.get("required_fields")
            if isinstance(rf, list) and rf and all(isinstance(x, str) for x in rf):
                mapped, plain = {}, []
                for name in rf:
                    spec = R.DEFAULT_CONTRACT.get(name)
                    if spec:
                        mapped[name] = spec
                    else:
                        plain.append(name)
                contract = mapped or None
                notes.append(
                    "case.json gave output_contract as a required_fields list of field "
                    f"names: {rf}. File-backed fields resolved from the documented "
                    f"defaults: {sorted(mapped)}. Fields that name no file and must appear "
                    f"as keys inside result.json: {plain}. Emit every one of them."
                    if rf else "")
                if plain:
                    notes.append(
                        "Put " + ", ".join(repr(x) for x in plain) +
                        " at the top level of result.json. These are field names, not paths.")
            elif any(isinstance(v, (str, dict)) for v in c.values()):
                contract = c
            else:
                notes.append(
                    "output_contract was present but no value in it is a filename or a "
                    "field spec, so it could not be read as a contract. The documented "
                    "default is used and this is stated in uncertainty.")
    if contract is None:
        contract = R.DEFAULT_CONTRACT
        notes.append(
            "No usable output_contract was found in case.json, so the documented default "
            "was used: figure -> figure.png, changes -> changes.md. State this fallback in "
            "result.json uncertainty. Never halt because the case file is missing -- in "
            "this track a missing artifact scores zero and an honest partial does not.")
    resolved: Dict[str, Any] = {}
    for key, spec in contract.items():
        if isinstance(spec, dict):
            value = spec.get("value") or spec.get("path") or spec.get("default")
            required = bool(spec.get("required", True))
        elif isinstance(spec, (str, int, float)):
            value, required = str(spec), True
        else:
            # Never str() a list or other container into a path. That is how a schema
            # dump ends up as a filename.
            notes.append(
                f"contract field {key!r} holds a {type(spec).__name__}, not a filename or "
                "a field spec, so no file was resolved for it. If it is a field name, put "
                "it in result.json; do not create a file named after it.")
            continue
        if not value:
            notes.append(f"contract field {key!r} names no file; skipped")
            continue
        p = Path(str(value))
        resolved[key] = {"filename": str(value), "required": required,
                         "abs_path": str((p if p.is_absolute() else out_dir / p).resolve())}
    return {"fields": resolved, "notes": notes}


def relation_table(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = []
    for i, e in enumerate(spec["edges"]):
        rows.append({"n": i + 1, "from": e["from"], "to": e["to"],
                     "arrowhead_at": e["to"],
                     "type": e["type"], "type_as_written": e.get("type_raw"),
                     "label": e["label"],
                     "bidirectional": e["bidirectional"]})
    return rows


def build_template(spec: Dict[str, Any], target: Dict[str, Any],
                   original: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ow = (original or {}).get("width") or 1600
    oh = (original or {}).get("height") or 1000
    if target.get("orientation") == "portrait" and ow > oh:
        cw, ch = oh, ow
    elif target.get("orientation") == "landscape" and oh > ow:
        cw, ch = oh, ow
    else:
        cw, ch = ow, oh
    if target.get("aspect"):
        ch = int(round(max(cw, ch) if target["aspect"] < 1 else min(cw, ch)))
        cw = int(round(ch * target["aspect"]))
    return {
        "_how_to_fill": [
            "This file must describe the figure you ACTUALLY produced, in the pixel frame "
            "of the file you saved. It is not a restatement of the input: verify.py "
            "compares it against both the relation list and the saved image.",
            "canvas: the real pixel size of your saved figure.",
            "nodes[].box: [x0,y0,x1,y1] of each node's shape, origin top-left.",
            "nodes[].label_box: the rectangle the node's text occupies.",
            "nodes[].font_px: the text height in pixels.",
            "edges: transcribe every relation from _required_relations, with from = the "
            "node the arrow TAIL leaves and to = the node the arrowhead TOUCHES.",
            "edges[].points: the waypoints of the line as you drew it. Without this, the "
            "checks for arrows running through a node box, crossing a label, or crossing "
            "another arrow cannot run and are disclosed as unmeasured.",
            "Delete this _how_to_fill key and the _required_relations key when done.",
        ],
        "canvas": {"width": int(cw), "height": int(ch)},
        "nodes": [{"name": n, "box": "<x0,y0,x1,y1>", "label_box": "<x0,y0,x1,y1>",
                   "font_px": "<px>"} for n in spec["nodes"]],
        "edges": [],
        "text_blocks": [],
        "_required_relations": relation_table(spec),
        "method": "<generative-reflow | generative-reflow+manual-touchup | blocked>",
        "figure": "<the file you saved>",
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", action="append", default=None,
                    help="input root(s); default /input and ./input")
    ap.add_argument("--case", help="case.json; default: autodiscovered")
    ap.add_argument("--relations", help="relation list; default: autodiscovered")
    ap.add_argument("--original", help="the original diagram; default: autodiscovered")
    ap.add_argument("--work", help="work directory")
    ap.add_argument("--output", help="output directory")
    ap.add_argument("--target", help="portrait | landscape (overrides the case text)")
    ap.add_argument("--target-aspect", help='e.g. "3:4"')
    ap.add_argument("--rules")
    args = ap.parse_args(list(argv) if argv is not None else None)

    rules = R.load_rules(args.rules)
    roots = args.input or [p for p in ("/input", "./input", ".") if Path(p).exists()]
    disc = R.discover_inputs(roots)

    case_path = args.case or disc["picks"].get("case")
    case: Optional[Dict[str, Any]] = None
    if case_path and Path(case_path).is_file():
        try:
            case = R.read_json(case_path)
        except json.JSONDecodeError as exc:
            disc["notes"].append(f"case.json at {case_path} is not valid JSON: {exc}")

    out_dir = Path(args.output).resolve() if args.output else R.resolve_output_dir(case)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(args.work).resolve() if args.work else R.resolve_work_dir()
    work.mkdir(parents=True, exist_ok=True)

    rel_path = args.relations or disc["picks"].get("relations")
    relations: Any = None
    if rel_path and Path(rel_path).is_file():
        try:
            relations = R.read_json(rel_path)
        except json.JSONDecodeError as exc:
            disc["notes"].append(f"relation file {rel_path} is not valid JSON: {exc}")
    spec = R.parse_relation_spec(relations) if relations is not None else \
        {"nodes": [], "edges": [], "warnings": ["no relation document found"],
         "target_layout": {}}

    orig_path = args.original or disc["picks"].get("original")
    original: Optional[Dict[str, Any]] = None
    for rec in disc["images"]:
        if orig_path and rec["path"] == str(Path(orig_path).resolve()):
            original = rec
    if original is None and orig_path and Path(orig_path).is_file():
        original = {"path": str(Path(orig_path).resolve()),
                    "bytes": Path(orig_path).stat().st_size}
        original.update(R._probe_raster(Path(orig_path)) or {})

    task_text = None
    for rec in disc["text"]:
        if Path(rec["path"]).name.lower().startswith("task"):
            try:
                task_text = Path(rec["path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    target = V.parse_target(args.target, args.target_aspect, relations, case, task_text)

    contract = resolve_contract(case, out_dir)
    blocking: List[str] = []
    if not spec["edges"]:
        blocking.append(
            "No relation list could be parsed from the inputs. The correct relations are "
            "supplied by the case and are never to be guessed: find the file or passage "
            "that states them (look for node/relation/关系/正确关系 keys or 'A -> B' lines) "
            "and re-run with --relations. If they genuinely are not there, say so in "
            "result.json uncertainty and do not invent any.")
    if not original or not original.get("width"):
        blocking.append(
            "No readable original diagram was found under " + ", ".join(disc["roots"])
            + ". Locate it and re-run with --original. Do not draw a replacement from "
              "imagination.")
    if not target.get("orientation") and not target.get("aspect"):
        blocking.append(
            "The target page shape could not be read from the case material. Read the "
            "case's layout requirement yourself and pass --target portrait|landscape "
            "(and --target-aspect W:H if one is given).")

    template = build_template(spec, target, original)
    R.write_json(work / "layout_template.json", template)

    brief = {
        "skill": R.SKILL_NAME, "skill_version": R.SKILL_VERSION,
        "case_id": (case or {}).get("case_id"),
        "work_dir": str(work), "output_dir": str(out_dir),
        "rules_source": rules.get("_source"),
        "dependencies": R.dep_report(),
        "output_contract": contract,
        "original_figure": original,
        "original_orientation": R.orientation_of(
            (original or {}).get("width") or 0, (original or {}).get("height") or 0),
        "target_layout": target,
        "node_count": len(spec["nodes"]), "nodes": spec["nodes"],
        "relation_count": len(spec["edges"]),
        "relations": relation_table(spec),
        "relation_parse_warnings": spec["warnings"],
        "capability_scope_file": disc["picks"].get("capability_scope"),
        "discovery": {k: disc[k] for k in ("roots", "notes", "picks")},
        "inputs_seen": {
            "images": [{k: r.get(k) for k in ("path", "bytes", "width", "height",
                                              "orientation", "sha256")}
                       for r in disc["images"]],
            "json": [{"path": r["path"], "roles": r.get("roles"), "bytes": r["bytes"]}
                     for r in disc["json"]],
            "text": [{"path": r["path"], "bytes": r["bytes"]} for r in disc["text"]],
        },
        "blocking_problems": blocking,
        "layout_template": str(work / "layout_template.json"),
        "next": [
            f'python3 "$SKILL_DIR/scripts/genimage.py" --brief "{work / "brief.json"}"',
            "call your image model on the prompt it writes",
            f'python3 "$SKILL_DIR/scripts/finalize.py" --brief "{work / "brief.json"}"'
            f' --layout "{work / "layout.json"}" --generated <the model answer>',
        ],
    }
    R.write_json(work / "brief.json", brief)

    # --- the safety net -------------------------------------------------
    placed: Dict[str, str] = {}
    for key, field in contract["fields"].items():
        dest = Path(field["abs_path"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.suffix.lower() in R.RASTER_SUFFIXES | R.VECTOR_SUFFIXES:
            if original and Path(original["path"]).is_file():
                _copy_as(Path(original["path"]), dest)
                placed[key] = "copy of the original, NOT yet re-laid out"
            else:
                placed[key] = "not written: no original figure was found"
        else:
            dest.write_text(_blocked_record(brief), encoding="utf-8")
            placed[key] = "placeholder change record stating that no edit was applied"

    result = {
        "case_id": brief["case_id"], "status": "blocked",
        "method": "none",
        "summary": "prepare.py has read the case and written the plan. No image has been "
                   "generated yet, so the figure delivered here is the unmodified "
                   "original. This file is a safety net and must be overwritten by "
                   "finalize.py.",
        "sources": _sources(original, rel_path, case_path),
        "uncertainty": (contract["notes"] + blocking
                        + ["No generation has run; nothing about the output figure has "
                           "been verified."]),
        "change_record": {"applied": False, "artifacts": placed},
        "verification": {"checks": {}, "all_pass": False, "verified": [],
                         "unmeasured": list(R.Verdict.ORDER)},
    }
    for key, field in contract["fields"].items():
        result[key] = field["abs_path"]
    R.write_json(out_dir / "result.json", result)

    print(json.dumps({
        "brief": str(work / "brief.json"),
        "layout_template": str(work / "layout_template.json"),
        "output_dir": str(out_dir),
        "contract": {k: v["abs_path"] for k, v in contract["fields"].items()},
        "node_count": brief["node_count"], "relation_count": brief["relation_count"],
        "target_layout": target,
        "original": (original or {}).get("path"),
        "blocking_problems": blocking,
        "safety_net_written": placed,
        "next": brief["next"],
    }, ensure_ascii=False, indent=2))
    return 0


def _copy_as(src: Path, dest: Path) -> None:
    """Copy src to dest, converting the raster format if the names differ."""
    if src.suffix.lower() == dest.suffix.lower() or not R.have("PIL"):
        shutil.copyfile(src, dest)
        return
    from PIL import Image  # noqa: PLC0415
    try:
        with Image.open(src) as im:
            im.convert("RGB" if dest.suffix.lower() in (".jpg", ".jpeg") else im.mode).save(dest)
    except Exception:  # noqa: BLE001 -- a byte copy is better than no file
        shutil.copyfile(src, dest)


def _blocked_record(brief: Dict[str, Any]) -> str:
    lines = [
        "# Change record (placeholder)",
        "",
        "**No modification has been applied yet.** This file was written by `prepare.py` "
        "as a safety net so that the deliverable set is complete and truthful even if the "
        "run stops here. If you are reading it in a finished submission, the generation "
        "step did not complete.",
        "",
        f"- Case: `{brief.get('case_id')}`",
        f"- Original figure: `{(brief.get('original_figure') or {}).get('path')}` "
        f"({brief.get('original_orientation')})",
        f"- Nodes to preserve: {brief['node_count']}",
        f"- Relations to honour: {brief['relation_count']}",
        f"- Target layout: {json.dumps(brief['target_layout'], ensure_ascii=False)}",
        "",
        "## Relations supplied by the case (none of them verified against a figure yet)",
        "",
        "| # | from | arrowhead at | meaning |",
        "|---|---|---|---|",
    ]
    for row in brief["relations"]:
        lines.append(f"| {row['n']} | {row['from']} | {row['to']} | {row['type'] or '-'} |")
    if brief["blocking_problems"]:
        lines += ["", "## Blocking problems", ""]
        lines += [f"- {p}" for p in brief["blocking_problems"]]
    return "\n".join(lines) + "\n"


def _sources(original: Optional[Dict[str, Any]], rel_path: Optional[str],
             case_path: Optional[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if original:
        out.append({"role": "original figure", "path": original.get("path"),
                    "sha256": original.get("sha256")})
    for role, path in (("relation list", rel_path), ("case file", case_path)):
        if path and Path(path).is_file():
            out.append({"role": role, "path": str(Path(path).resolve()),
                        "sha256": R.sha256_file(path)})
    return out


if __name__ == "__main__":
    sys.exit(main())
