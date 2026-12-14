#!/usr/bin/env python3
"""Stage 3: measure every invariant of a label correction, and write the
deliverables. Always exits 0 -- the verdict is a file, not an exit code.

  python3 scripts/verify.py --plan <work>/textplan.json --generated <model answer>
  python3 scripts/verify.py --plan <work>/textplan.json --no-generation

Checks, each reported as pass | fail | advisory | skipped. Nothing that could
not be measured is ever reported as pass.

  plan_integrity        ids, boxes, fonts, canvas, joiner all usable
  text_provenance       every text fragment occurs VERBATIM in the supplied
                        material. This is the anti-invention guard: a label the
                        material never stated cannot pass.
  text_assembly         final_text == components joined by the declared joiner
  term_table_conformance  pairings match the supplied 中英对照表 exactly
  symbol_hygiene        scientific symbols present, named, codepoints dumped
  language_conformance  the delivered language version is the requested one
  bilingual_pairing     both language forms present and tied to one label id
  label_geometry        overlap, occlusion, margin, minimum size, size balance
  bbox_plausibility     declared box can physically hold the declared text
  nontarget_invariance  nothing outside the label regions moved
  output_validity       the file opens, is the contracted format, same canvas

Findings split two ways:
  must_fix       regenerate and run this again. Each item is phrased as an
                 instruction to the image model.
  must_disclose  cannot be fixed by regenerating, or is a judgement call. Each
                 item is copied verbatim into result.json -> uncertainty.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # keep the installed skill directory clean

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import textlib as T  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent


class Report:
    def __init__(self) -> None:
        self.checks: Dict[str, str] = {}
        self.must_fix: List[Dict[str, Any]] = []
        self.must_disclose: List[str] = []
        self.metrics: Dict[str, Any] = {}

    def set(self, name: str, state: str) -> None:
        order = {"pass": 0, "advisory": 1, "skipped": 1, "fail": 2}
        prev = self.checks.get(name)
        if prev is None or order[state] > order[prev]:
            self.checks[name] = state

    def fix(self, check: str, message: str, **extra: Any) -> None:
        self.set(check, "fail")
        item = {"check": check, "instruction": message}
        item.update(extra)
        self.must_fix.append(item)

    def disclose(self, check: str, message: str) -> None:
        self.set(check, "advisory")
        if message not in self.must_disclose:
            self.must_disclose.append(message)

    def skip(self, check: str, message: str) -> None:
        self.set(check, "skipped")
        if message not in self.must_disclose:
            self.must_disclose.append(message)


def active(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [l for l in plan.get("labels", []) if l.get("action") != "delete"]


# --------------------------------------------------------------------------- #
# 1. text: provenance, assembly, term table, symbols
# --------------------------------------------------------------------------- #


def check_text(plan: Dict[str, Any], material: Dict[str, str], rules: Dict[str, Any],
               pairs: List[Dict[str, Any]], rep: Report) -> List[Dict[str, Any]]:
    """Returns the per-label record that goes into labels_check.json."""
    records: List[Dict[str, Any]] = []
    joiners = rules["joiners"]
    unsourced = 0
    confusable_divergences = 0
    assembly_bad = 0
    if not material:
        rep.skip("text_provenance",
                 "No supplied text material could be read, so no label text could be traced "
                 "back to a source. Text accuracy was NOT verified. Name the case material "
                 "with --material, or state in result.json that the correct text came from "
                 "somewhere this run could not read.")

    for lab in plan.get("labels", []):
        rec: Dict[str, Any] = {
            "id": lab.get("id"), "role": lab.get("role"), "locator": lab.get("locator"),
            "action": lab.get("action", "replace"), "old_text": lab.get("old_text"),
            "final_text": lab.get("final_text"),
            "final_text_codepoints": T.codepoint_dump(str(lab.get("final_text") or "")),
            "language": lab.get("language") or T.script_of(str(lab.get("final_text") or "")),
            "bbox": lab.get("bbox"), "font_px": lab.get("font_px"),
            "lines": len(str(lab.get("final_text") or "").split("\n")),
            "components": [], "findings": [],
        }
        if rec["action"] == "delete":
            rec["final_text"] = None
            records.append(rec)
            continue

        final = T.nfc(str(lab.get("final_text") or ""))
        comps = lab.get("components") or [{"text": final, "lang": rec["language"],
                                           "source": "declared as whole label"}]
        # --- provenance, per component ------------------------------------
        for ci, comp in enumerate(comps):
            ctext = T.nfc(str(comp.get("text") or ""))
            crec: Dict[str, Any] = {"text": ctext, "lang": comp.get("lang"),
                                    "declared_source": comp.get("source"),
                                    "codepoints": T.codepoint_dump(ctext),
                                    "provenance": None}
            hit = next(((src, txt.find(ctext)) for src, txt in material.items()
                        if ctext and ctext in txt), None)
            if hit:
                crec["provenance"] = {"file": hit[0], "offset": hit[1], "match": "verbatim"}
            elif material and ctext:
                near = None
                for src, txt in material.items():
                    found = T.find_confusable_source(ctext, txt)
                    if found:
                        near = (src, found)
                        break
                if near:
                    confusable_divergences += 1
                    src, (s0, _s1, raw) = near
                    diff = T.first_difference(ctext, raw) or {}
                    crec["provenance"] = {"file": src, "offset": s0,
                                          "match": "confusable-only divergence",
                                          "source_text": raw}
                    rep.fix(
                        "text_provenance",
                        f"Label {lab.get('id')} component {ci}: you wrote {ctext!r} but the case "
                        f"material at {Path(src).name} offset {s0} says {raw!r}. The strings "
                        f"differ at character index {diff.get('index')}: you have "
                        f"{diff.get('actual_char')}, the material has {diff.get('expected_char')}. "
                        "Render the material's character, not the look-alike. Copy the string "
                        "from the material instead of retyping it.",
                        label=lab.get("id"), component=ci, yours=ctext, material=raw,
                        difference=diff)
                else:
                    unsourced += 1
                    rep.fix(
                        "text_provenance",
                        f"Label {lab.get('id')} component {ci}: {ctext!r} appears nowhere in the "
                        f"supplied material ({', '.join(Path(p).name for p in material)}). "
                        "Every character you put in the figure must come from the case's correct "
                        "text or its 中英对照表. Do not translate, abbreviate, expand or invent "
                        "wording. If the material really does state it, copy it from there "
                        "verbatim; if it does not, this label must not be changed.",
                        label=lab.get("id"), component=ci, yours=ctext)
            rec["components"].append(crec)
        if material and not any(c["provenance"] is None for c in rec["components"]):
            rep.set("text_provenance", "pass")

        # --- assembly ------------------------------------------------------
        jkey = lab.get("join", "none")
        joiner = joiners.get(jkey, "")
        assembled = T.nfc(joiner.join(str(c.get("text") or "") for c in comps))
        if assembled != final:
            assembly_bad += 1
            diff = T.first_difference(final, assembled) or {}
            rep.fix(
                "text_assembly",
                f"Label {lab.get('id')}: final_text is {final!r} but its components joined with "
                f"join={jkey!r} ({joiner!r}) give {assembled!r}. They differ at index "
                f"{diff.get('index')}: final_text has {diff.get('actual_char')}, the components "
                f"give {diff.get('expected_char')}. The components are the sourced text, so "
                "final_text is what is wrong -- rebuild it from the components rather than "
                "retyping it.",
                label=lab.get("id"), final_text=final, from_components=assembled,
                difference=diff)
            rec["findings"].append("final_text does not equal its components joined")
        else:
            rep.set("text_assembly", "pass")

        # --- symbol hygiene (disclosure, with codepoints) ------------------
        hits = T.watchlist_hits(final)
        rec["symbols"] = hits
        if hits:
            rep.set("symbol_hygiene", "pass")
            names = "; ".join(h["why"] for h in hits)
            rep.disclose(
                "symbol_hygiene",
                f"Label {lab.get('id')} ({final!r}) contains scientific symbols that are easy to "
                f"get wrong: {names}. Its codepoints are {T.codepoint_dump(final)}. These were "
                "traced to the case material, not chosen by this run.")
        records.append(rec)

    if not plan.get("labels"):
        rep.skip("text_provenance", "The plan declares no labels, so no text was checked.")
    rep.metrics.update(labels_declared=len(plan.get("labels", [])),
                       unsourced_components=unsourced,
                       confusable_divergences=confusable_divergences,
                       assembly_mismatches=assembly_bad)
    if "symbol_hygiene" not in rep.checks:
        rep.set("symbol_hygiene", "pass")

    check_term_table(plan, pairs, rep)
    return records


def check_term_table(plan: Dict[str, Any], pairs: List[Dict[str, Any]], rep: Report) -> None:
    """Every bilingual pairing must agree with the supplied 中英对照表 exactly."""
    if not pairs:
        rep.skip("term_table_conformance",
                 "No 中英对照表 was supplied with this case, so pairings could not be checked "
                 "against one. Each Chinese and English fragment was instead traced to the "
                 "case instructions individually.")
        return
    by_en = {T.nfc(p["en"]).strip().casefold(): p for p in pairs}
    by_zh = {T.nfc(p["zh"]).strip(): p for p in pairs}
    bad = 0
    used = 0
    for lab in active(plan):
        comps = lab.get("components") or []
        en = next((T.nfc(str(c.get("text"))) for c in comps
                   if str(c.get("lang", "")).lower().startswith("en")), None)
        zh = next((T.nfc(str(c.get("text"))) for c in comps
                   if str(c.get("lang", "")).lower().startswith("zh")
                   or str(c.get("lang", "")).lower() in ("cn", "chinese")), None)
        entry = by_en.get(en.strip().casefold()) if en else None
        if entry is None and zh:
            entry = by_zh.get(zh.strip())
        if entry is None:
            continue
        used += 1
        if zh is None:
            bad += 1
            rep.fix("term_table_conformance",
                    f"Label {lab.get('id')}: the 对照表 pairs {entry['en']!r} with "
                    f"{entry['zh']!r}, but this label carries no Chinese component. Add the "
                    "table's Chinese form, copied verbatim, under the same label id.",
                    label=lab.get("id"))
        elif T.nfc(entry["zh"]).strip() != zh.strip():
            bad += 1
            diff = T.first_difference(zh, T.nfc(entry["zh"]).strip()) or {}
            rep.fix("term_table_conformance",
                    f"Label {lab.get('id')}: the 对照表 pairs {entry['en']!r} with "
                    f"{entry['zh']!r}, but this label uses {zh!r}. They differ at index "
                    f"{diff.get('index')} ({diff.get('actual_char')} vs "
                    f"{diff.get('expected_char')}). Use the table's wording exactly; the "
                    "task forbids choosing your own translation.",
                    label=lab.get("id"), table=entry["zh"], yours=zh, difference=diff)
        if en and T.nfc(entry["en"]).strip().casefold() != en.strip().casefold():
            rep.disclose("term_table_conformance",
                         f"Label {lab.get('id')}: English component {en!r} differs in case or "
                         f"spacing from the 对照表 entry {entry['en']!r}. Confirm which form "
                         "the figure should carry.")
    rep.metrics.update(term_pairs_available=len(pairs), term_pairs_matched=used,
                       term_pairs_violated=bad)
    if bad == 0:
        rep.set("term_table_conformance", "pass")
    if used == 0:
        rep.disclose("term_table_conformance",
                     f"A 中英对照表 with {len(pairs)} entries was supplied but no label matched "
                     "any entry. Check that the labels you changed are the ones the table "
                     "covers, and that you copied the table's wording.")


# --------------------------------------------------------------------------- #
# 2. language version
# --------------------------------------------------------------------------- #


def check_language(plan: Dict[str, Any], rep: Report) -> None:
    want = str(plan.get("required_language") or "unresolved")
    rep.metrics["required_language"] = want
    if want not in ("zh", "en", "bilingual"):
        rep.fix("language_conformance",
                "required_language in the plan is not one of \"zh\", \"en\", \"bilingual\". "
                "Read the case instructions, set it, and quote the sentence in "
                "language_evidence. Never infer the output language from the language the "
                "prompt happens to be written in.")
        return
    if not plan.get("language_evidence"):
        rep.disclose("language_conformance",
                     f"required_language is \"{want}\" but language_evidence is empty, so the "
                     "quote justifying that choice is not on record.")
    han_labels: List[str] = []
    en_only_labels: List[str] = []
    unpaired: List[str] = []
    for lab in active(plan):
        final = T.nfc(str(lab.get("final_text") or ""))
        if T.has_han(final):
            han_labels.append(str(lab.get("id")))
        elif T.has_latin_word(final):
            en_only_labels.append(str(lab.get("id")))
        for c in lab.get("components") or []:
            lang = str(c.get("lang") or "").lower()
            text = T.nfc(str(c.get("text") or ""))
            if lang.startswith("zh") or lang in ("cn", "chinese"):
                if not T.has_han(text):
                    rep.fix("language_conformance",
                            f"Label {lab.get('id')}: a component is declared lang=\"{lang}\" but "
                            f"{text!r} contains no Chinese character. Either supply the Chinese "
                            "form from the case material or correct the declared language.",
                            label=lab.get("id"))
            elif lang.startswith("en") and T.has_han(text):
                rep.fix("language_conformance",
                        f"Label {lab.get('id')}: a component is declared lang=\"en\" but "
                        f"{text!r} contains Chinese characters "
                        f"({''.join(T.han_chars(text))}). Keep the English form in the English "
                        "component.",
                        label=lab.get("id"))
        if want == "bilingual":
            comps = lab.get("components") or []
            has_zh = any(T.has_han(T.nfc(str(c.get("text") or ""))) for c in comps) or T.has_han(final)
            has_en = any(T.has_latin_word(T.nfc(str(c.get("text") or ""))) for c in comps) \
                or T.has_latin_word(final)
            if not (has_zh and has_en):
                unpaired.append(str(lab.get("id")))

    if want == "en" and han_labels:
        rep.fix("language_conformance",
                f"The case asks for an ENGLISH figure, but labels {', '.join(han_labels)} contain "
                "Chinese characters. Remove every Chinese character from the figure and keep the "
                "English wording. task.md names this exact mistake: a Chinese prompt is not a "
                "reason to turn an English figure Chinese.",
                labels=han_labels)
    if want == "zh" and en_only_labels:
        rep.disclose("language_conformance",
                     f"The case asks for a Chinese figure and labels {', '.join(en_only_labels)} "
                     "are still entirely Latin script. That is correct for units, variable names, "
                     "chemical formulae and instrument names, and wrong for ordinary terms -- "
                     "confirm which each of these is.")
    if want == "bilingual":
        if unpaired:
            rep.fix("bilingual_pairing",
                    f"A bilingual figure is required, but labels {', '.join(unpaired)} carry only "
                    "one language. Every label must show both its Chinese and its English form, "
                    "tied to the same position, arranged as "
                    f"\"{plan.get('bilingual_arrangement')}\". Neither form may be dropped to "
                    "save space.",
                    labels=unpaired)
        else:
            rep.set("bilingual_pairing", "pass")
        rep.metrics["unpaired_bilingual_labels"] = len(unpaired)
    else:
        rep.skip("bilingual_pairing",
                 f"The requested version is \"{want}\", not bilingual, so pairing of the two "
                 "language forms does not apply.")
    rep.metrics["han_labels"] = len(han_labels)
    if "language_conformance" not in rep.checks:
        rep.set("language_conformance", "pass")


# --------------------------------------------------------------------------- #
# 3. geometry and legibility
# --------------------------------------------------------------------------- #


def check_geometry(plan: Dict[str, Any], rules: Dict[str, Any], fonts: Dict[str, Any],
                   rep: Report) -> None:
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    boxes: List[Tuple[str, Tuple[float, float, float, float], float, str, str]] = []
    for lab in active(plan):
        bb = T.norm_bbox(lab.get("bbox") or [], cv)
        try:
            fp = float(lab.get("font_px"))
        except (TypeError, ValueError):
            fp = 0.0
        if bb is None or fp <= 0:
            rep.fix("plan_integrity",
                    f"Label {lab.get('id')}: bbox or font_px is unusable "
                    f"(bbox={lab.get('bbox')!r}, font_px={lab.get('font_px')!r}). Give the final "
                    f"rectangle as four pixel numbers on the {cv[0]}x{cv[1]} canvas and the "
                    "rendered glyph height in pixels.",
                    label=lab.get("id"))
            continue
        boxes.append((str(lab.get("id")), bb, fp, str(lab.get("role") or "ungrouped"),
                      T.nfc(str(lab.get("final_text") or ""))))
    if not boxes:
        rep.skip("label_geometry", "No usable label rectangle was declared, so layout could not "
                                   "be measured.")
        return
    rep.set("plan_integrity", "pass")

    # --- pairwise overlap ---------------------------------------------------
    worst = 0.0
    pairs_bad = 0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            f = T.overlap_frac(boxes[i][1], boxes[j][1])
            worst = max(worst, f)
            if f > rules["max_label_overlap_frac"]:
                pairs_bad += 1
                a, b = boxes[i], boxes[j]
                dx = min(a[1][2], b[1][2]) - max(a[1][0], b[1][0])
                dy = min(a[1][3], b[1][3]) - max(a[1][1], b[1][1])
                move = (f"move them {dy:.0f} px apart vertically" if dy < dx
                        else f"move them {dx:.0f} px apart horizontally")
                rep.fix("label_geometry",
                        f"Labels {a[0]} and {b[0]} overlap: {f * 100:.1f}% of the smaller "
                        f"rectangle is covered (limit {rules['max_label_overlap_frac'] * 100:.0f}%). "
                        f"Separate them -- {move}, into empty background, keeping both fully "
                        "visible and the same size. Do not shrink either one below the size "
                        "floor and do not shorten the text.",
                        labels=[a[0], b[0]], overlap_frac=round(f, 4))
    rep.metrics["max_label_overlap_frac"] = round(worst, 4)
    rep.metrics["overlapping_label_pairs"] = pairs_bad

    # --- occlusion of declared graphics ------------------------------------
    keep: List[Tuple[str, Tuple[float, float, float, float]]] = []
    for k in plan.get("graphic_keepout") or []:
        bb = T.norm_bbox(k.get("bbox") or [], cv)
        if bb and T.bbox_area(bb) > 1:
            keep.append((str(k.get("name") or "graphic element"), bb))
    hits = 0
    for lid, bb, _fp, _role, _txt in boxes:
        for name, kb in keep:
            f = T.overlap_frac(bb, kb)
            if f > rules["max_keepout_overlap_frac"]:
                hits += 1
                rep.fix("label_geometry",
                        f"Label {lid} covers {f * 100:.1f}% of the graphic element \"{name}\" "
                        f"(limit {rules['max_keepout_overlap_frac'] * 100:.0f}%). Move the label "
                        "to clear background near the same object. Do not move, shrink or "
                        "redraw the graphic element itself.",
                        label=lid, element=name, overlap_frac=round(f, 4))
    rep.metrics["keepout_collisions"] = hits
    if not keep:
        rep.disclose("label_geometry",
                     "No graphic keepout rectangles were declared, so occlusion of arrows, "
                     "markers and node edges by the new labels was checked only against the "
                     "other labels, not against the graphics.")

    # --- margins and minimum size ------------------------------------------
    m = float(rules["margin_px"])
    floor = max(float(rules["min_font_px"]),
                float(rules["min_font_frac_of_canvas_h"]) * cv[1])
    rep.metrics["font_floor_px"] = round(floor, 2)
    small = 0
    outside = 0
    for lid, bb, fp, _role, txt in boxes:
        if bb[0] < m or bb[1] < m or bb[2] > cv[0] - m or bb[3] > cv[1] - m:
            outside += 1
            rep.fix("label_geometry",
                    f"Label {lid}'s rectangle ({bb[0]:.0f},{bb[1]:.0f})-({bb[2]:.0f},{bb[3]:.0f}) "
                    f"comes within {m:.0f} px of the {cv[0]}x{cv[1]} canvas edge, or runs off it. "
                    "Pull it inside the margin; if there is no room, use an adjacent empty area "
                    "of the figure rather than cropping the text.",
                    label=lid, bbox=[round(x, 1) for x in bb])
        if fp < floor:
            small += 1
            rep.fix("label_geometry",
                    f"Label {lid} is set at {fp:.1f} px glyph height, below the readable floor of "
                    f"{floor:.1f} px for a {cv[1]} px tall canvas. Enlarge it. If it then does "
                    "not fit, wrap it onto more lines or move it to roomier background -- never "
                    "solve a fit problem by shrinking text below the floor or by deleting words.",
                    label=lid, font_px=fp, floor_px=round(floor, 1))
        # declared box must physically hold the declared text
        lines = max(1, len(txt.split("\n")))
        need = fp * lines * 0.8
        if (bb[3] - bb[1]) < need:
            rep.fix("label_geometry",
                    f"Label {lid}: the rectangle is {bb[3] - bb[1]:.0f} px tall but {lines} "
                    f"line(s) at {fp:.0f} px need at least {need:.0f} px. The text cannot fit in "
                    "the box you declared. Either enlarge the rectangle into empty background or "
                    "reduce the number of lines -- do not reduce the font below the floor.",
                    label=lid)
    rep.metrics["undersized_labels"] = small
    rep.metrics["margin_violations"] = outside

    # --- font-size balance (task.md names 字号失衡) -------------------------
    by_role: Dict[str, List[Tuple[str, float]]] = {}
    for lid, _bb, fp, role, _txt in boxes:
        by_role.setdefault(role, []).append((lid, fp))
    worst_ratio = 1.0
    for role, items in by_role.items():
        if len(items) < 2:
            continue
        lo = min(items, key=lambda t: t[1])
        hi = max(items, key=lambda t: t[1])
        ratio = hi[1] / lo[1] if lo[1] > 0 else 999.0
        worst_ratio = max(worst_ratio, ratio)
        if ratio > float(rules["max_font_ratio_within_role"]):
            rep.fix("label_geometry",
                    f"Font sizes are unbalanced inside group \"{role}\": label {hi[0]} is "
                    f"{hi[1]:.0f} px while label {lo[0]} is {lo[1]:.0f} px, a ratio of "
                    f"{ratio:.2f} (limit {float(rules['max_font_ratio_within_role']):.2f}). "
                    "Labels of the same kind must read as one size. Set every label in this "
                    "group to the same glyph height, choosing the largest value that still "
                    "fits every one of them.",
                    role=role, ratio=round(ratio, 3))
    allfp = [fp for _l, _b, fp, _r, _t in boxes]
    overall = (max(allfp) / min(allfp)) if allfp and min(allfp) > 0 else 1.0
    rep.metrics["max_font_ratio_within_role"] = round(worst_ratio, 3)
    rep.metrics["font_ratio_overall"] = round(overall, 3)
    if overall > float(rules["max_font_ratio_overall"]):
        rep.disclose("label_geometry",
                     f"The largest label is {overall:.1f}x the smallest across the whole figure. "
                     "That can be correct when a title sits beside a caption; confirm it is "
                     "deliberate rather than an accident of fitting long text into small boxes.")

    # --- line length and our own width estimate ----------------------------
    for lid, bb, fp, _role, txt in boxes:
        for line in txt.split("\n"):
            budget = (rules["max_chars_per_line_han"] if T.has_han(line)
                      else rules["max_chars_per_line_latin"])
            if len(line) > float(budget):
                rep.disclose("label_geometry",
                             f"Label {lid} has a {len(line)}-character line (soft budget "
                             f"{budget:.0f} for this script): {line[:40]!r}... Long single-line "
                             "labels are the usual cause of crowding. Consider a line break at a "
                             "word or clause boundary -- without changing a single character.")
        est = T.estimate_text_px(txt, fp, fonts)
        if est is None:
            continue
        tol = float(rules["bbox_estimate_tolerance"])
        if est[0] > (bb[2] - bb[0]) * (1 + tol):
            rep.disclose("bbox_plausibility",
                         f"Label {lid}: measured with a local font, {txt.splitlines()[0][:30]!r}"
                         f" at {fp:.0f} px is about {est[0]:.0f} px wide but the declared "
                         f"rectangle is {bb[2] - bb[0]:.0f} px. The figure's own typeface is not "
                         "this one, so this is an estimate, not a failure -- but check the label "
                         "is not running out of its box in the delivered image.")
    if "bbox_plausibility" not in rep.checks:
        rep.set("bbox_plausibility",
                "pass" if fonts.get("any_font") else "skipped")
    if not fonts.get("any_font"):
        rep.skip("bbox_plausibility",
                 "No usable font was found on this machine, so the declared rectangles could not "
                 "be cross-checked against measured text width. Overlap, margin and size-balance "
                 "checks, which decide the layout score, are unaffected.")
    if "label_geometry" not in rep.checks:
        rep.set("label_geometry", "pass")


# --------------------------------------------------------------------------- #
# 4. pixels: non-target invariance, no-op, output validity
# --------------------------------------------------------------------------- #


def check_pixels(plan: Dict[str, Any], figure: Optional[Path], rules: Dict[str, Any],
                 expect_format: Optional[str], rep: Report) -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    base = plan.get("base_image")
    if figure is None or not Path(figure).is_file():
        rep.skip("output_validity",
                 "No generated figure was supplied, so the delivered file is the unmodified "
                 "input. Nothing about the output image was verified.")
        rep.skip("nontarget_invariance",
                 "No generated figure was supplied, so non-target invariance was not measured.")
        return info
    fi = T.image_info(figure)
    info["figure"] = fi
    bi = T.image_info(base) if base else {}
    info["base"] = bi

    # --- format and canvas -------------------------------------------------
    if not T.DEPS["PIL"]:
        rep.skip("output_validity", "Pillow is absent: the output file's format and canvas size "
                                    "could not be verified.")
    elif not fi.get("opens"):
        if expect_format in ("svg",):
            txt = T.is_probably_text(figure)
            raw = Path(figure).read_text(encoding="utf-8", errors="replace")[:400000] if txt else ""
            if txt and "<svg" in raw:
                rep.set("output_validity", "pass")
                if "base64" in raw and "image/" in raw:
                    rep.fix("output_validity",
                            "The deliverable is an SVG but carries an embedded base64 raster "
                            "image. Deliver real vector text and shapes; a bitmap hidden inside "
                            "an SVG is not a vector figure and its text is not selectable.")
            else:
                rep.fix("output_validity",
                        f"The contract asks for .{expect_format} but {Path(figure).name} is "
                        "neither a readable image nor an SVG document.")
        else:
            rep.fix("output_validity",
                    f"{Path(figure).name} could not be opened as an image "
                    f"({fi.get('error', 'unknown reason')}). Regenerate it and save a valid "
                    f"{expect_format or 'image'} file.")
    else:
        aliases = {"jpg": {"JPEG"}, "jpeg": {"JPEG"}, "tif": {"TIFF"}, "tiff": {"TIFF"}}
        want = aliases.get(expect_format or "", {(expect_format or "").upper()})
        if expect_format and fi["format"] not in want:
            rep.fix("output_validity",
                    f"The contract names {Path(figure).name}, so the file must be "
                    f"{expect_format.upper()}, but it is {fi['format']}. Re-save it in the "
                    "contracted format without resampling.",
                    expected=expect_format.upper(), actual=fi["format"])
        if bi.get("size") and fi.get("size") and bi["size"] != fi["size"]:
            rep.fix("output_validity",
                    f"The canvas changed from {bi['size'][0]}x{bi['size'][1]} to "
                    f"{fi['size'][0]}x{fi['size'][1]}. Ask the model again for exactly "
                    f"{bi['size'][0]}x{bi['size'][1]} pixels; rescaling the figure blurs every "
                    "line and every label in it.",
                    expected=bi["size"], actual=fi["size"])
        if "output_validity" not in rep.checks:
            rep.set("output_validity", "pass")

    # --- non-target pixel guard -------------------------------------------
    if not (T.DEPS["PIL"] and bi.get("opens") and fi.get("opens")
            and bi.get("size") == fi.get("size")):
        rep.skip("nontarget_invariance",
                 "The base and the delivered figure could not be compared pixel for pixel "
                 "(missing Pillow, unreadable file, or a changed canvas), so it is NOT known "
                 "whether anything outside the labels moved.")
        return info
    guard = pixel_guard(plan, Path(base), Path(figure), rules)
    info["pixel_guard"] = guard
    rep.metrics.update(outside_changed_frac=guard["outside_changed_frac"],
                       outside_mean_abs=guard["outside_mean_abs"],
                       outside_max_abs=guard["outside_max_abs"],
                       inside_changed_frac=guard["inside_changed_frac"])
    if guard.get("degraded"):
        rep.disclose("nontarget_invariance",
                     "numpy was absent, so the non-target comparison ran on a subsampled grid. "
                     "Its numbers are indicative, not exhaustive.")
    if guard["outside_changed_frac"] <= 0.0:
        rep.set("nontarget_invariance", "pass")
    elif (guard["outside_changed_frac"] <= float(rules["outside_advisory_frac"])
          and guard["outside_mean_abs"] <= float(rules["outside_mean_abs_advisory"])
          and guard["outside_max_abs"] <= float(rules["outside_structural_delta_level"])):
        rep.disclose("nontarget_invariance",
                     f"{guard['outside_changed_frac'] * 100:.3f}% of the pixels outside the label "
                     f"rectangles differ from the original (mean absolute difference "
                     f"{guard['outside_mean_abs']:.2f} levels, peak "
                     f"{guard['outside_max_abs']:.0f}). That is re-render drift from "
                     "regenerating the image, below the threshold of visibility, and no graphic "
                     "element was displaced. It is disclosed rather than hidden. To remove it "
                     "entirely, run genfigure.py confine.")
    else:
        rep.fix("nontarget_invariance",
                f"{guard['outside_changed_frac'] * 100:.3f}% of the pixels outside the label "
                f"rectangles changed, with a peak difference of "
                f"{guard['outside_max_abs']:.0f} levels (mean "
                f"{guard['outside_mean_abs']:.2f}), inside the region {guard['changed_bbox']}. "
                "A peak that large is a redrawn or displaced graphic element, not re-render "
                "noise: something that was not supposed to change has changed, most likely an "
                "arrow, a connector, a node edge or an axis. Look at that region in the "
                "original, restore it exactly, and regenerate. Then run `genfigure.py confine "
                "--plan <plan> --generated <answer> --out <figure>`, which keeps the model's "
                "pixels inside the label rectangles and the original's everywhere else.",
                outside_max_abs=guard["outside_max_abs"],
                outside_changed_frac=guard["outside_changed_frac"],
                changed_bbox=guard["changed_bbox"])
    if guard["inside_changed_frac"] <= 0.0 and active(plan):
        rep.fix("nontarget_invariance",
                "Not one pixel inside any label rectangle changed: the delivered figure is "
                "identical to the input inside the areas you said you were correcting. An "
                "unchanged figure reported as a correction is the worst outcome available here. "
                "Either the model returned its input, or the rectangles are in the wrong place. "
                "Check the rectangles against gen_request/regions_preview.png and regenerate.",
                inside_changed_frac=0.0)
    return info


def pixel_guard(plan: Dict[str, Any], base: Path, figure: Path,
                rules: Dict[str, Any]) -> Dict[str, Any]:
    from PIL import Image, ImageDraw
    cv = (int(plan["canvas"][0]), int(plan["canvas"][1]))
    halo = float(rules["edit_halo_px"])
    level = float(rules["outside_pixel_delta_level"])
    with Image.open(base) as b:
        bimg = b.convert("RGB")
    with Image.open(figure) as g:
        gimg = g.convert("RGB")
    mask = Image.new("L", bimg.size, 0)
    d = ImageDraw.Draw(mask)
    regions: List[List[float]] = []
    for lab in plan.get("labels", []):
        for key in ("bbox", "old_bbox"):
            bb = T.norm_bbox(lab.get(key) or [], cv)
            if bb and T.bbox_area(bb) > 1:
                bb = T.dilate(bb, halo, cv)
                d.rectangle(bb, fill=255)
                regions.append([round(x, 1) for x in bb])
    rec: Dict[str, Any] = {"label_regions": regions, "halo_px": halo,
                           "delta_level": level, "degraded": False}
    if T.DEPS["numpy"]:
        import numpy as np
        a = np.asarray(bimg, dtype=np.int16)
        c = np.asarray(gimg, dtype=np.int16)
        diff = np.abs(a - c).max(axis=2)
        m = np.asarray(mask, dtype=np.uint8) > 0
        out = ~m
        n_out = int(out.sum())
        n_in = int(m.sum())
        changed = diff > level
        co = changed & out
        rec["outside_changed_px"] = int(co.sum())
        rec["outside_total_px"] = n_out
        rec["outside_changed_frac"] = (float(co.sum()) / n_out) if n_out else 0.0
        rec["outside_mean_abs"] = float(diff[out].mean()) if n_out else 0.0
        rec["outside_max_abs"] = float(diff[out].max()) if n_out else 0.0
        rec["inside_changed_frac"] = (float((changed & m).sum()) / n_in) if n_in else 0.0
        ys, xs = np.nonzero(co)
        rec["changed_bbox"] = ([int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
                               if xs.size else None)
    else:
        rec["degraded"] = True
        step = max(1, min(bimg.size) // 400)
        bp = bimg.resize((bimg.width // step, bimg.height // step), Image.NEAREST)
        gp = gimg.resize((gimg.width // step, gimg.height // step), Image.NEAREST)
        mp = mask.resize(bp.size, Image.NEAREST)
        bd, gd, md = bp.getdata(), gp.getdata(), mp.getdata()
        n_out = n_in = c_out = c_in = 0
        tot = 0
        mx = 0
        xs: List[int] = []
        ys: List[int] = []
        for i, (pb, pg, pm) in enumerate(zip(bd, gd, md)):
            dv = max(abs(pb[0] - pg[0]), abs(pb[1] - pg[1]), abs(pb[2] - pg[2]))
            if pm == 0:
                mx = max(mx, dv)
            if pm > 0:
                n_in += 1
                c_in += 1 if dv > level else 0
            else:
                n_out += 1
                tot += dv
                if dv > level:
                    c_out += 1
                    xs.append((i % bp.width) * step)
                    ys.append((i // bp.width) * step)
        rec.update(outside_changed_px=c_out, outside_total_px=n_out,
                   outside_changed_frac=(c_out / n_out) if n_out else 0.0,
                   outside_mean_abs=(tot / n_out) if n_out else 0.0,
                   outside_max_abs=float(mx),
                   inside_changed_frac=(c_in / n_in) if n_in else 0.0,
                   changed_bbox=([min(xs), min(ys), max(xs), max(ys)] if xs else None))
    return rec


# --------------------------------------------------------------------------- #
# deliverables
# --------------------------------------------------------------------------- #


def write_deliverables(targets: Dict[str, Dict[str, Any]], plan: Dict[str, Any],
                       records: List[Dict[str, Any]], rep: Report, figure: Optional[Path],
                       context: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    written: Dict[str, Any] = {}
    fig_t = targets.get("figure") or next(
        (v for v in targets.values()
         if v.get("format") in ("png", "jpg", "jpeg", "svg", "pdf", "tif", "tiff")), None)
    if fig_t and fig_t.get("path"):
        dest = Path(fig_t["path"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = figure or (Path(plan["base_image"]) if plan.get("base_image") else None)
        if src and Path(src).is_file() and Path(src).resolve() != dest.resolve():
            try:
                shutil.copy2(src, dest)
            except Exception as exc:
                rep.disclose("output_validity", f"could not place the figure at {dest}: {exc}")
        written["figure"] = str(dest.resolve())

    status = ("must_fix" if rep.must_fix else "ok")
    lc_t = targets.get("labels_check") or next(
        (v for k, v in targets.items() if "label" in k.lower() or "check" in k.lower()), None)
    lc_body = {
        "case_id": context["case_id"],
        "status": "blocked" if figure is None else status,
        "required_language": plan.get("required_language"),
        "language_evidence": plan.get("language_evidence"),
        "bilingual_arrangement": plan.get("bilingual_arrangement"),
        "canvas": plan.get("canvas"),
        "comparison_method": (
            "Every label's text is compared to the case material character by character after "
            "Unicode NFC normalisation and nothing else. NFKC is never used, because it would "
            "fold away the distinctions this task is graded on (U+00B5 vs U+03BC, U+00BA vs "
            "U+00B0, U+2103 vs U+00B0 + C, full-width vs half-width punctuation, NBSP vs space)."),
        "normalisation_applied": T.NFC_FOLDS_AWAY,
        "source_material": sorted(context.get("material", {}).keys()),
        "labels": records,
        "checks": rep.checks,
        "metrics": rep.metrics,
        "must_fix": rep.must_fix,
        "must_disclose": rep.must_disclose,
    }
    if lc_t and lc_t.get("path"):
        written["labels_check"] = T.write_json(lc_t["path"], lc_body)

    for field, spec in targets.items():
        if spec.get("type") != "path":
            if spec.get("required"):
                rep.disclose("output_validity",
                             f"The contract field \"{field}\" is required and is not a file "
                             f"(type \"{spec.get('type')}\"). This skill cannot fill it in "
                             "without inventing content: supply its value in result.json "
                             "yourself, from the case material.")
            continue
        if field in written or not spec.get("path") or Path(spec["path"]).exists():
            continue
        if spec.get("format") in ("json",):
            written[field] = T.write_json(spec["path"], lc_body)
        elif spec.get("format") in ("md", "txt"):
            Path(spec["path"]).parent.mkdir(parents=True, exist_ok=True)
            Path(spec["path"]).write_text(render_changes_md(plan, rep, context),
                                          encoding="utf-8")
            written[field] = str(Path(spec["path"]).resolve())
        else:
            rep.disclose("output_validity",
                         f"The contract field \"{field}\" asks for {spec.get('filename')}, a "
                         "format this skill does not produce. It was left unwritten; produce it "
                         "by hand before finishing.")

    overall = ("blocked" if figure is None else
               ("partial" if rep.must_fix else "completed"))
    result = {
        "case_id": context["case_id"],
        "status": overall,
        "summary": summarise(overall, rep, plan),
        **{k: v["path"] for k, v in targets.items() if v.get("path")},
        "labels_changed": [
            {"id": r["id"], "action": r["action"], "old_text": r["old_text"],
             "final_text": r["final_text"], "bbox": r["bbox"], "font_px": r["font_px"],
             "language": r["language"]}
            for r in records],
        "checks": rep.checks,
        "metrics": rep.metrics,
        "sources": sorted(set(list(context.get("material", {}).keys())
                              + ([plan["base_image"]] if plan.get("base_image") else []))),
        "generative_route": context.get("generative_route"),
        "uncertainty": rep.must_disclose + context.get("env_notes", []),
        "change_record": change_record(plan, records, context),
        "unresolved_must_fix": rep.must_fix,
    }
    written["result"] = T.write_json(out_dir / "result.json", result)
    return written


def summarise(status: str, rep: Report, plan: Dict[str, Any]) -> str:
    n = len(active(plan))
    if status == "blocked":
        return (f"{n} label correction(s) were planned and checked, but no image model was "
                "reachable, so no corrected figure was produced. The delivered figure is the "
                "unmodified input; it is not presented as an edit.")
    if status == "partial":
        return (f"A corrected figure was generated for {n} label(s), but "
                f"{len(rep.must_fix)} invariant check(s) still fail. Each failure, and the "
                "instruction needed to fix it, is listed in unresolved_must_fix and in "
                "labels_check.json.")
    return (f"{n} label(s) were corrected by the image model and every invariant check passed: "
            "text traced character by character to the supplied material, the requested "
            "language version delivered, layout within the legibility thresholds, and nothing "
            "outside the label rectangles changed.")


def change_record(plan: Dict[str, Any], records: List[Dict[str, Any]],
                  context: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in records:
        prov = [c.get("provenance") for c in r.get("components", [])]
        out.append({
            "label_id": r["id"], "action": r["action"], "locator": r["locator"],
            "from": r["old_text"], "to": r["final_text"],
            "to_codepoints": r["final_text_codepoints"],
            "text_traced_to": [p for p in prov if p],
            "bbox": r["bbox"], "font_px": r["font_px"], "language": r["language"],
        })
    return out


def render_changes_md(plan: Dict[str, Any], rep: Report, context: Dict[str, Any]) -> str:
    lines = [f"# Label changes for {context['case_id']}", "",
             f"Requested language version: **{plan.get('required_language')}**", ""]
    for lab in plan.get("labels", []):
        lines.append(f"- `{lab.get('id')}` ({lab.get('action', 'replace')}) at "
                     f"{lab.get('locator')}: {lab.get('old_text')!r} -> "
                     f"{lab.get('final_text')!r}")
    lines += ["", "## Checks", ""]
    for k, v in rep.checks.items():
        lines.append(f"- {k}: {v}")
    if rep.must_disclose:
        lines += ["", "## Disclosed", ""] + [f"- {m}" for m in rep.must_disclose]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--generated", default=None, help="the image model's answer")
    ap.add_argument("--no-generation", action="store_true",
                    help="no image model was reachable; write honest blocked deliverables")
    ap.add_argument("--base", default=None, help="override the base image")
    ap.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--case", default=None)
    ap.add_argument("--material", nargs="*", default=None,
                    help="case text files the label text must be traceable to")
    ap.add_argument("--rules", default=None)
    ap.add_argument("--verdict", default=None)
    args = ap.parse_args(argv)

    rules = T.load_rules(SKILL_DIR, args.rules)
    rep = Report()
    work = Path(args.work)
    brief = T.try_read_json(work / "brief.json") or {}
    env_notes: List[str] = []

    plan = T.try_read_json(args.plan)
    if plan is None:
        T.emit({"stage": "verify", "ok": False,
                "error": f"{args.plan} could not be read as JSON.",
                "advice": "Run prepare.py to create the plan skeleton, fill it in, retry."})
        return 0
    if "_how_to_fill" in plan:
        T.emit({"stage": "verify", "ok": False,
                "plan_error": "The plan is still the skeleton (_how_to_fill is present).",
                "advice": "Fill in every label, delete that key, and run this again."})
        return 0
    if args.base:
        plan["base_image"] = args.base
    if not plan.get("base_image") and brief.get("base_image"):
        plan["base_image"] = brief["base_image"]
    if not plan.get("canvas") or not all(isinstance(x, (int, float)) for x in plan["canvas"]):
        size = T.image_size(plan["base_image"]) if plan.get("base_image") else None
        if not size:
            T.emit({"stage": "verify", "ok": False,
                    "plan_error": "canvas is not numeric and base_image is unreadable.",
                    "advice": "Set canvas to [width, height] and base_image to the original."})
            return 0
        plan["canvas"] = [size[0], size[1]]
        env_notes.append(f"canvas was taken from {plan['base_image']} as {size[0]}x{size[1]}.")

    case_path = args.case or brief.get("case_json")
    case = T.try_read_json(case_path) if case_path else None
    contract, contract_why = T.resolve_contract(case)
    if not (case and case.get("output_contract")):
        env_notes.append(contract_why)
    out_dir = Path(args.out).resolve() if args.out else T.resolve_output_dir(case)[0]
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = T.contract_targets(contract, out_dir)
    case_id = str((case or {}).get("case_id") or plan.get("case_id")
                  or brief.get("case_id") or "unknown-case")

    mat_paths = args.material if args.material is not None else \
        (brief.get("corpus_files") or [])
    material = T.load_material(mat_paths)
    pairs: List[Dict[str, Any]] = []
    for tp in brief.get("term_table_files") or []:
        data = T.try_read_json(tp)
        if data is not None:
            pairs += T.extract_term_pairs(data)

    if T.FOLD_NON_CANONICAL:
        env_notes.append(
            "The confusable-classification table is not a clean canonicalisation "
            f"({T.FOLD_NON_CANONICAL}); mismatch messages may name the wrong partner "
            "character. The graded comparison is unaffected: it is NFC equality only.")
    fonts = brief.get("fonts") or T.probe_fonts()
    if not T.DEPS["PIL"]:
        env_notes.append("Pillow was absent: output format, canvas and the non-target pixel "
                         "guard could not be measured and are reported as skipped.")
    if fonts.get("note"):
        env_notes.append("Font probe: " + fonts["note"])

    figure: Optional[Path] = None
    if args.generated and not args.no_generation:
        figure = Path(args.generated)
        if not figure.is_file():
            env_notes.append(f"--generated {args.generated} does not exist; treated as if no "
                             "image model had been reachable.")
            figure = None
    if args.no_generation:
        env_notes.append("Run with --no-generation: no image model was reachable, so no "
                         "corrected figure exists. The figure deliverable is the unmodified "
                         "input and is labelled as such.")

    records = check_text(plan, material, rules, pairs, rep)
    check_language(plan, rep)
    check_geometry(plan, rules, fonts, rep)
    fig_t = targets.get("figure") or {}
    pix = check_pixels(plan, figure, rules, fig_t.get("format"), rep)

    context = {"case_id": case_id, "material": material, "env_notes": env_notes,
               "generative_route": brief.get("generative_route")
               or (None if figure is None else "image model answer supplied to verify.py")}
    written = write_deliverables(targets, plan, records, rep, figure, context, out_dir)

    verdict = {
        "stage": "verify", "case_id": case_id,
        "status": ("blocked" if figure is None else
                   ("must_fix" if rep.must_fix else "ready")),
        "checks": rep.checks, "metrics": rep.metrics,
        "must_fix": rep.must_fix, "must_disclose": rep.must_disclose,
        "images": pix, "written": written, "output_dir": str(out_dir),
        "rules_source": rules["_source"],
        "normalisation": "Unicode NFC only; NFKC never applied.",
        "normalisation_applied": T.NFC_FOLDS_AWAY,
        "next": ("Fix every must_fix item by regenerating the figure, then run this again."
                 if rep.must_fix else
                 "Nothing left to fix. Every must_disclose line is already in result.json "
                 "uncertainty."),
    }
    T.write_json(Path(args.verdict) if args.verdict else work / "verdict.json", verdict)
    T.emit(verdict)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        T.emit({"stage": "verify", "ok": False, "error": f"{type(exc).__name__}: {exc}",
                "advice": ("verify.py failed. The deliverables written by prepare.py are still "
                           "in place and honest. Record this failure in result.json "
                           "uncertainty rather than claiming a verified result.")})
        sys.exit(0)
