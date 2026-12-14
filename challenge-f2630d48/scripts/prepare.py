#!/usr/bin/env python3
"""Stage 1: read the case, classify the inputs by content, write the plan
skeleton -- and write honest deliverables immediately as a safety net.

Always exits 0. Read the JSON it prints, not the exit code.

  python3 scripts/prepare.py [--input /input] [--work /app/work] [--out DIR]

What it does NOT do: decide which label is wrong, what the right text is, or
where it goes. That is the model's judgement and it goes into textplan.json.
This script only makes that judgement checkable, by recording where every
piece of supplied text came from.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # keep the installed skill directory clean

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import textlib as T  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent

LANG_PATTERNS: List[Tuple[str, str, List[str]]] = [
    ("bilingual", "high", [r"中英双语", r"双语", r"bilingual",
                           r"中英对照", r"中英两行"]),
    ("en", "high", [r"保持英文", r"仍用英文", r"英文版",
                    r"keep\s+(?:the\s+)?(?:labels?\s+)?in\s+English", r"English[- ]only",
                    r"不要翻译成中文", r"English\s+version"]),
    ("zh", "high", [r"转为中文", r"转成中文", r"改为中文",
                    r"中文版", r"全部中文", r"中文标签",
                    r"Chinese\s+version", r"翻译成中文"]),
    ("en", "medium", [r"英文", r"English"]),
    ("zh", "medium", [r"中文", r"Chinese"]),
]

#: A cue inside a negation ("do not translate into Chinese") is evidence for the
#: opposite version, so it must never be counted as a cue for its own language.
NEGATION_RE = re.compile(
    "\u4e0d\u8981|\u4e0d\u5f97|\u4e0d\u53ef|\u8bf7\u52ff|\u52ff|\u7981\u6b62|\u65e0\u9700|"
    "\u4e0d\u5e94|do\\s+not|don't|avoid|never|without",
    re.IGNORECASE)

CORRECTION_PATTERNS = [
    r"[“「‘\"']([^”」’\"']{1,80})[”」’\"']",
    r"(\S[^\s]{0,60})\s*(?:→|->|=>|⇒)\s*(\S[^\s]{0,60})",
    r"(?:改为|应为|正确为|替换为|更正为|should\s+(?:read|be)|correct(?:ed)?\s+(?:text|to))\s*[:：]?\s*(\S[^\n]{0,80})",
]


extract_term_pairs = T.extract_term_pairs


def classify_inputs(input_dir: Path) -> Dict[str, Any]:
    """Classify every file under `input_dir` by content, not by filename."""
    rec: Dict[str, Any] = {"input_dir": str(input_dir.resolve()) if input_dir.is_dir() else None,
                           "files": [], "case_json": None, "images": [], "text_inputs": [],
                           "term_tables": [], "font_rules": None, "capability_scope": None,
                           "instructions": []}
    if not input_dir.is_dir():
        rec["error"] = (f"{input_dir} is not a directory. Pass --input with the directory that "
                        "holds the case material. Continuing with whatever else was given.")
        return rec
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        entry: Dict[str, Any] = {"path": str(p.resolve()), "bytes": p.stat().st_size,
                                 "sha256": T.sha256_file(p), "kind": "unknown"}
        info = T.image_info(p)
        if info.get("opens"):
            entry.update(kind="image", format=info["format"], size=info["size"])
            rec["images"].append(entry)
            rec["files"].append(entry)
            continue
        if not T.is_probably_text(p):
            entry["kind"] = "binary-unrecognised"
            rec["files"].append(entry)
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        data = None
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if isinstance(data, (dict, list)):
            entry["kind"] = _classify_json(data, p.name)
            if entry["kind"] == "case":
                rec["case_json"] = entry["path"]
            elif entry["kind"] == "term_table":
                pairs = extract_term_pairs(data)
                entry["term_pairs"] = len(pairs)
                rec["term_tables"].append(entry)
            elif entry["kind"] == "font_rules":
                rec["font_rules"] = entry["path"]
            elif entry["kind"] == "capability_scope":
                rec["capability_scope"] = entry["path"]
        else:
            entry["kind"] = "instructions" if p.suffix.lower() in (".md", ".txt", ".rst") else "text"
            if entry["kind"] == "instructions":
                rec["instructions"].append(entry["path"])
        if entry["kind"] != "case":
            rec["text_inputs"].append(entry["path"])
        rec["files"].append(entry)
    return rec


def _classify_json(data: Any, name: str) -> str:
    keys = set()
    if isinstance(data, dict):
        keys = {str(k).lower() for k in data.keys()}
    blob = json.dumps(data, ensure_ascii=False).lower()
    if keys & {"case_id", "output_contract", "input_files"}:
        return "case"
    if any(k in keys for k in ("font", "fonts", "font_rules", "typography")) or \
       re.search(r"font|字体|字号|typeface", blob):
        if re.search(r"font|字体|typeface", blob) and not extract_term_pairs(data):
            return "font_rules"
    if any(k in keys for k in ("scope", "capability", "capabilities", "allowed", "forbidden",
                               "in_scope", "out_of_scope")) or \
       re.search(r"scope|capabilit|allowed|forbidden|边界|范围", blob):
        if not extract_term_pairs(data):
            return "capability_scope"
    if extract_term_pairs(data):
        return "term_table"
    return "json"


def build_corpus(paths: List[str]) -> Dict[str, str]:
    """file -> searchable NFC text. The only place provenance may be satisfied from."""
    return T.load_material(paths)


def detect_language(corpus: Dict[str, str], instructions: List[str]) -> Dict[str, Any]:
    """Required output language, with the quote that justifies it.

    Returns `required_language: "unresolved"` rather than guessing when nothing
    in the material states it. Guessing here is the single most expensive error
    available in this task: task.md says never to turn an English figure Chinese
    just because the prompt is Chinese.
    """
    searched = instructions or list(corpus.keys())
    hits: List[Dict[str, Any]] = []
    for lang, conf, pats in LANG_PATTERNS:
        for pat in pats:
            for src in searched:
                text = corpus.get(src, "")
                m = re.search(pat, text, re.IGNORECASE)
                if m:
                    lo = max(0, m.start() - 60)
                    before = text[max(0, m.start() - 12):m.start()]
                    negated = bool(NEGATION_RE.search(before))
                    hits.append({"language": lang,
                                 "confidence": "negated" if negated else conf,
                                 "pattern": pat, "source": src, "negated": negated,
                                 "evidence": text[lo:m.end() + 60].replace("\n", " ").strip()})
    high = [h for h in hits if h["confidence"] == "high"]
    chosen = high[0] if high else (hits[0] if hits else None)
    langs_high = sorted({h["language"] for h in high})
    out: Dict[str, Any] = {
        "required_language": chosen["language"] if chosen else "unresolved",
        "confidence": chosen["confidence"] if chosen else "none",
        "evidence": chosen["evidence"] if chosen else None,
        "evidence_source": chosen["source"] if chosen else None,
        "all_hits": hits[:12],
        "conflict": len(langs_high) > 1,
    }
    if out["conflict"]:
        out["confidence"] = "conflicting"
        out["note"] = (f"High-confidence cues for more than one language version were found "
                       f"({', '.join(langs_high)}). Read the case instructions yourself, set "
                       "required_language in textplan.json by hand, and quote the sentence you "
                       "relied on in language_evidence.")
    if out["required_language"] == "unresolved":
        out["note"] = ("No sentence in the supplied material states the output language version. "
                       "Do NOT infer it from the language of the prompt. Set required_language "
                       "in textplan.json from the case instructions and record the quote; if the "
                       "case truly does not say, keep the original figure's language and "
                       "disclose that choice in result.json uncertainty.")
    return out


def harvest_candidates(corpus: Dict[str, str]) -> List[Dict[str, Any]]:
    """Strings in the material that look like a stated correct text.

    Advisory: the model still decides. Their value is that they give the model
    the exact codepoints the material used, so it can copy rather than retype.
    """
    out: List[Dict[str, Any]] = []
    seen = set()
    for src, text in corpus.items():
        for pat in CORRECTION_PATTERNS:
            for m in re.finditer(pat, text):
                for g in m.groups():
                    s = (g or "").strip().strip("。.,;；，")
                    if not s or len(s) > 90 or s in seen:
                        continue
                    seen.add(s)
                    out.append({"text": s, "source": src, "offset": m.start(),
                                "codepoints": T.codepoint_dump(s),
                                "watchlist": T.watchlist_hits(s)})
    return out[:60]


def plan_skeleton(case_id: str, lang: Dict[str, Any], canvas: Optional[List[int]],
                  base_image: Optional[str], pairs: List[Dict[str, Any]]) -> Dict[str, Any]:
    seeded: List[Dict[str, Any]] = []
    for i, p in enumerate(pairs[:40], 1):
        seeded.append({
            "id": f"L{i}",
            "role": "<group name: node | axis | legend | title | caption>",
            "locator": "<where this label sits in the figure, in words>",
            "action": "replace",
            "old_text": p["en"],
            "components": [{"text": p["zh"], "lang": "zh", "source": "term-table"},
                           {"text": p["en"], "lang": "en", "source": "term-table"}],
            "join": "newline",
            "final_text": p["zh"] + "\n" + p["en"],
            "bbox": ["<x0>", "<y0>", "<x1>", "<y1>"],
            "font_px": "<rendered glyph height in canvas px>",
            "lines": 2,
        })
    if not seeded:
        seeded = [{
            "id": "L1",
            "role": "<group name: node | axis | legend | title | caption>",
            "locator": "<where this label sits in the figure, in words>",
            "action": "replace",
            "old_text": "<the wrong text exactly as it appears now>",
            "components": [{"text": "<fragment copied verbatim from the case material>",
                            "lang": "en", "source": "task.md"}],
            "join": "none",
            "final_text": "<the components joined by the `join` string>",
            "bbox": ["<x0>", "<y0>", "<x1>", "<y1>"],
            "font_px": "<rendered glyph height in canvas px>",
            "lines": 1,
        }]
    return {
        "_how_to_fill": (
            "Delete this key when the plan is real. Every `components[].text` must appear "
            "VERBATIM somewhere in the case material -- copy and paste it, never retype it, "
            "because retyping is how micro sign U+00B5 becomes Greek mu U+03BC. `final_text` "
            "must equal the components joined by rules/text_rules.yaml:joiners[`join`]. "
            "`bbox` is [x0,y0,x1,y1] in canvas pixels of the FINAL label as you will place it. "
            "`font_px` is the rendered glyph height. Add every label you touch; add labels you "
            "deliberately leave alone with action \"keep\" only if the case asks about them."),
        "case_id": case_id,
        "required_language": lang["required_language"],
        "language_evidence": lang.get("evidence"),
        "bilingual_arrangement": ("<stacked | slash | paren | none>"
                                  if lang["required_language"] == "bilingual" else "none"),
        "canvas": canvas or ["<width>", "<height>"],
        "base_image": base_image,
        "labels": seeded,
        "graphic_keepout": [{"name": "<arrow / marker / node edge the label must not cover>",
                             "bbox": ["<x0>", "<y0>", "<x1>", "<y1>"]}],
        "notes": "",
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    ap.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))
    ap.add_argument("--out", default=None, help="override the output directory")
    ap.add_argument("--case", default=None, help="explicit path to case.json")
    ap.add_argument("--rules", default=None)
    args = ap.parse_args(argv)

    report: Dict[str, Any] = {"stage": "prepare", "ok": True, "problems": [],
                              "normalisation": "Unicode NFC only; NFKC never applied.",
                              "normalisation_applied": T.NFC_FOLDS_AWAY}

    work = Path(args.work)
    try:
        work.mkdir(parents=True, exist_ok=True)
    except Exception:
        work = Path("work")
        work.mkdir(parents=True, exist_ok=True)
        report["problems"].append(f"--work was not writable; using {work.resolve()}")
    report["work_dir"] = str(work.resolve())

    inputs = classify_inputs(Path(args.input))
    if inputs.get("error"):
        report["problems"].append(inputs["error"])
    report["inputs"] = inputs

    case_path = args.case or inputs.get("case_json")
    case = T.try_read_json(case_path) if case_path else None
    if case is None:
        for cand in (Path(args.input) / "case.json", Path("/input/case.json")):
            case = T.try_read_json(cand)
            if case:
                case_path = str(cand.resolve())
                break
    if case is None:
        report["problems"].append(
            "No readable case.json was found. Continuing with the documented fallback "
            "contract. This must appear in result.json uncertainty.")
    report["case_json"] = case_path
    case_id = str((case or {}).get("case_id") or os.environ.get("CASE_ID") or "unknown-case")
    report["case_id"] = case_id

    contract, contract_why = T.resolve_contract(case)
    out_dir = Path(args.out).resolve() if args.out else None
    if out_dir is None:
        out_dir, out_why = T.resolve_output_dir(case)
    else:
        out_why = "--out argument"
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = T.contract_targets(contract, out_dir)
    report.update(output_dir=str(out_dir), output_dir_source=out_why,
                  contract=contract, contract_source=contract_why, targets=targets)

    rules = T.load_rules(SKILL_DIR, args.rules)
    report["rules_source"] = rules["_source"]
    report["fonts"] = T.probe_fonts()
    report["dependencies"] = T.DEPS
    if not T.DEPS["PIL"]:
        report["problems"].append(
            "Pillow is absent: canvas size, output format and the non-target pixel guard "
            "cannot be measured. They will be reported as `skipped`, never as `pass`.")
    if not T.DEPS["numpy"]:
        report["problems"].append(
            "numpy is absent: the non-target pixel guard falls back to a slower sampled "
            "comparison; its verdict is marked `degraded`.")

    corpus = build_corpus(inputs["text_inputs"])
    report["corpus_files"] = sorted(corpus.keys())
    lang = detect_language(corpus, inputs["instructions"])
    report["language"] = lang

    pairs: List[Dict[str, Any]] = []
    for tt in inputs["term_tables"]:
        data = T.try_read_json(tt["path"])
        if data is not None:
            pairs += extract_term_pairs(data)
    report["term_pairs_found"] = len(pairs)
    report["term_table_files"] = [t["path"] for t in inputs["term_tables"]]
    if not pairs and lang["required_language"] == "bilingual":
        report["problems"].append(
            "A bilingual version is required but no 中英对照表 was found among the inputs. "
            "Take each pairing from the case instructions verbatim and disclose that no "
            "structured table was supplied.")

    base = None
    canvas = None
    if inputs["images"]:
        base = max(inputs["images"], key=lambda e: e["bytes"])
        canvas = base.get("size")
        if len(inputs["images"]) > 1:
            report["problems"].append(
                "More than one image was supplied. prepare.py chose the largest as the base "
                f"figure ({base['path']}). Confirm that choice and correct base_image in "
                "textplan.json if it is wrong.")
    report["base_image"] = base["path"] if base else None
    report["canvas"] = canvas
    if base is None:
        report["problems"].append(
            "No readable image was found in the input directory, so there is no base figure. "
            "Check --input. Deliverables will be written with status \"blocked\".")

    plan_path = work / "textplan.json"
    if plan_path.is_file():
        report["plan"] = str(plan_path.resolve())
        report["plan_note"] = "An existing textplan.json was left untouched."
    else:
        report["plan"] = T.write_json(
            plan_path, plan_skeleton(case_id, lang, canvas,
                                     base["path"] if base else None, pairs))
    harvest_from = {k: v for k, v in corpus.items()
                    if k in set(inputs["instructions"])
                    or k in {t["path"] for t in inputs["term_tables"]}} or corpus
    report["candidate_correct_texts"] = harvest_candidates(harvest_from)
    T.write_json(work / "brief.json", report)

    # --- safety net: honest deliverables exist from this moment on ---------
    net = write_safety_net(targets, base["path"] if base else None, case_id, report)
    report["safety_net"] = net
    report["next"] = [
        f"1. Fill in {report['plan']} -- labels, bboxes, font sizes, keepouts.",
        "2. python3 \"$SKILL_DIR/scripts/genfigure.py\" request --plan <work>/textplan.json",
        "3. Call your image model on the request packet it wrote; save the answer.",
        "4. python3 \"$SKILL_DIR/scripts/verify.py\" --plan <work>/textplan.json "
        "--generated <the model's answer>",
        "5. Fix every must_fix item by regenerating, then re-run verify.py.",
    ]
    T.write_json(work / "brief.json", report)
    T.emit(report)
    return 0


def write_safety_net(targets: Dict[str, Dict[str, Any]], base: Optional[str],
                     case_id: str, report: Dict[str, Any]) -> Dict[str, Any]:
    """Write blocked-but-valid deliverables now, so a later crash still leaves
    files that satisfy the contract's existence requirement and lie about nothing."""
    net: Dict[str, Any] = {"written": [], "status": "blocked"}
    fig = targets.get("figure") or next(
        (v for k, v in targets.items() if v.get("format") in ("png", "jpg", "jpeg", "svg", "pdf", "tif", "tiff")),
        None)
    if fig and fig.get("path"):
        dest = Path(fig["path"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        if base and not dest.exists():
            try:
                shutil.copy2(base, dest)
                net["written"].append(str(dest))
                net["figure_is"] = ("an unmodified copy of the input figure -- a placeholder, "
                                    "not an edit")
            except Exception as exc:
                net["figure_error"] = f"{type(exc).__name__}: {exc}"
    lc = targets.get("labels_check")
    if lc and lc.get("path") and not Path(lc["path"]).exists():
        net["written"].append(T.write_json(lc["path"], {
            "case_id": case_id,
            "status": "blocked",
            "stage": "prepare: no figure has been generated yet",
            "required_language": report["language"]["required_language"],
            "normalisation": "Unicode NFC only; NFKC never applied.",
            "normalisation_applied": T.NFC_FOLDS_AWAY,
            "labels": [],
            "summary": {"labels_declared": 0, "text_mismatches": None,
                        "note": "No label was verified because no figure exists yet."},
        }))
    rj = Path(report["output_dir"]) / "result.json"
    if not rj.exists():
        net["written"].append(T.write_json(rj, {
            "case_id": case_id,
            "status": "blocked",
            "summary": ("Inputs were read and a plan skeleton written; no figure has been "
                        "generated yet, so the deliverable figure is an unmodified copy of "
                        "the input."),
            **{k: v["path"] for k, v in targets.items() if v.get("path")},
            "sources": [e["path"] for e in report["inputs"].get("files", [])],
            "uncertainty": [
                "No label edit has been applied. This file was written by prepare.py as a "
                "safety net so that a later failure still leaves an honest record.",
                report["contract_source"],
            ],
            "change_record": [],
        }))
    return net


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # never let stage 1 die without a report
        T.emit({"stage": "prepare", "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "advice": ("prepare.py failed. Re-run with explicit --input/--work/--out. "
                           "If it fails again, continue by hand: read /input/case.json for "
                           "output_contract, write the figure and labels_check.json into "
                           "output_root, and record the failure in result.json uncertainty.")})
        sys.exit(0)
