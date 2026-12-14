#!/usr/bin/env python3
"""Stage 2: compute a collision-free reflow skeleton and build the model call.

Always exits 0. This is the only script that reaches outside the process.

  1. Lays the case's relation graph out for the TARGET page shape by longest-path
     layering: layer k holds the nodes whose longest chain from a source is k, so
     every arrow points down the page and the reading order follows the mechanism.
     Box widths come from the label text, rows are packed to fit the canvas, and
     skip-level arrows are routed into a side gutter so they cross nothing.
  2. Self-checks that skeleton with the same geometry code verify.py uses, and
     refuses to present it as collision-free unless it measures as such.
  3. Writes the verbatim prompt for the image model, with the relation list,
     the arrow semantics, the suggested coordinates, and the preservation rules.
  4. Reports which generative routes are reachable and invokes one if configured.

The skeleton is a starting point for the image model, not a replacement for it:
the model draws the figure, including every typeface, stroke and arrowhead
decision, and may move things. Whatever it draws is then measured.

No route reachable: says so and exits 0 with "generated": null. It never
synthesises an image and calls it generated.

Usage:
  python3 scripts/genimage.py --brief <work>/brief.json [--dispatch auto|none]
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
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relmap as R  # noqa: E402
import verify as V  # noqa: E402


# --------------------------------------------------------------------------
# the reflow skeleton
# --------------------------------------------------------------------------

def text_width(text: str, font_px: float) -> float:
    """Rough advance width: full-width for CJK, ~0.58 em for Latin."""
    w = 0.0
    for ch in str(text):
        w += font_px if ord(ch) > 0x2E7F else font_px * 0.58
    return w


def layer_nodes(nodes: List[str], edges: List[Dict[str, Any]]) -> Dict[str, int]:
    """Longest-path layering. Cycles are cut at the first back-edge seen."""
    key_to_name = {R.norm_name(n): n for n in nodes}
    succ: Dict[str, List[str]] = {k: [] for k in key_to_name}
    indeg: Dict[str, int] = {k: 0 for k in key_to_name}
    for e in edges:
        a, b = e["key"]
        if a not in succ or b not in succ or a == b:
            continue
        succ[a].append(b)
        indeg[b] += 1
    layer = {k: 0 for k in key_to_name}
    # Kahn; whatever remains in a cycle is appended after the acyclic part.
    ready = [k for k in key_to_name if indeg[k] == 0] or [next(iter(key_to_name))]
    seen: set = set()
    queue = list(ready)
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        for nxt in succ[cur]:
            layer[nxt] = max(layer[nxt], layer[cur] + 1)
            indeg[nxt] -= 1
            if indeg[nxt] <= 0:
                queue.append(nxt)
    for k in key_to_name:
        if k not in seen:
            preds = [a for e in edges for a, b in (e["key"],) if b == k and a in seen]
            layer[k] = (max((layer[p] for p in preds), default=-1) + 1)
    return layer


def reflow(spec: Dict[str, Any], canvas: Tuple[float, float],
           rules: Dict[str, Any]) -> Dict[str, Any]:
    cw, ch = canvas
    margin = max(float(rules["min_canvas_margin_px"]), min(cw, ch) * 0.05)
    font = max(float(rules["min_font_px"]) * 1.6, min(cw, ch) * 0.018)
    pad_x, pad_y = font * 1.1, font * 0.9
    gap_x = max(float(rules["min_node_gap_px"]) * 2.5, font * 1.6)
    gutter = max(margin, font * 2.2)
    usable_w = cw - 2 * margin - 2 * gutter

    names = spec["nodes"]
    layers_of = layer_nodes(names, spec["edges"])
    buckets: Dict[int, List[str]] = {}
    for n in names:
        buckets.setdefault(layers_of[R.norm_name(n)], []).append(n)

    # Box size from the label, wrapped to at most 2 lines if it is very wide.
    sizes: Dict[str, Tuple[float, float, int]] = {}
    max_box_w = max(usable_w * 0.46, font * 8)
    for n in names:
        raw = text_width(n, font)
        lines = 1 if raw + 2 * pad_x <= max_box_w else 2
        w = min(max(raw / lines + 2 * pad_x, font * 5), max_box_w)
        h = lines * font * 1.35 + 2 * pad_y
        sizes[n] = (w, h, lines)

    # Pack each layer into one or more rows that fit the usable width.
    rows: List[List[str]] = []
    for k in sorted(buckets):
        cur: List[str] = []
        width = 0.0
        for n in buckets[k]:
            w = sizes[n][0]
            if cur and width + gap_x + w > usable_w:
                rows.append(cur)
                cur, width = [n], w
            else:
                width += (gap_x if cur else 0) + w
                cur.append(n)
        if cur:
            rows.append(cur)

    row_h = max(sizes[n][1] for n in names)
    n_rows = len(rows)
    span = ch - 2 * margin
    pitch = span / n_rows if n_rows else span
    fits = pitch >= row_h + font * 2.0
    y_cursor = margin
    out_nodes: List[Dict[str, Any]] = []
    for row in rows:
        total = sum(sizes[n][0] for n in row) + gap_x * (len(row) - 1)
        x = margin + gutter + max(0.0, (usable_w - total) / 2.0)
        cy = y_cursor + pitch / 2.0
        for n in row:
            w, h, lines = sizes[n]
            box = [round(x, 1), round(cy - h / 2, 1), round(x + w, 1), round(cy + h / 2, 1)]
            out_nodes.append({
                "name": n, "box": box,
                "label_box": [round(x + pad_x, 1), round(cy - lines * font * 0.675, 1),
                              round(x + w - pad_x, 1), round(cy + lines * font * 0.675, 1)],
                "font_px": round(font, 1), "label_lines": lines,
            })
            x += w + gap_x
        y_cursor += pitch

    by_name = {n["name"]: n for n in out_nodes}
    row_of = {n: i for i, row in enumerate(rows) for n in row}

    def anchor(box: Sequence[float], side: str) -> List[float]:
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        return {"top": [round(cx, 1), box[1]], "bottom": [round(cx, 1), box[3]],
                "left": [box[0], round(cy, 1)], "right": [box[2], round(cy, 1)]}[side]

    # Horizontal lanes that provably contain no box: each row's band is
    # `pitch` tall and its boxes are at most `row_h` tall and centred, so the
    # strip just inside each band boundary is empty. Running every horizontal
    # leg along one of these strips is what keeps a long arrow from cutting
    # through a node that happens to sit between its endpoints.
    def lane_y(row: int, above: bool) -> float:
        slack = max((pitch - row_h) / 2.0, 1.0)
        boundary = margin + (row if above else row + 1) * pitch
        return round(boundary + (slack * 0.5 if above else -slack * 0.5), 1)

    out_edges: List[Dict[str, Any]] = []
    left_lanes = right_lanes = 0
    for e in spec["edges"]:
        a = by_name.get(_match(e["from"], by_name))
        b = by_name.get(_match(e["to"], by_name))
        if not a or not b:
            continue
        ra, rb = row_of[a["name"]], row_of[b["name"]]
        down = rb > ra
        if abs(rb - ra) == 1:
            # Adjacent rows: a straight leg across the empty gap between them.
            pts = [anchor(a["box"], "bottom" if down else "top"),
                   anchor(b["box"], "top" if down else "bottom")]
        elif ra == rb:
            # Same row: up into the strip above the row, across, and back down.
            y = lane_y(ra, above=True)
            pts = [anchor(a["box"], "top"), [anchor(a["box"], "top")[0], y],
                   [anchor(b["box"], "top")[0], y], anchor(b["box"], "top")]
        else:
            # Skip-level: out of the row into the empty strip, along a side
            # gutter, then back in. Lanes alternate sides and are offset from
            # each other so two long arrows do not overlap.
            if left_lanes <= right_lanes:
                left_lanes += 1
                lane = max(margin * 0.4,
                           round(margin + gutter * 0.45 - (left_lanes - 1) * font * 0.6, 1))
            else:
                right_lanes += 1
                lane = min(cw - margin * 0.4,
                           round(cw - margin - gutter * 0.45
                                 + (right_lanes - 1) * font * 0.6, 1))
            ya = lane_y(ra, above=not down)
            yb_ = lane_y(rb, above=down)
            ax = anchor(a["box"], "bottom" if down else "top")
            bx = anchor(b["box"], "top" if down else "bottom")
            pts = [ax, [ax[0], ya], [lane, ya], [lane, yb_], [bx[0], yb_], bx]
        rec: Dict[str, Any] = {"from": a["name"], "to": b["name"], "type": e["type"],
                               "points": pts}
        if e["bidirectional"]:
            rec["bidirectional"] = True
        if e["label"]:
            # Hang the label beside the midpoint of the arrow's longest leg:
            # that is the most open stretch of the route, so the text has the
            # best chance of clearing the line and the neighbouring boxes.
            legs = [(((pts[i][0] - pts[i + 1][0]) ** 2
                      + (pts[i][1] - pts[i + 1][1]) ** 2) ** 0.5, i)
                    for i in range(len(pts) - 1)]
            _, li = max(legs)
            mid = [(pts[li][0] + pts[li + 1][0]) / 2.0,
                   (pts[li][1] + pts[li + 1][1]) / 2.0]
            lw = text_width(e["label"], font * 0.8)
            rec["label"] = e["label"]
            rec["font_px"] = round(font * 0.8, 1)
            rec["label_box"] = [round(mid[0] + font * 0.5, 1), round(mid[1] - font * 0.55, 1),
                                round(mid[0] + font * 0.5 + lw, 1),
                                round(mid[1] + font * 0.55, 1)]
        out_edges.append(rec)

    layout = {"canvas": {"width": int(round(cw)), "height": int(round(ch))},
              "nodes": out_nodes, "edges": out_edges, "text_blocks": []}
    notes: List[str] = []
    if not fits:
        notes.append(
            f"{n_rows} rows of {row_h:.0f} px do not fit {ch:.0f} px of canvas at a "
            f"comfortable pitch ({pitch:.0f} px per row). Make the canvas taller, shrink "
            f"the boxes, or put two short nodes side by side -- do NOT drop a node.")
    return {"layout": layout, "rows": rows, "layers": buckets, "notes": notes,
            "geometry": {"margin_px": round(margin, 1), "font_px": round(font, 1),
                         "row_pitch_px": round(pitch, 1), "gutter_px": round(gutter, 1),
                         "rows": n_rows, "fits": fits}}


def _match(name: str, by_name: Dict[str, Any]) -> str:
    if name in by_name:
        return name
    key = R.norm_name(name)
    for k in by_name:
        if R.norm_name(k) == key:
            return k
    return name


def self_check(layout_obj: Dict[str, Any], spec: Dict[str, Any], target: Dict[str, Any],
               rules: Dict[str, Any]) -> Dict[str, Any]:
    """Run the skeleton through the same checks the deliverable will face."""
    v = R.Verdict()
    try:
        parsed = R.parse_layout(layout_obj)
    except R.PlanError as exc:
        return {"usable": False, "error": str(exc)}
    V.check_relation_fidelity(v, spec, parsed, rules)
    V.check_node_inventory(v, spec, parsed)
    V.check_legibility(v, parsed, rules)
    V.check_layout_target(v, parsed, target, rules)
    d = v.to_dict()
    return {"usable": not d["failed"], "failed": d["failed"],
            "disclosed": d["disclosed"], "must_fix": d["must_fix"],
            "must_disclose": d["must_disclose"],
            "collision_free": "legibility" not in d["failed"],
            "legibility_detail": v.checks["legibility"]["detail"]}


# --------------------------------------------------------------------------
# the prompt
# --------------------------------------------------------------------------

PROMPT = """\
Re-draw the attached scientific relation diagram. Return an IMAGE, not text.

WHAT YOU ARE GIVEN
  The attached image is the ORIGINAL diagram, {ow}x{oh} px ({oorient}). Some of
  its arrows connect the wrong objects or point the wrong way. Its layout is
  {oorient} and must become {torient}.

THE RELATIONS ARE NOT NEGOTIABLE
  The list below is the authoritative set of relations, supplied by the case.
  Reproduce exactly these, and no others. Do not add a relation because it looks
  plausible, and do not drop one because it is awkward to route. Where the
  original diagram disagrees with this list, the list wins.

{relation_block}
  Arrow semantics: {semantics}

EVERY NODE MUST SURVIVE
  These {node_count} nodes must each appear exactly once, as a labelled shape,
  with the text spelled as written here:
{node_block}
  Making room by deleting a node, a label or a relation is forbidden. If the
  page is too tight, make the boxes smaller or the canvas taller instead.

TARGET PAGE
  Canvas: {cw}x{ch} px ({torient}){aspect_note}.
  Keep at least {margin} px clear on all four sides.
  Body text at about {font} px; nothing below {min_font} px.

SUGGESTED PLACEMENT (measured collision-free{cf_note})
  The coordinates below were computed from the relation graph for this exact
  canvas and checked for box overlap, text occlusion and arrows crossing
  unrelated boxes. Follow them unless you can do better; if you move something,
  keep the same separation.
{placement_block}

HOW TO DRAW IT
  - One shape per node, name inside it, horizontally and vertically centred.
  - Arrowhead at the TO end only, unless the relation is marked two-way.
  - Draw 'activation' / 'promotes' as a solid line with a filled triangular
    arrowhead; draw 'inhibition' / 'suppresses' as a solid line ending in a
    short perpendicular bar, no triangle. Keep one visual convention per
    meaning across the whole figure and show it in a small legend if the
    original had one.
  - Route arrows through the gaps between boxes. An arrow must not pass through
    a box it does not connect to, and must not cross a text label.
  - Keep the original figure's typeface family, stroke weight and colour
    palette. This is a re-layout, not a restyle.
  - Preserve the original's panel letters, titles, units and legend text
    verbatim. Invent no new text, no new numbers, no new units, no new
    annotation, and no scientific content of any kind that is not in the list
    above or already visible in the attached image.
  - Flat background, no drop shadows, no 3-D, no decorative gradients.

OUTPUT
  A single {fmt} image, exactly {cw}x{ch} px.
"""


def build_prompt(brief: Dict[str, Any], spec: Dict[str, Any], skel: Dict[str, Any],
                 target: Dict[str, Any], rules: Dict[str, Any], fmt: str) -> str:
    orig = brief.get("original_figure") or {}
    lay = skel["layout"]
    rel_lines = []
    for row in brief["relations"]:
        arrow = "<->" if row.get("bidirectional") else "->"
        shown = row.get("type_as_written") or row.get("type")
        tail = f"   [{shown}]" if shown else ""
        lab = f'   label on the line: "{row["label"]}"' if row.get("label") else ""
        rel_lines.append(f"  {row['n']:>2}. {row['from']}  {arrow}  {row['to']}{tail}{lab}")
    types = sorted({str(row.get("type_as_written") or row.get("type"))
                    for row in brief["relations"]
                    if row.get("type_as_written") or row.get("type")})
    place = []
    for n in lay["nodes"]:
        place.append(f"  {n['name']}: box [{n['box'][0]:.0f}, {n['box'][1]:.0f}, "
                     f"{n['box'][2]:.0f}, {n['box'][3]:.0f}]")
    for e in lay["edges"]:
        pts = " -> ".join(f"({p[0]:.0f},{p[1]:.0f})" for p in e["points"])
        place.append(f"  arrow {e['from']} -> {e['to']}: {pts}")
    cf = skel.get("self_check") or {}
    return PROMPT.format(
        ow=orig.get("width", "?"), oh=orig.get("height", "?"),
        oorient=brief.get("original_orientation") or "unknown",
        torient=target.get("orientation") or "the shape the case requires",
        relation_block="\n".join(rel_lines) or "  (none found -- do not invent any)",
        semantics=", ".join(types) or "not stated in the input",
        node_count=len(spec["nodes"]),
        node_block="\n".join(f'    - "{n}"' for n in spec["nodes"]),
        cw=lay["canvas"]["width"], ch=lay["canvas"]["height"],
        aspect_note=f", aspect {target['aspect']:.3f}" if target.get("aspect") else "",
        margin=skel["geometry"]["margin_px"], font=skel["geometry"]["font_px"],
        min_font=rules["min_font_px"],
        cf_note="" if cf.get("collision_free", True) else
                " -- WARNING: the self-check found defects, listed in gen_request.json",
        placement_block="\n".join(place), fmt=fmt.upper())


# --------------------------------------------------------------------------
# generative routes
# --------------------------------------------------------------------------

def probe_routes(rules: Dict[str, Any]) -> Dict[str, Any]:
    """What this environment offers. Reports env var NAMES, never values."""
    cmd = os.environ.get("IMAGE_EDIT_COMMAND") or os.environ.get("IMAGE_GEN_COMMAND")
    clis: List[str] = []
    for name in list(rules.get("cli_candidates") or []) + \
            ([os.environ["IMAGE_MODEL_CLI"]] if os.environ.get("IMAGE_MODEL_CLI") else []):
        found = shutil.which(name)
        if found:
            clis.append(found)
    return {
        "agent_native": {
            "available": "unknown-to-this-script",
            "note": "Your own image-generation / image-editing tool. Preferred route. "
                    "This script cannot see or call it; it writes the prompt and the "
                    "path to save the answer to.",
        },
        "command": {"available": bool(cmd),
                    "template_env_var": "IMAGE_EDIT_COMMAND",
                    "placeholders": "{image} {prompt_file} {out}"},
        "cli": {"available": bool(clis), "found": clis},
        "env_vars_set": {
            name: (name in os.environ)
            for name in (list(rules.get("endpoint_env_vars") or [])
                         + list(rules.get("key_env_vars") or [])
                         + list(rules.get("model_env_vars") or []))
        },
        "credentials_note": "Only variable NAMES are listed. No value is read, logged or "
                            "stored, and this package contains no credential.",
    }


def dispatch(routes: Dict[str, Any], original: Path, prompt_file: Path, dest: Path,
             rules: Dict[str, Any]) -> Dict[str, Any]:
    tmpl = os.environ.get("IMAGE_EDIT_COMMAND") or os.environ.get("IMAGE_GEN_COMMAND")
    if tmpl:
        argv = [a.format(image=str(original), prompt_file=str(prompt_file), out=str(dest))
                for a in shlex.split(tmpl)]
        return _run(argv, dest, "command:IMAGE_EDIT_COMMAND")
    if routes["cli"]["available"]:
        exe = routes["cli"]["found"][0]
        argv = [exe, "--image", str(original), "--prompt-file", str(prompt_file),
                "--out", str(dest)]
        return _run(argv, dest, f"cli:{Path(exe).name}")
    return {"attempted": False, "generated": None,
            "note": "No scriptable image route is configured in this environment. Call "
                    "your own image tool on the prompt and save the answer to the path in "
                    "`save_the_answer_to`. Do NOT draw a substitute figure and call it "
                    "generated."}


def _run(argv: List[str], dest: Path, route: str) -> Dict[str, Any]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=600,
                              shell=False, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"attempted": True, "route": route, "generated": None,
                "error": f"{type(exc).__name__}: {exc}",
                "note": "The configured route failed. Use your own image tool instead."}
    ok = dest.is_file() and dest.stat().st_size > 0
    return {"attempted": True, "route": route, "returncode": proc.returncode,
            "generated": str(dest) if ok else None,
            "stderr_tail": (proc.stderr or "")[-600:],
            "note": "" if ok else "The route ran but wrote no usable image."}


# --------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--brief", help="<work>/brief.json from prepare.py")
    ap.add_argument("--relations", help="relation list, if there is no brief")
    ap.add_argument("--original", help="the original diagram, if there is no brief")
    ap.add_argument("--canvas", help="WxH for the new page, overriding the brief")
    ap.add_argument("--target", help="portrait | landscape")
    ap.add_argument("--target-aspect")
    ap.add_argument("--work")
    ap.add_argument("--dispatch", choices=("auto", "none"), default="auto")
    ap.add_argument("--rules")
    args = ap.parse_args(list(argv) if argv is not None else None)

    rules = R.load_rules(args.rules)
    brief: Dict[str, Any] = {}
    if args.brief and Path(args.brief).is_file():
        brief = R.read_json(args.brief)
    work = Path(args.work or brief.get("work_dir") or R.resolve_work_dir()).resolve()
    work.mkdir(parents=True, exist_ok=True)

    relations = None
    rel_path = args.relations or (brief.get("discovery", {}).get("picks", {}) or {}).get("relations")
    if rel_path and Path(rel_path).is_file():
        try:
            relations = R.read_json(rel_path)
        except json.JSONDecodeError:
            relations = None
    if relations is not None:
        spec = R.parse_relation_spec(relations)
    elif brief.get("relations"):
        spec = R.parse_relation_spec({"nodes": brief.get("nodes") or [],
                                      "relations": brief["relations"]})
    else:
        spec = {"nodes": [], "edges": [], "warnings": ["no relations available"],
                "target_layout": {}}

    target = brief.get("target_layout") or {}
    if args.target or args.target_aspect:
        target = V.parse_target(args.target, args.target_aspect, relations)
    orig = brief.get("original_figure") or {}
    if args.original:
        orig = {"path": str(Path(args.original).resolve())}
        orig.update(R._probe_raster(Path(args.original)) or {})
        brief.setdefault("original_orientation",
                         R.orientation_of(orig.get("width") or 0, orig.get("height") or 0))

    ow, oh = orig.get("width") or 1600, orig.get("height") or 1000
    if args.canvas:
        cw, ch = (float(x) for x in args.canvas.lower().replace("x", " ").split()[:2])
    else:
        cw, ch = (min(ow, oh), max(ow, oh)) if target.get("orientation") == "portrait" \
            else (max(ow, oh), min(ow, oh)) if target.get("orientation") == "landscape" \
            else (ow, oh)
        if target.get("aspect"):
            cw = round(ch * target["aspect"])

    fig_name = ((brief.get("output_contract", {}).get("fields", {}) or {})
                .get("figure", {}) or {}).get("filename", "figure.png")
    fmt = Path(str(fig_name)).suffix.lstrip(".") or "png"

    skel = reflow(spec, (float(cw), float(ch)), rules) if spec["nodes"] else \
        {"layout": {"canvas": {"width": int(cw), "height": int(ch)}, "nodes": [],
                    "edges": [], "text_blocks": []},
         "rows": [], "layers": {}, "notes": ["no nodes to lay out"],
         "geometry": {"margin_px": rules["min_canvas_margin_px"],
                      "font_px": rules["min_font_px"] * 1.6, "rows": 0, "fits": False}}
    skel["self_check"] = self_check(skel["layout"], spec, target, rules) \
        if spec["nodes"] else {"usable": False, "error": "no nodes"}

    gen_dir = work / "gen_input"
    gen_dir.mkdir(parents=True, exist_ok=True)
    R.write_json(work / "layout_suggestion.json", skel["layout"])
    prompt = build_prompt({**brief, "relations": brief.get("relations")
                           or [{"n": i + 1, "from": e["from"], "to": e["to"],
                                "type": e["type"], "type_as_written": e.get("type_raw"),
                                "label": e["label"],
                                "bidirectional": e["bidirectional"]}
                               for i, e in enumerate(spec["edges"])],
                           "original_figure": orig}, spec, skel, target, rules, fmt)
    (work / "gen_prompt.txt").write_text(prompt, encoding="utf-8")

    dest = gen_dir / f"generated.{fmt}"
    routes = probe_routes(rules)
    disp = {"attempted": False, "generated": None, "note": "dispatch disabled (--dispatch none)"}
    if args.dispatch == "auto" and orig.get("path") and Path(orig["path"]).is_file():
        disp = dispatch(routes, Path(orig["path"]), work / "gen_prompt.txt", dest, rules)

    report = {
        "prompt_file": str(work / "gen_prompt.txt"),
        "attach_this_image": orig.get("path"),
        "save_the_answer_to": str(dest),
        "required_output_size": [int(skel["layout"]["canvas"]["width"]),
                                 int(skel["layout"]["canvas"]["height"])],
        "required_format": fmt.upper(),
        "layout_suggestion": str(work / "layout_suggestion.json"),
        "layout_template": str(work / "layout_template.json"),
        "skeleton_geometry": skel["geometry"],
        "skeleton_layers": {str(k): v for k, v in (skel["layers"] or {}).items()},
        "skeleton_self_check": skel["self_check"],
        "skeleton_notes": skel["notes"],
        "routes": routes,
        "dispatch": disp,
        "generated": disp.get("generated"),
        "next": [
            "If `generated` is null: call YOUR OWN image tool with the text of "
            "`prompt_file`, attaching `attach_this_image`, and save the result to "
            "`save_the_answer_to`.",
            "Then write <work>/layout.json describing what the model actually drew "
            "(start from layout_suggestion.json, correct every box the model moved).",
            'Then: python3 "$SKILL_DIR/scripts/finalize.py" --brief <work>/brief.json '
            "--layout <work>/layout.json --generated <the answer>",
        ],
    }
    R.write_json(work / "gen_request.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
