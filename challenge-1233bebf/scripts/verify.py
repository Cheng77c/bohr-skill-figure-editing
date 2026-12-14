#!/usr/bin/env python3
"""Measure the six invariants of a corrected, re-laid-out relation diagram.

ALWAYS EXITS 0. The verdict is a file (--verdict, default <work>/verdict.json)
and stdout JSON. The caller is a model reading a verdict, not a shell reacting
to a signal.

  relation_fidelity       the emitted edge set equals the case's relation list,
                          as ORDERED pairs. Missing, reversed, extra and
                          arrow-type mismatches are reported as four separate
                          classes, because the repair for each one differs.
  node_inventory          every node in the relation list has a box in the new
                          layout. A re-layout may never drop a node to make room.
  legibility              box overlaps, arrows crossing unrelated node boxes,
                          labels sitting on top of arrows, font size.
  layout_target           orientation / aspect of the new canvas, and nothing
                          pushed outside it or into the margin.
  plan_image_consistency  the figure on disk is the size layout.json declares
                          and carries ink where layout.json puts each node.
                          This is what stops layout.json being fiction.
  figure_valid            the deliverable opens, is the contracted format, and
                          hides no full-canvas bitmap inside a vector file.

Usage:
  python3 scripts/verify.py --relations /input/relations.json \\
      --layout <work>/layout.json --figure <output>/figure.png \\
      [--target portrait] [--target-aspect 3:4] [--expect-format PNG] \\
      [--verdict <work>/verdict.json]

Anything it cannot measure is recorded `skipped`, never `pass`.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import relmap as R  # noqa: E402


# --------------------------------------------------------------------------
# target layout parsing
# --------------------------------------------------------------------------

_ASPECT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[:：/x×]\s*(\d+(?:\.\d+)?)")


def parse_target(explicit_orientation: Optional[str], explicit_aspect: Optional[str],
                 *sources: Any) -> Dict[str, Any]:
    """Resolve the requested target layout from the CLI and the case material."""
    out: Dict[str, Any] = {"orientation": None, "aspect": None, "evidence": []}
    if explicit_orientation:
        out["orientation"] = explicit_orientation.strip().casefold()
        out["evidence"].append("operator --target")
    if explicit_aspect:
        m = _ASPECT_RE.search(explicit_aspect)
        if m:
            out["aspect"] = float(m.group(1)) / float(m.group(2))
            out["evidence"].append("operator --target-aspect")
    blob_parts: List[str] = []
    for src in sources:
        if src is None:
            continue
        blob_parts.append(src if isinstance(src, str)
                          else json.dumps(src, ensure_ascii=False))
    blob = "\n".join(blob_parts)
    if out["orientation"] is None and blob:
        low = blob.casefold()
        words = {
            "portrait": ("portrait", "竖版", "竖排", "竖向", "纵向", "纵版", "vertical", "竖图"),
            "landscape": ("landscape", "横版", "横排", "横向", "horizontal", "横图"),
        }
        last: Dict[str, int] = {}
        for name, toks in words.items():
            pos = max((low.rfind(t) for t in toks), default=-1)
            if pos >= 0:
                last[name] = pos
        if len(last) == 1:
            out["orientation"] = next(iter(last))
            out["evidence"].append(f"case text says {out['orientation']}")
        elif len(last) == 2:
            # "把横版改成竖版" names the source first and the destination last.
            # Taking the later mention is a heuristic; it is recorded as one so
            # the caller can override it with --target.
            out["orientation"] = max(last, key=lambda k: last[k])
            out["evidence"].append(
                "both orientations are named in the case text; took the later-mentioned "
                f"one ({out['orientation']}) as the destination -- override with --target "
                "if that is wrong")
    if out["aspect"] is None and blob:
        m = _ASPECT_RE.search(blob)
        if m:
            try:
                a, b = float(m.group(1)), float(m.group(2))
                if 0 < a < 100 and 0 < b < 100:
                    out["aspect"] = a / b
                    out["evidence"].append(f"case text ratio {m.group(0)}")
            except ValueError:
                pass
    return out


# --------------------------------------------------------------------------
# check 1 -- relation fidelity
# --------------------------------------------------------------------------

def check_relation_fidelity(v: R.Verdict, spec: Dict[str, Any], layout: Dict[str, Any],
                            rules: Dict[str, Any]) -> None:
    spec_edges: List[Dict[str, Any]] = spec["edges"]
    lay_edges: List[Dict[str, Any]] = layout["edges"]
    if not spec_edges:
        v.record("relation_fidelity", "skipped",
                 {"reason": "no relations could be parsed from the case input"},
                 "No relation list was found in the case input, so the arrows cannot be "
                 "checked against anything. Locate the file or passage that states the "
                 "correct relations, pass it with --relations, and re-run. Do not report "
                 "the arrows as verified.")
        return

    lay_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in lay_edges:
        lay_by_key.setdefault(e["key"], []).append(e)
    lay_unordered: Dict[frozenset, List[Dict[str, Any]]] = {}
    for e in lay_edges:
        lay_unordered.setdefault(frozenset(e["key"]), []).append(e)
    spec_keys = {e["key"] for e in spec_edges}
    spec_unordered = {frozenset(e["key"]) for e in spec_edges}

    missing: List[str] = []
    reversed_: List[str] = []
    type_mismatch: List[str] = []
    type_undeclared: List[str] = []
    direction_ambiguous: List[str] = []
    matched_layout: set = set()

    for se in spec_edges:
        a, b = se["key"]
        forward = lay_by_key.get((a, b)) or []
        backward = lay_by_key.get((b, a)) or []
        bidi_hit = [e for e in forward + backward if e["bidirectional"]]
        label = f"{se['from']} -> {se['to']}"
        if se.get("bidirectional"):
            if bidi_hit or (forward and backward):
                for e in forward + backward:
                    matched_layout.add(e["index"])
                hit = (bidi_hit or forward)[0]
            else:
                if forward or backward:
                    one = (forward or backward)[0]
                    matched_layout.add(one["index"])
                    direction_ambiguous.append(
                        f"{se['from']} <-> {se['to']} is a two-way relation but the figure "
                        f"draws only {one['from']} -> {one['to']}; draw arrowheads at both ends")
                    continue
                missing.append(f"{se['from']} <-> {se['to']}")
                continue
        elif forward:
            for e in forward:
                matched_layout.add(e["index"])
            hit = forward[0]
            if hit["bidirectional"]:
                direction_ambiguous.append(
                    f"{label} is one-way in the relation list but the figure draws it with "
                    f"arrowheads at both ends; remove the arrowhead at the {se['from']} end")
        elif backward:
            for e in backward:
                matched_layout.add(e["index"])
            if (b, a) in spec_keys:
                missing.append(label)
                continue
            reversed_.append(
                f"{label} is drawn backwards as {se['to']} -> {se['from']}; move the "
                f"arrowhead to the {se['to']} end")
            continue
        else:
            missing.append(label)
            continue
        want, got = se.get("type"), hit.get("type")
        if want and not got:
            type_undeclared.append(
                f"{label} should read as '{want}' but the edge record in layout.json "
                f"declares no arrow type; add \"type\": \"{want}\" and make sure the drawn "
                f"arrowhead matches it")
        elif want and got and want != got:
            type_mismatch.append(
                f"{label} must read as '{want}' but the figure draws '{got}'; change the "
                f"arrowhead to the '{want}' form")

    extra: List[str] = []
    unknown_endpoint: List[str] = []
    node_keys = _layout_node_keys(layout)
    for e in lay_edges:
        for side in (0, 1):
            if e["key"][side] not in node_keys:
                unknown_endpoint.append(
                    f"edge {e['from']} -> {e['to']} attaches to '{e['from'] if side == 0 else e['to']}', "
                    f"which is not one of the node boxes in layout.json; either add that node "
                    f"box or reconnect the arrow to the node the relation list names")
        if e["index"] in matched_layout:
            continue
        if frozenset(e["key"]) in spec_unordered:
            continue
        extra.append(
            f"{e['from']} -> {e['to']} is drawn but is not in the relation list; delete it")

    detail = {
        "spec_edge_count": len(spec_edges), "layout_edge_count": len(lay_edges),
        "missing_edges": missing, "reversed_edges": reversed_,
        "extra_edges": extra, "arrow_type_mismatch": type_mismatch,
        "arrow_type_undeclared": type_undeclared,
        "direction_ambiguous": direction_ambiguous,
        "unknown_endpoints": sorted(set(unknown_endpoint)),
        "spec_warnings": spec.get("warnings") or [],
    }
    hard = missing + reversed_ + extra + type_mismatch + direction_ambiguous + \
        sorted(set(unknown_endpoint))
    if hard:
        head = (f"{len(missing)} missing, {len(reversed_)} reversed, {len(extra)} extra, "
                f"{len(type_mismatch)} wrong-type arrow(s). Fix each one and regenerate:")
        v.record("relation_fidelity", "fail", detail, head + "\n  - " + "\n  - ".join(hard))
    elif type_undeclared:
        v.record("relation_fidelity", "warn", detail,
                 "Every relation is connected the right way round. Arrow semantics are not "
                 "declared for: " + "; ".join(type_undeclared))
    else:
        v.record("relation_fidelity", "pass", detail,
                 f"All {len(spec_edges)} relations are present, connect the named endpoints, "
                 f"and point the way the relation list specifies.")


def _layout_node_keys(layout: Dict[str, Any]) -> set:
    keys: set = set()
    for n in layout["nodes"]:
        keys.add(n["key"])
        keys.update(n.get("aliases") or [])
    return keys


# --------------------------------------------------------------------------
# check 2 -- node inventory
# --------------------------------------------------------------------------

def check_node_inventory(v: R.Verdict, spec: Dict[str, Any], layout: Dict[str, Any]) -> None:
    spec_names = {R.norm_name(n): n for n in spec["nodes"]}
    if not spec_names:
        v.record("node_inventory", "skipped",
                 {"reason": "no node list could be parsed from the case input"},
                 "The case's node list could not be read, so completeness cannot be "
                 "checked. Find it and pass it with --relations.")
        return
    have = _layout_node_keys(layout)
    missing = [spec_names[k] for k in spec_names if k not in have]
    extra = [n["name"] for n in layout["nodes"]
             if n["key"] not in spec_names and not (set(n.get("aliases") or []) & set(spec_names))]
    dupes: Dict[str, int] = {}
    for n in layout["nodes"]:
        dupes[n["key"]] = dupes.get(n["key"], 0) + 1
    repeated = [n for n, c in dupes.items() if c > 1]
    unnamed = [n["id"] for n in layout["nodes"] if not n["name"]]
    detail = {"spec_node_count": len(spec_names), "layout_node_count": len(layout["nodes"]),
              "missing_nodes": missing, "unexpected_nodes": extra,
              "repeated_node_keys": repeated, "unnamed_boxes": unnamed}
    if missing or unnamed:
        msgs = []
        if missing:
            msgs.append("These nodes from the relation list have no box in the new layout: "
                        + ", ".join(missing)
                        + ". Add each one with its visible text label. Making room by dropping "
                          "a node is explicitly forbidden by this task -- make the canvas "
                          "taller or the boxes smaller instead.")
        if unnamed:
            msgs.append("These boxes carry no readable name: " + ", ".join(unnamed))
        v.record("node_inventory", "fail", detail, " ".join(msgs))
    elif extra or repeated:
        bits = []
        if extra:
            bits.append("boxes not in the relation list: " + ", ".join(extra)
                        + " (legitimate if they are the original figure's titles or "
                          "annotations -- say which in the change record)")
        if repeated:
            bits.append("the same node name appears in more than one box: "
                        + ", ".join(repeated))
        v.record("node_inventory", "warn", detail,
                 "All required nodes are present. Also present: " + "; ".join(bits))
    else:
        v.record("node_inventory", "pass", detail,
                 f"All {len(spec_names)} nodes from the relation list have a labelled box.")


# --------------------------------------------------------------------------
# check 3 -- legibility
# --------------------------------------------------------------------------

def check_legibility(v: R.Verdict, layout: Dict[str, Any], rules: Dict[str, Any]) -> None:
    tol = float(rules["box_overlap_tolerance_px"])
    gap_min = float(rules["min_node_gap_px"])
    chord_min = float(rules["edge_through_node_min_chord_px"])
    clearance = float(rules["edge_node_clearance_px"])
    lab_min = float(rules["label_edge_min_overlap_px"])
    font_min = float(rules["min_font_px"])

    nodes = layout["nodes"]
    nodes_by_key = {n["key"]: n for n in nodes}
    for n in nodes:
        for alias in n.get("aliases") or []:
            nodes_by_key.setdefault(alias, n)

    node_overlaps: List[str] = []
    tight: List[str] = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a, b = nodes[i], nodes[j]
            dx, dy = R.overlap_extent(a["box"], b["box"])
            if dx > tol and dy > tol:
                node_overlaps.append(
                    f"node boxes '{a['name']}' and '{b['name']}' overlap by "
                    f"{dx:.0f}x{dy:.0f} px; separate them")
            else:
                g = R.box_gap(a["box"], b["box"])
                if g < gap_min:
                    tight.append(f"'{a['name']}' and '{b['name']}' are only {g:.0f} px apart")

    # Every text rectangle in the figure, with what owns it.
    labels: List[Dict[str, Any]] = []
    for n in nodes:
        if n["label_box"]:
            labels.append({"text": n["name"], "box": n["label_box"],
                           "owner": ("node", n["key"]), "font_px": n["font_px"]})
    for e in layout["edges"]:
        if e["label_box"]:
            labels.append({"text": str(e.get("label") or f"{e['from']}->{e['to']}"),
                           "box": e["label_box"], "owner": ("edge", e["index"]),
                           "font_px": e["font_px"]})
    for t in layout["text_blocks"]:
        labels.append({"text": t["text"], "box": t["box"], "owner": ("text", t["text"]),
                       "font_px": t["font_px"]})

    label_overlaps: List[str] = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            a, b = labels[i], labels[j]
            if a["owner"] == b["owner"]:
                continue
            dx, dy = R.overlap_extent(a["box"], b["box"])
            if dx > tol and dy > tol:
                label_overlaps.append(
                    f"the text '{_short(a['text'])}' and the text '{_short(b['text'])}' "
                    f"overlap by {dx:.0f}x{dy:.0f} px; move one of them")

    # A node's own label legitimately sits inside its own box; another node's
    # box covering a label is occlusion.
    label_under_node: List[str] = []
    for lab in labels:
        for n in nodes:
            if lab["owner"] == ("node", n["key"]):
                continue
            dx, dy = R.overlap_extent(lab["box"], n["box"])
            if dx > tol and dy > tol:
                label_under_node.append(
                    f"the text '{_short(lab['text'])}' is covered by the node box "
                    f"'{n['name']}' over {dx:.0f}x{dy:.0f} px")

    arrow_through_node: List[str] = []
    arrow_grazes_node: List[str] = []
    label_on_arrow: List[str] = []
    polys: Dict[int, List[Tuple[float, float]]] = {}
    unrouted: List[str] = []
    for e in layout["edges"]:
        poly = R.edge_route(e)
        if not poly:
            unrouted.append(f"{e['from']} -> {e['to']}")
            continue
        polys[e["index"]] = poly
        endpoints = set(e["key"])
        for n in nodes:
            if n["key"] in endpoints or (set(n.get("aliases") or []) & endpoints):
                continue
            chord = R.polyline_box_chord(poly, n["box"])
            if chord > chord_min:
                arrow_through_node.append(
                    f"the arrow {e['from']} -> {e['to']} runs {chord:.0f} px through the "
                    f"node box '{n['name']}', which reads as if it connected there; "
                    f"route it around")
            elif chord <= 0 and clearance > 0:
                near = R.polyline_box_chord(poly, _grow(n["box"], clearance))
                if near > chord_min:
                    arrow_grazes_node.append(
                        f"the arrow {e['from']} -> {e['to']} passes within {clearance:.0f} px "
                        f"of '{n['name']}'")
        for lab in labels:
            if lab["owner"] == ("edge", e["index"]):
                continue
            chord = R.polyline_box_chord(poly, lab["box"])
            if chord > lab_min:
                label_on_arrow.append(
                    f"the arrow {e['from']} -> {e['to']} crosses the text "
                    f"'{_short(lab['text'])}' for {chord:.0f} px; move the text off the "
                    f"line or add a white halo behind it")

    crossings = 0
    for i, pa in polys.items():
        for j, pb in polys.items():
            if j <= i:
                continue
            crossings += R.polylines_cross_count(pa, pb)

    fonts = [lab["font_px"] for lab in labels if lab["font_px"] is not None]
    small = [f"'{_short(lab['text'])}' at {lab['font_px']:.0f} px" for lab in labels
             if lab["font_px"] is not None and lab["font_px"] < font_min]
    undeclared_fonts = sum(1 for lab in labels if lab["font_px"] is None)

    detail = {
        "node_box_overlaps": node_overlaps, "tight_node_gaps": tight,
        "text_overlaps": label_overlaps, "text_under_node_box": label_under_node,
        "arrow_through_unrelated_node": arrow_through_node,
        "arrow_near_unrelated_node": arrow_grazes_node,
        "arrow_crosses_text": label_on_arrow,
        "arrow_arrow_crossings": crossings,
        "edges_with_declared_route": len(polys), "edges_total": len(layout["edges"]),
        "edges_without_declared_route": unrouted,
        "text_rect_count": len(labels), "fonts_declared": len(fonts),
        "fonts_undeclared": undeclared_fonts,
        "min_font_px": min(fonts) if fonts else None,
        "fonts_below_minimum": small,
        "thresholds": {"min_font_px": font_min, "min_node_gap_px": gap_min,
                       "edge_through_node_min_chord_px": chord_min,
                       "label_edge_min_overlap_px": lab_min},
    }
    hard = node_overlaps + label_overlaps + label_under_node + arrow_through_node + \
        label_on_arrow
    if small:
        hard.append(f"text below the {font_min:.0f} px legibility floor: " + "; ".join(small))
    if hard:
        v.record("legibility", "fail", detail,
                 f"The re-laid-out figure has {len(hard)} readability defect(s). Each one is "
                 "a thing a reader would misread, so fix it rather than disclose it:\n  - "
                 + "\n  - ".join(hard))
        return

    soft: List[str] = []
    if unrouted:
        soft.append(f"{len(unrouted)} of {len(layout['edges'])} arrows declare no "
                    f'"points" polyline ({", ".join(unrouted[:5])}'
                    f'{", ..." if len(unrouted) > 5 else ""}), so for those arrows the '
                    "checks for running through an unrelated node box, crossing a text "
                    "label, or crossing another arrow did NOT run. Add the waypoints you "
                    "actually drew to get them measured; a centre-to-centre line is not "
                    "assumed, because that would report defects the figure does not have.")
    if tight:
        soft.append(f"node boxes closer than {gap_min:.0f} px: " + "; ".join(tight[:6]))
    if arrow_grazes_node:
        soft.append("arrows passing close to an unrelated box: "
                    + "; ".join(arrow_grazes_node[:6]))
    if crossings:
        soft.append(f"{crossings} arrow-arrow crossing(s). Crossings are normal in a dense "
                    "relation diagram and are not an error; state the count in the change "
                    "record so a reader knows it was deliberate.")
    if undeclared_fonts:
        soft.append(f"{undeclared_fonts} of {len(labels)} text rectangles declare no "
                    "font_px, so their size could not be checked")
    if not labels:
        soft.append("layout.json declares no label_box or text_blocks at all, so text "
                    "overlap and font size could not be checked. Add a label_box to every "
                    "node and to every labelled arrow to get this measured.")
    if soft:
        v.record("legibility", "warn", detail,
                 "No overlap, occlusion or undersized text. Worth stating in the change "
                 "record: " + "; ".join(soft))
    else:
        v.record("legibility", "pass", detail,
                 f"No box overlap, no text occlusion, no arrow running through an unrelated "
                 f"node, no text crossed by an arrow, smallest text {min(fonts):.0f} px."
                 if fonts else
                 "No box overlap, no text occlusion, no arrow running through an unrelated "
                 "node, no text crossed by an arrow.")


def _grow(box: Sequence[float], amount: float) -> Tuple[float, float, float, float]:
    return (box[0] - amount, box[1] - amount, box[2] + amount, box[3] + amount)


def _short(text: str, limit: int = 28) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --------------------------------------------------------------------------
# check 4 -- layout target
# --------------------------------------------------------------------------

def check_layout_target(v: R.Verdict, layout: Dict[str, Any], target: Dict[str, Any],
                        rules: Dict[str, Any]) -> None:
    cw, ch = layout["canvas"]
    margin = float(rules["min_canvas_margin_px"])
    atol = float(rules["target_aspect_tolerance"])
    got_orient = layout["orientation"]
    got_aspect = cw / ch

    outside: List[str] = []
    in_margin: List[str] = []
    boxes: List[Tuple[str, Sequence[float]]] = [(n["name"], n["box"]) for n in layout["nodes"]]
    boxes += [(n["name"] + " label", n["label_box"]) for n in layout["nodes"] if n["label_box"]]
    boxes += [(f"label of {e['from']}->{e['to']}", e["label_box"])
              for e in layout["edges"] if e["label_box"]]
    boxes += [(t["text"], t["box"]) for t in layout["text_blocks"]]
    for name, box in boxes:
        if box[0] < 0 or box[1] < 0 or box[2] > cw or box[3] > ch:
            outside.append(f"'{_short(name)}' at [{box[0]:.0f},{box[1]:.0f},{box[2]:.0f},"
                           f"{box[3]:.0f}] sticks outside the {cw:.0f}x{ch:.0f} canvas")
        elif (box[0] < margin or box[1] < margin or box[2] > cw - margin
              or box[3] > ch - margin):
            in_margin.append(f"'{_short(name)}' reaches into the {margin:.0f} px margin")

    detail = {"canvas": [cw, ch], "orientation": got_orient,
              "aspect": round(got_aspect, 4),
              "target_orientation": target.get("orientation"),
              "target_aspect": round(target["aspect"], 4) if target.get("aspect") else None,
              "target_evidence": target.get("evidence"),
              "boxes_outside_canvas": outside, "boxes_in_margin": in_margin,
              "margin_px": margin}

    hard: List[str] = list(outside)
    if target.get("orientation") and target["orientation"] not in ("", "unknown"):
        if got_orient != target["orientation"]:
            hard.append(f"the case asks for a {target['orientation']} figure but the canvas is "
                        f"{cw:.0f}x{ch:.0f}, which is {got_orient}; swap the canvas "
                        f"proportions and reflow the nodes into columns rather than rows")
    if target.get("aspect"):
        if abs(got_aspect - target["aspect"]) / target["aspect"] > atol:
            hard.append(f"the case asks for an aspect of {target['aspect']:.3f} but the canvas "
                        f"is {got_aspect:.3f}; resize the canvas to "
                        f"{int(round(ch * target['aspect']))}x{int(ch)} or "
                        f"{int(cw)}x{int(round(cw / target['aspect']))}")
    if hard:
        v.record("layout_target", "fail", detail,
                 "The target page shape is not met:\n  - " + "\n  - ".join(hard))
        return
    if not target.get("orientation") and not target.get("aspect"):
        v.record("layout_target", "skipped", detail,
                 f"No target orientation or aspect could be read from the case input, so the "
                 f"page shape was not checked. The canvas is {cw:.0f}x{ch:.0f} ({got_orient}). "
                 f"Read the case's layout requirement, pass it with --target / "
                 f"--target-aspect, and re-run; state the requirement in the change record.")
        return
    if in_margin:
        v.record("layout_target", "warn", detail,
                 f"Canvas is {cw:.0f}x{ch:.0f} ({got_orient}), as requested, and nothing is "
                 f"clipped. Content reaching into the margin: " + "; ".join(in_margin[:6]))
        return
    v.record("layout_target", "pass", detail,
             f"Canvas {cw:.0f}x{ch:.0f} is {got_orient} as the case requires, and every box "
             f"sits inside it with at least {margin:.0f} px of margin.")


# --------------------------------------------------------------------------
# check 5 -- plan / image consistency
# --------------------------------------------------------------------------

def check_plan_image(v: R.Verdict, layout: Dict[str, Any], figure: Optional[Path],
                     rules: Dict[str, Any]) -> None:
    if figure is None or not figure.is_file():
        v.record("plan_image_consistency", "skipped",
                 {"reason": "no figure file to compare against"},
                 "layout.json was checked on its own; without the saved figure there is no "
                 "evidence that it describes the image you produced. Pass --figure.")
        return
    if figure.suffix.lower() in R.VECTOR_SUFFIXES:
        v.record("plan_image_consistency", "skipped",
                 {"reason": "vector deliverable", "path": str(figure)},
                 "The deliverable is a vector file, so the ink probe (which needs a raster) "
                 "did not run. figure_valid still parses it. Confirm by eye that layout.json "
                 "matches the drawing and say so in the change record.")
        return
    try:
        R.require_imaging()
    except R.DepMissing as exc:
        v.record("plan_image_consistency", "skipped", {"reason": str(exc)},
                 f"Pillow/numpy are not installed, so the figure could not be probed: {exc}. "
                 f"Every geometric result below comes from layout.json alone -- say so in "
                 f"result.json uncertainty.")
        return
    try:
        w, h, fmt = R.image_size(figure)
        bg = R.background_colour(figure)
    except Exception as exc:  # noqa: BLE001 -- any decode failure
        v.record("plan_image_consistency", "fail",
                 {"error": f"{type(exc).__name__}: {exc}", "path": str(figure)},
                 f"The figure at {figure} could not be opened as an image "
                 f"({type(exc).__name__}). Re-save it as a valid raster.")
        return
    cw, ch = layout["canvas"]
    size_ok = abs(w - cw) < 1 and abs(h - ch) < 1
    empty: List[str] = []
    offcanvas: List[str] = []
    fracs: Dict[str, float] = {}
    floor = float(rules["empty_box_ink_frac"])
    tol = int(rules["background_tolerance"])
    for n in layout["nodes"]:
        frac = R.ink_fraction(figure, n["box"], bg, tol)
        if frac is None:
            offcanvas.append(n["name"])
            continue
        fracs[n["name"]] = round(frac, 5)
        if frac < floor:
            empty.append(f"'{n['name']}' (box [{n['box'][0]:.0f},{n['box'][1]:.0f},"
                         f"{n['box'][2]:.0f},{n['box'][3]:.0f}] is blank, ink "
                         f"fraction {frac:.4f})")
    detail = {"figure": str(figure), "figure_size": [w, h], "figure_format": fmt,
              "declared_canvas": [cw, ch], "size_matches": size_ok,
              "background_rgb": list(bg), "ink_fraction_by_node": fracs,
              "blank_node_boxes": empty, "boxes_off_canvas": offcanvas,
              "ink_floor": floor}
    problems: List[str] = []
    if not size_ok:
        problems.append(f"layout.json declares a {cw:.0f}x{ch:.0f} canvas but {figure.name} is "
                        f"{w}x{h}. Every coordinate checked above is therefore in the wrong "
                        f"frame. Correct layout.json to the real pixel size (or re-render the "
                        f"figure at the declared size) and re-run.")
    if offcanvas:
        problems.append("these node boxes fall entirely outside the image: "
                        + ", ".join(offcanvas))
    if empty:
        problems.append("these node boxes are blank in the saved figure, so layout.json does "
                        "not describe what was drawn: " + "; ".join(empty)
                        + ". Re-read your own output and write the boxes where the nodes "
                          "really are -- a layout.json that disagrees with the figure makes "
                          "every other check meaningless.")
    if problems:
        v.record("plan_image_consistency", "fail", detail,
                 "layout.json and the saved figure disagree:\n  - " + "\n  - ".join(problems))
    else:
        v.record("plan_image_consistency", "pass", detail,
                 f"{figure.name} is {w}x{h}, exactly the canvas layout.json declares, and all "
                 f"{len(fracs)} declared node boxes contain ink. The geometric results above "
                 f"therefore describe the figure that was actually produced. Note what this "
                 f"does NOT prove: the box contents are not read back as text.")


# --------------------------------------------------------------------------
# check 6 -- figure validity
# --------------------------------------------------------------------------

def check_figure_valid(v: R.Verdict, figure: Optional[Path], expect_format: Optional[str],
                       rules: Dict[str, Any]) -> None:
    if figure is None:
        v.record("figure_valid", "skipped", {"reason": "no --figure given"},
                 "No deliverable path was given, so the output file was not checked.")
        return
    detail: Dict[str, Any] = {"path": str(figure)}
    if not figure.exists():
        v.record("figure_valid", "fail", detail,
                 f"The contract requires a figure at {figure} and there is no file there. In "
                 f"this task a missing artifact scores zero while an honest partial does not "
                 f"-- write the file.")
        return
    size = figure.stat().st_size
    detail["bytes"] = size
    if size == 0:
        v.record("figure_valid", "fail", detail,
                 f"{figure} is zero bytes. Re-save the figure.")
        return
    want = (expect_format or figure.suffix.lstrip(".")).upper()
    if figure.suffix.lower() in R.VECTOR_SUFFIXES:
        rep = R.svg_report(figure, float(rules["svg_embedded_raster_area_frac"]))
        detail["svg"] = rep
        if not rep["is_svg"]:
            v.record("figure_valid", "fail", detail,
                     f"{figure.name} has an .svg name but no <svg> element. Save real SVG.")
        elif rep["raster_is_whole_canvas"]:
            v.record("figure_valid", "fail", detail,
                     f"{figure.name} is an SVG wrapper around a full-canvas bitmap. The "
                     f"contract asks for a vector figure: emit real vector nodes, arrows "
                     f"and text.")
        elif rep["drawing_elements"] < 2:
            v.record("figure_valid", "warn", detail,
                     f"{figure.name} parses as SVG but contains only "
                     f"{rep['drawing_elements']} drawing element(s). Check it is not empty.")
        else:
            v.record("figure_valid", "pass", detail,
                     f"{figure.name} is a {size} byte SVG with {rep['drawing_elements']} "
                     f"vector elements and no smuggled full-canvas bitmap.")
        return
    try:
        Image, _np = R.require_imaging()
    except R.DepMissing as exc:
        head = figure.open("rb").read(12)
        looks_png = head.startswith(b"\x89PNG\r\n\x1a\n")
        detail["magic_png"] = looks_png
        v.record("figure_valid", "warn" if looks_png else "skipped", detail,
                 f"Pillow is absent ({exc}), so {figure.name} was only checked by magic "
                 f"bytes ({'looks like a PNG' if looks_png else 'unrecognised header'}). "
                 f"Disclose that the deliverable was not fully validated.")
        return
    try:
        with Image.open(figure) as im:
            im.load()
            detail.update({"width": im.width, "height": im.height,
                           "format": im.format, "mode": im.mode})
    except Exception as exc:  # noqa: BLE001
        v.record("figure_valid", "fail", detail,
                 f"{figure.name} does not open as an image ({type(exc).__name__}: {exc}). It "
                 f"is truncated or not an image. Re-save it.")
        return
    got = (detail.get("format") or "").upper()
    alias = {"JPG": "JPEG", "TIF": "TIFF"}
    if alias.get(want, want) != alias.get(got, got):
        v.record("figure_valid", "fail", detail,
                 f"The contract asks for {want} but {figure.name} is {got}. Re-save in "
                 f"{want} at the same pixel size.")
        return
    v.record("figure_valid", "pass", detail,
             f"{figure.name} opens as a {detail['width']}x{detail['height']} {got} "
             f"({size} bytes) and is directly usable.")


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

def run(relations: Any, layout_obj: Any, figure: Optional[Path],
        target: Dict[str, Any], rules: Dict[str, Any],
        expect_format: Optional[str] = None) -> R.Verdict:
    v = R.Verdict({"rules_source": rules.get("_source"),
                   "dependencies": R.dep_report()})
    spec = R.parse_relation_spec(relations) if relations is not None else \
        {"nodes": [], "edges": [], "warnings": ["no relation document supplied"],
         "target_layout": {}}
    try:
        layout = R.parse_layout(layout_obj)
    except R.PlanError as exc:
        for name in ("relation_fidelity", "node_inventory", "legibility",
                     "layout_target", "plan_image_consistency"):
            v.record(name, "skipped", {"reason": f"layout.json unusable: {exc}"},
                     f"layout.json could not be read, so this was not measured. {exc}")
        check_figure_valid(v, figure, expect_format, rules)
        v.context["layout_error"] = str(exc)
        return v
    v.context["layout"] = {"canvas": list(layout["canvas"]),
                           "nodes": len(layout["nodes"]), "edges": len(layout["edges"])}
    v.context["spec"] = {"nodes": len(spec["nodes"]), "edges": len(spec["edges"])}
    check_relation_fidelity(v, spec, layout, rules)
    check_node_inventory(v, spec, layout)
    check_legibility(v, layout, rules)
    check_layout_target(v, layout, target, rules)
    check_plan_image(v, layout, figure, rules)
    check_figure_valid(v, figure, expect_format, rules)
    return v


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layout", required=True, help="the model's layout.json")
    ap.add_argument("--relations", help="the case's authoritative relation list (JSON)")
    ap.add_argument("--figure", help="the deliverable figure")
    ap.add_argument("--target", help="portrait | landscape")
    ap.add_argument("--target-aspect", help='e.g. "3:4"')
    ap.add_argument("--expect-format", help="PNG, SVG, ... default: the figure's extension")
    ap.add_argument("--case", help="case.json, read for extra target-layout evidence")
    ap.add_argument("--task-text", help="task.md, read for the target-layout wording")
    ap.add_argument("--rules", help="override rules/layout_rules.yaml")
    ap.add_argument("--verdict", help="where to write verdict.json")
    args = ap.parse_args(list(argv) if argv is not None else None)

    rules = R.load_rules(args.rules)
    layout_obj: Any
    try:
        layout_obj = R.read_json(args.layout)
    except (OSError, json.JSONDecodeError) as exc:
        layout_obj = {"_unreadable": f"{type(exc).__name__}: {exc}"}
    relations = None
    if args.relations:
        try:
            relations = R.read_json(args.relations)
        except (OSError, json.JSONDecodeError) as exc:
            relations = None
            R.eprint(f"relations file unreadable: {exc}")
    task_text = None
    if args.task_text and Path(args.task_text).is_file():
        task_text = Path(args.task_text).read_text(encoding="utf-8", errors="replace")
    case_obj = None
    if args.case and Path(args.case).is_file():
        try:
            case_obj = R.read_json(args.case)
        except json.JSONDecodeError:
            case_obj = None
    target = parse_target(args.target, args.target_aspect, relations, case_obj, task_text)

    v = run(relations, layout_obj, Path(args.figure).resolve() if args.figure else None,
            target, rules, args.expect_format)
    out = v.to_dict()
    dest = Path(args.verdict) if args.verdict else R.resolve_work_dir() / "verdict.json"
    R.write_json(dest, out)
    out["verdict_path"] = str(dest.resolve())
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
