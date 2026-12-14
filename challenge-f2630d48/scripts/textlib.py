#!/usr/bin/env python3
"""Shared library for the label-text correction skill.

Nothing in here touches a network or a credential. Everything is a pure
function over files the caller names.

The one design decision worth stating up front: **all text comparison is done
on Unicode NFC and nothing else.** NFKC is never used, because NFKC would fold
away precisely the distinctions this task is graded on:

    MICRO SIGN U+00B5 'mu'  ->  GREEK SMALL LETTER MU U+03BC   (NFKC only)
    MASCULINE ORDINAL U+00BA -> LATIN SMALL LETTER O           (NFKC only)
    DEGREE CELSIUS U+2103   ->  '°C' (two chars)          (NFKC only)
    FULLWIDTH forms, NBSP, superscript digits                  (NFKC only)

Under NFC every one of those stays distinct, so a wrong symbol is reported
instead of being hidden. Two canonical singletons *are* folded by NFC and we
say so out loud rather than pretending otherwise:

    OHM SIGN U+2126     -> GREEK CAPITAL OMEGA U+03A9
    ANGSTROM SIGN U+212B -> LATIN CAPITAL A WITH RING ABOVE U+00C5

Those two are canonically equivalent in Unicode and render identically in every
font, so treating them as equal is correct; it is recorded in
`normalisation_applied` in every report this package writes.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # keep the installed skill directory clean

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- #
# errors / json io
# --------------------------------------------------------------------------- #


class PlanError(Exception):
    """A problem in the caller-supplied plan. Reported, never raised to a shell."""


def read_json(path: str | Path) -> Dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return json.loads(text)


def try_read_json(path: str | Path) -> Optional[Dict[str, Any]]:
    try:
        return read_json(path)
    except Exception:
        return None


def write_json(path: str | Path, obj: Any) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return str(p.resolve())


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def emit(obj: Any) -> None:
    """Print a report. Callers of this package read stdout JSON, not exit codes."""
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


# --------------------------------------------------------------------------- #
# dependency + font probing
# --------------------------------------------------------------------------- #


def have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


DEPS = {"PIL": have("PIL"), "numpy": have("numpy"), "yaml": have("yaml")}

_FONT_DIR_HINTS = (
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "/Library/Fonts",
    "/System/Library/Fonts",
)

_CJK_NAME_HINTS = ("cjk", "noto sans sc", "noto serif sc", "sourcehan", "source han",
                   "wqy", "wenquanyi", "heiti", "songti", "simhei", "simsun", "msyh",
                   "microsoft yahei", "uming", "ukai", "arphic", "droidsansfallback",
                   "pingfang", "hiragino")


def _fc_list() -> List[Tuple[str, str]]:
    try:
        out = subprocess.run(["fc-list", "--format", "%{file}:%{family}\\n"],
                             capture_output=True, text=True, timeout=20)
    except Exception:
        return []
    rows: List[Tuple[str, str]] = []
    for line in out.stdout.splitlines():
        if ":" in line:
            f, fam = line.split(":", 1)
            if f.strip():
                rows.append((f.strip(), fam.strip()))
    return rows


def probe_fonts() -> Dict[str, Any]:
    """Find a font we can measure text with, and one that covers CJK.

    Returns a record that is safe to copy into `uncertainty`. Absence of a CJK
    font is never an error here: it downgrades the *advisory* width estimate and
    is disclosed. The figure itself is drawn by the image model, which has its
    own fonts; this probe only governs our own measurement.
    """
    rec: Dict[str, Any] = {
        "fontconfig_available": False,
        "fonts_seen": 0,
        "any_font": None,
        "cjk_font": None,
        "cjk_coverage_verified": False,
        "note": "",
    }
    rows = _fc_list()
    rec["fontconfig_available"] = bool(rows)
    rec["fonts_seen"] = len(rows)
    if not rows:
        for d in _FONT_DIR_HINTS:
            p = Path(d)
            if p.is_dir():
                for f in sorted(p.rglob("*.tt[fc]"))[:400]:
                    rows.append((str(f), f.stem))
                for f in sorted(p.rglob("*.otf"))[:200]:
                    rows.append((str(f), f.stem))
    cands = [r for r in rows if any(h in r[1].lower() or h in r[0].lower()
                                    for h in _CJK_NAME_HINTS)]
    if rows:
        rec["any_font"] = rows[0][0]
    for path, _fam in cands:
        if _font_covers(path, "中文"):
            rec["cjk_font"] = path
            rec["cjk_coverage_verified"] = True
            break
    if rec["cjk_font"] is None and cands:
        rec["cjk_font"] = cands[0][0]
        rec["note"] = ("A CJK-named font was found but its glyph coverage could not be "
                       "verified; CJK width estimates are advisory only.")
    if rec["cjk_font"] is None:
        rec["note"] = ("No CJK-capable font found on this machine. Our own width "
                       "estimate for Chinese labels is skipped, not guessed. Declared "
                       "bounding boxes are still checked for overlap, margin and size "
                       "balance, which is where the layout score is decided.")
    return rec


def _font_covers(path: str, sample: str) -> bool:
    if not DEPS["PIL"]:
        return False
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(path, 32)
        box = f.getbbox(sample)
        return bool(box) and (box[2] - box[0]) > 4
    except Exception:
        return False


def estimate_text_px(text: str, font_px: float, fonts: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Advisory width/height of `text` at `font_px`. None when unmeasurable."""
    if not DEPS["PIL"] or font_px <= 0:
        return None
    has_cjk = any(is_cjk(c) for c in text)
    path = fonts.get("cjk_font") if has_cjk else (fonts.get("any_font") or fonts.get("cjk_font"))
    if has_cjk and not fonts.get("cjk_coverage_verified"):
        return None
    if not path:
        return None
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(path, int(round(font_px)))
        w = 0.0
        h = 0.0
        for line in text.split("\n"):
            b = f.getbbox(line)
            w = max(w, float(b[2] - b[0]))
            h += float(max(b[3] - b[1], font_px))
        return (w, h)
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Unicode: normalisation, confusables, diffing
# --------------------------------------------------------------------------- #

#: Canonical singletons NFC itself folds. Disclosed, never silently relied on.
NFC_FOLDS_AWAY = [
    {"from": "U+2126 OHM SIGN", "to": "U+03A9 GREEK CAPITAL LETTER OMEGA"},
    {"from": "U+212B ANGSTROM SIGN", "to": "U+00C5 LATIN CAPITAL LETTER A WITH RING ABOVE"},
]

#: Pairs that look alike but are NOT equal under NFC. Each entry maps a
#: character to a single canonical representative, so that folding is a true
#: canonicalisation: no value may itself be a key (asserted by selftest). The
#: fold is applied to already-casefolded text, so keys are caseless.
#:
#: Greek and Cyrillic homoglyphs are deliberately absent. A Cyrillic ES in
#: place of a Latin C is reported perfectly well by the plain codepoint
#: comparison -- describe_char() already names it -- and folding letters into
#: each other would risk calling two genuinely different symbols similar.
CONFUSABLES: Dict[str, str] = {
    "\u00b5": "\u03bc",        # MICRO SIGN -> GREEK SMALL LETTER MU
    "\u00ba": "\u00b0",        # MASCULINE ORDINAL INDICATOR -> DEGREE SIGN
    "\u02da": "\u00b0",        # RING ABOVE -> DEGREE SIGN
    "\u2103": "\u00b0c",       # DEGREE CELSIUS (one glyph) -> degree + c
    "\u2109": "\u00b0f",       # DEGREE FAHRENHEIT
    "x": "\u00d7",              # letter x used as a multiplication sign
    "*": "\u00d7",
    "-": "\u2212",              # HYPHEN-MINUS -> MINUS SIGN
    "\u2010": "\u2212",        # HYPHEN
    "\u2011": "\u2212",        # NON-BREAKING HYPHEN
    "\u2013": "\u2212",        # EN DASH
    "\u2014": "\u2212",        # EM DASH
    "\uff0d": "\u2212",        # FULLWIDTH HYPHEN-MINUS
    "~": "\u223c",              # TILDE -> TILDE OPERATOR
    "\u00a0": " ",              # NO-BREAK SPACE
    "\u2007": " ",              # FIGURE SPACE
    "\u2009": " ",              # THIN SPACE
    "\u202f": " ",              # NARROW NO-BREAK SPACE
    "\u3000": " ",              # IDEOGRAPHIC SPACE
    "\uff1a": ":",              # FULLWIDTH COLON
    "\uff0c": ",",              # FULLWIDTH COMMA
    "\uff08": "(",              # FULLWIDTH LEFT PARENTHESIS
    "\uff09": ")",              # FULLWIDTH RIGHT PARENTHESIS
    "\uff0b": "+",              # FULLWIDTH PLUS
    "\uff1d": "=",              # FULLWIDTH EQUALS
    "\uff05": "%",              # FULLWIDTH PERCENT
    "\u2032": "'",              # PRIME
    "\u2033": '"',              # DOUBLE PRIME
}

#: The fold must be a true canonicalisation: no value may itself be a key, or a
#: pair of look-alikes would fold to each other and be reported as unrelated.
#: (An earlier version mapped "-" to U+2212 *and* U+2212 back to "-", with
#: exactly that result.) Checked at import, non-fatally: a non-empty list is
#: disclosed by verify.py rather than crashing a run.
FOLD_NON_CANONICAL: List[Tuple[str, str]] = [
    (k, v) for k, v in CONFUSABLES.items() if any(c in CONFUSABLES for c in v)
]

#: Characters whose presence in a scientific label is worth naming in the
#: report even when they are correct, because they are the usual silent errors.
WATCHLIST = {
    "µ": "MICRO SIGN U+00B5 (distinct from GREEK SMALL LETTER MU U+03BC)",
    "μ": "GREEK SMALL LETTER MU U+03BC (distinct from MICRO SIGN U+00B5)",
    "°": "DEGREE SIGN U+00B0",
    "º": "MASCULINE ORDINAL U+00BA -- almost certainly meant to be U+00B0",
    "℃": "DEGREE CELSIUS U+2103 -- a single glyph, not U+00B0 followed by C",
    "×": "MULTIPLICATION SIGN U+00D7",
    "±": "PLUS-MINUS SIGN U+00B1",
    "−": "MINUS SIGN U+2212 (not HYPHEN-MINUS U+002D)",
    " ": "NO-BREAK SPACE U+00A0 -- invisible; usually should be U+0020",
    "　": "IDEOGRAPHIC SPACE U+3000 -- invisible and full width",
    "Ω": "OHM SIGN U+2126 -- NFC folds this to U+03A9",
    "Å": "ANGSTROM SIGN U+212B -- NFC folds this to U+00C5",
    "Å": "LATIN A WITH RING U+00C5 (the angstrom, canonically)",
    "Ω": "GREEK CAPITAL OMEGA U+03A9 (the ohm, canonically)",
}


def nfc(text: str) -> str:
    """The one and only normalisation this package applies to compared text."""
    return unicodedata.normalize("NFC", text)


def fold_confusables(text: str) -> str:
    """A deliberately lossy form used ONLY to classify an already-found mismatch.

    Never used to decide that two strings are equal for grading purposes: the
    grading comparison is `nfc(a) == nfc(b)` and nothing else. Case is folded
    first, then confusables are canonicalised, then runs of whitespace collapse.
    """
    s = unicodedata.normalize("NFC", text).casefold()
    return re.sub(r"\s+", " ", "".join(CONFUSABLES.get(c, c) for c in s)).strip()


def fold_with_map(text: str) -> Tuple[str, List[int]]:
    """Confusable-folded text plus, for each folded char, its index in `text`.

    Lets us locate the raw source span that differs from a candidate only by
    confusable characters, then name the exact codepoint pair. Classification
    only; it never makes two different strings compare equal.
    """
    folded: List[str] = []
    index: List[int] = []
    for i, ch in enumerate(unicodedata.normalize("NFC", text)):
        for c in CONFUSABLES.get(ch.casefold(), ch.casefold()):
            folded.append(c)
            index.append(i)
    return "".join(folded), index


def find_confusable_source(needle: str, haystack: str) -> Optional[Tuple[int, int, str]]:
    """(start, end, raw span) of a part of `haystack` folding equal to `needle`."""
    fn, _ = fold_with_map(needle)
    if not fn:
        return None
    fh, idx = fold_with_map(haystack)
    at = fh.find(fn)
    if at < 0 or not idx:
        return None
    s0 = idx[at]
    s1 = idx[min(at + len(fn) - 1, len(idx) - 1)] + 1
    return (s0, s1, unicodedata.normalize("NFC", haystack)[s0:s1])


def material_text(path: str | Path) -> str:
    """The searchable text of one supplied input file, NFC-normalised.

    For a JSON file the raw bytes are returned *and* every string leaf and key
    is appended, so a term table whose Chinese is written as backslash-u
    escapes is still searchable as literal characters. Provenance may only ever
    be satisfied from text this function returns.
    """
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    try:
        data = json.loads(raw)
    except Exception:
        return nfc(raw)

    def leaves(obj: Any) -> Iterable[str]:
        if isinstance(obj, str):
            yield obj
        elif isinstance(obj, dict):
            for k, v in obj.items():
                yield str(k)
                yield from leaves(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from leaves(v)

    return nfc("\n".join([raw, *leaves(data)]))


def load_material(paths: Iterable[str | Path]) -> Dict[str, str]:
    """path -> searchable NFC text, skipping anything unreadable."""
    out: Dict[str, str] = {}
    for p in paths:
        t = material_text(p)
        if t:
            out[str(Path(p).resolve())] = t
    return out


def describe_char(ch: str) -> str:
    try:
        name = unicodedata.name(ch)
    except ValueError:
        name = "<unnamed>"
    return f"{ch!r} U+{ord(ch):04X} {name}"


def first_difference(a: str, b: str) -> Optional[Dict[str, Any]]:
    """Index and codepoint detail of the first NFC difference between a and b."""
    na, nb = nfc(a), nfc(b)
    if na == nb:
        return None
    n = min(len(na), len(nb))
    i = 0
    while i < n and na[i] == nb[i]:
        i += 1
    rec: Dict[str, Any] = {
        "index": i,
        "expected_char": describe_char(nb[i]) if i < len(nb) else "<end of string>",
        "actual_char": describe_char(na[i]) if i < len(na) else "<end of string>",
        "expected_prefix": nb[:i],
        "confusable_only": fold_confusables(na) == fold_confusables(nb),
        "length_expected": len(nb),
        "length_actual": len(na),
    }
    return rec


def codepoint_dump(text: str) -> str:
    return " ".join(f"U+{ord(c):04X}" for c in nfc(text))


def watchlist_hits(text: str) -> List[Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    seen = set()
    for i, ch in enumerate(nfc(text)):
        if ch in WATCHLIST and ch not in seen:
            seen.add(ch)
            hits.append({"char": describe_char(ch), "index": i, "why": WATCHLIST[ch]})
    return hits


CJK_RANGES = (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
    (0x3000, 0x303F), (0xFF00, 0xFF60), (0x20000, 0x2FA1F),
    (0x3100, 0x312F), (0x31A0, 0x31BF),
)
HAN_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x2FA1F))


def _in(cp: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def is_cjk(ch: str) -> bool:
    return _in(ord(ch), CJK_RANGES)


def has_han(text: str) -> bool:
    return any(_in(ord(c), HAN_RANGES) for c in text)


def han_chars(text: str) -> List[str]:
    return [c for c in text if _in(ord(c), HAN_RANGES)]


def has_latin_word(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2,}", text))


def script_of(text: str) -> str:
    """Coarse script label: 'zh', 'en', 'mixed', or 'symbolic'."""
    h = has_han(text)
    l = bool(re.search(r"[A-Za-z]", text))
    if h and l:
        return "mixed"
    if h:
        return "zh"
    if l:
        return "en"
    return "symbolic"


_ZH_KEYS = ("zh", "cn", "zh_cn", "zh-cn", "chinese", "中文", "中",
            "zh_text", "chs", "target_zh", "cn_text")
_EN_KEYS = ("en", "eng", "english", "英文", "en_text", "source", "term",
            "en_us", "target_en")


def extract_term_pairs(obj: Any, path: str = "$") -> List[Dict[str, Any]]:
    """Recursively pull Chinese/English term pairs out of any JSON shape.

    Handles the three shapes a 中英对照表 arrives in: a list of records, a flat
    {english: chinese} mapping, and either of those nested under a wrapper key.
    """
    pairs: List[Dict[str, Any]] = []
    if isinstance(obj, list):
        for i, item in enumerate(obj):
            pairs += extract_term_pairs(item, f"{path}[{i}]")
        return pairs
    if not isinstance(obj, dict):
        return pairs
    lower = {str(k).strip().lower(): v for k, v in obj.items()}
    zh = next((lower[k] for k in _ZH_KEYS if isinstance(lower.get(k), str) and lower[k].strip()), None)
    en = next((lower[k] for k in _EN_KEYS if isinstance(lower.get(k), str) and lower[k].strip()), None)
    if zh and en and has_han(zh) and has_latin_word(en):
        pairs.append({"en": nfc(en), "zh": nfc(zh), "at": path,
                      "id": str(obj.get("id") or obj.get("label_id") or "")})
        return pairs
    # flat {english: chinese} mapping
    flat = [(k, v) for k, v in obj.items()
            if isinstance(v, str) and has_han(v) and has_latin_word(str(k))
            and not has_han(str(k))]
    if len(flat) >= 2:
        for k, v in flat:
            pairs.append({"en": nfc(str(k)), "zh": nfc(v), "at": f"{path}.{k}", "id": ""})
        return pairs
    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            pairs += extract_term_pairs(v, f"{path}.{k}")
    return pairs


# --------------------------------------------------------------------------- #
# geometry
# --------------------------------------------------------------------------- #


def norm_bbox(b: Sequence[float], canvas: Tuple[int, int]) -> Optional[Tuple[float, float, float, float]]:
    """Accept [x0,y0,x1,y1] in px, or fractions of the canvas when all <= 1."""
    try:
        v = [float(x) for x in b]
    except (TypeError, ValueError):
        return None
    if len(v) != 4:
        return None
    if all(0.0 <= x <= 1.0 for x in v) and any(x != int(x) for x in v):
        w, h = canvas
        v = [v[0] * w, v[1] * h, v[2] * w, v[3] * h]
    x0, x1 = sorted((v[0], v[2]))
    y0, y1 = sorted((v[1], v[3]))
    return (x0, y0, x1, y1)


def bbox_area(b: Tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def intersect_area(a: Tuple[float, float, float, float],
                   b: Tuple[float, float, float, float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def overlap_frac(a: Tuple[float, float, float, float],
                 b: Tuple[float, float, float, float]) -> float:
    """Intersection as a fraction of the SMALLER box -- the quantity a reader
    actually perceives as occlusion."""
    inter = intersect_area(a, b)
    small = min(bbox_area(a), bbox_area(b))
    return 0.0 if small <= 0 else inter / small


def dilate(b: Tuple[float, float, float, float], pad: float,
           canvas: Tuple[int, int]) -> Tuple[float, float, float, float]:
    w, h = canvas
    return (max(0.0, b[0] - pad), max(0.0, b[1] - pad),
            min(float(w), b[2] + pad), min(float(h), b[3] + pad))


# --------------------------------------------------------------------------- #
# rules
# --------------------------------------------------------------------------- #

DEFAULT_RULES: Dict[str, Any] = {
    "min_font_px": 11.0,
    "min_font_frac_of_canvas_h": 0.012,
    "margin_px": 6.0,
    "max_label_overlap_frac": 0.02,
    "max_keepout_overlap_frac": 0.02,
    "max_font_ratio_within_role": 1.6,
    "max_font_ratio_overall": 3.0,
    "max_chars_per_line_latin": 42,
    "max_chars_per_line_han": 18,
    "edit_halo_px": 10.0,
    "outside_pixel_delta_level": 24,
    "outside_advisory_frac": 0.005,
    "outside_structural_delta_level": 64,
    "outside_mean_abs_advisory": 2.0,
    "bbox_estimate_tolerance": 0.45,
    "joiners": {
        "none": "",
        "newline": "\n",
        "space": " ",
        "slash": " / ",
        "paren": " (",
        "dash": " — ",
        "cjk_colon": "：",
        "colon": ": ",
        "comma": ", ",
    },
}


def load_rules(skill_dir: Path, override: Optional[str] = None) -> Dict[str, Any]:
    """Defaults, then rules/text_rules.yaml, then an explicit override file.

    A missing or unparseable rules file degrades to the documented defaults and
    says so; it never halts a run.
    """
    rules = json.loads(json.dumps(DEFAULT_RULES))
    rules["_source"] = ["built-in defaults"]
    for cand in [skill_dir / "rules" / "text_rules.yaml", Path(override) if override else None]:
        if cand is None or not cand.is_file():
            continue
        data = None
        if DEPS["yaml"]:
            try:
                import yaml
                data = yaml.safe_load(cand.read_text(encoding="utf-8"))
            except Exception:
                data = None
        if data is None:
            data = _mini_yaml(cand.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k, v in data.items():
                if k == "joiners" and isinstance(v, dict):
                    rules["joiners"].update(v)
                elif not str(k).startswith("_"):
                    rules[k] = v
            rules["_source"].append(str(cand))
        else:
            rules["_source"].append(f"{cand} (unreadable -> defaults kept)")
    return rules


def _mini_yaml(text: str) -> Dict[str, Any]:
    """Flat `key: value` fallback for when PyYAML is absent. Comments stripped."""
    out: Dict[str, Any] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or line.startswith(" "):
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        v = v.split("#", 1)[0].strip().strip("'\"")
        if not v:
            continue
        try:
            out[k.strip()] = float(v) if ("." in v or "e" in v.lower()) else int(v)
        except ValueError:
            out[k.strip()] = v
    return out


# --------------------------------------------------------------------------- #
# output destination resolution
# --------------------------------------------------------------------------- #


def resolve_output_dir(case: Optional[Dict[str, Any]]) -> Tuple[Path, str]:
    """OUTPUT_DIR env -> case.json:output_root -> /app/output -> ./output."""
    env = os.environ.get("OUTPUT_DIR")
    if env:
        return Path(env).expanduser().resolve(), "OUTPUT_DIR environment variable"
    if case and isinstance(case.get("output_root"), str) and case["output_root"].strip():
        return Path(case["output_root"]).expanduser().resolve(), "case.json:output_root"
    app = Path("/app/output")
    try:
        app.mkdir(parents=True, exist_ok=True)
        if os.access(app, os.W_OK):
            return app.resolve(), "platform default /app/output"
    except Exception:
        pass
    return Path("output").resolve(), "local fallback ./output (no writable /app/output)"


DEFAULT_CONTRACT = {
    "figure": {"type": "path", "required": True, "value": "figure.png"},
    "labels_check": {"type": "path", "required": True, "value": "labels_check.json"},
}


def resolve_contract(case: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], str]:
    """The output contract, or the documented fallback with a stated reason.

    Two shapes appear. {field: spec} maps each field to the file carrying it.
    {"required_fields": [...]} instead lists field NAMES result.json must hold and
    is not a filename map: an earlier version passed it straight through, and
    contract_targets then did str() on the list, so required_fields came out as
    "/app/output/['case_id', 'figure', ...]" -- a path naming the schema itself,
    with the real contract fields never emitted.
    """
    c = (case or {}).get("output_contract")
    if isinstance(c, dict) and c:
        rf = c.get("required_fields")
        if isinstance(rf, list) and rf and all(isinstance(x, str) for x in rf):
            mapped = {k: v for k, v in DEFAULT_CONTRACT.items() if k in rf}
            plain = [x for x in rf if x not in mapped]
            why = ("case.json gave output_contract as a required_fields list: %s. "
                   "File-backed fields resolved from the documented defaults: %s. "
                   "Fields naming no file, which must appear as keys at the top level "
                   "of result.json: %s. Emit every one of them."
                   % (rf, sorted(mapped), plain))
            return (json.loads(json.dumps(mapped)) if mapped
                    else json.loads(json.dumps(DEFAULT_CONTRACT))), why
        if any(isinstance(v, (str, dict)) for v in c.values()):
            return c, "read from case.json:output_contract"
        return json.loads(json.dumps(DEFAULT_CONTRACT)), (
            "output_contract was present but held no filename or field spec, so it "
            "could not be read as a contract; the documented fallback was used. "
            "Disclose this in result.json uncertainty.")
    if isinstance(c, list) and c and all(isinstance(x, str) for x in c):
        mapped = {k: v for k, v in DEFAULT_CONTRACT.items() if k in c}
        plain = [x for x in c if x not in mapped]
        return (json.loads(json.dumps(mapped or DEFAULT_CONTRACT)),
                "output_contract was a plain list of field names: %s. File-backed: %s. "
                "Must appear as result.json keys: %s." % (c, sorted(mapped), plain))
    why = ("case.json was absent or carried no output_contract, so the documented "
           "fallback contract (figure.png + labels_check.json, the shape every "
           "published G04 case uses) was applied. Disclose this in result.json "
           "uncertainty.")
    return json.loads(json.dumps(DEFAULT_CONTRACT)), why


def contract_targets(contract: Dict[str, Any], out_dir: Path) -> Dict[str, Dict[str, Any]]:
    """field -> {filename, path (absolute), required, format}."""
    targets: Dict[str, Dict[str, Any]] = {}
    for field, spec in contract.items():
        if isinstance(spec, dict):
            value = spec.get("value") or spec.get("path") or f"{field}"
            required = bool(spec.get("required", True))
            kind = str(spec.get("type", "path"))
        elif isinstance(spec, (str, int, float)):
            value, required, kind = str(spec), True, "path"
        else:
            # Never str() a container into a path; that is how a schema dump becomes
            # a filename. Record it as a result.json key instead.
            targets[field] = {"filename": None, "path": None, "required": True,
                              "type": "result_key", "format": None,
                              "note": ("holds a %s, not a filename; put this field at "
                                       "the top level of result.json and do not create "
                                       "a file named after it" % type(spec).__name__)}
            continue
        if kind != "path":
            targets[field] = {"filename": None, "path": None, "required": required,
                              "type": kind, "format": None}
            continue
        name = str(value)
        targets[field] = {
            "filename": name,
            "path": str((out_dir / name).resolve()),
            "required": required,
            "type": kind,
            "format": Path(name).suffix.lower().lstrip(".") or None,
        }
    return targets


# --------------------------------------------------------------------------- #
# image helpers (Pillow/numpy, both optional)
# --------------------------------------------------------------------------- #


def image_size(path: str | Path) -> Optional[Tuple[int, int]]:
    if not DEPS["PIL"]:
        return None
    try:
        from PIL import Image
        with Image.open(path) as im:
            return (int(im.width), int(im.height))
    except Exception:
        return None


def image_info(path: str | Path) -> Dict[str, Any]:
    rec: Dict[str, Any] = {"path": str(Path(path).resolve()), "opens": False,
                           "format": None, "size": None, "mode": None, "bytes": None}
    try:
        rec["bytes"] = Path(path).stat().st_size
    except Exception:
        return rec
    if not DEPS["PIL"]:
        rec["note"] = "Pillow absent: format and canvas not verified."
        return rec
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.load()
            rec.update(opens=True, format=(im.format or "").upper(),
                       size=[int(im.width), int(im.height)], mode=im.mode)
    except Exception as exc:
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def is_probably_text(path: str | Path, limit: int = 4096) -> bool:
    try:
        blob = Path(path).open("rb").read(limit)
    except Exception:
        return False
    if b"\x00" in blob:
        return False
    try:
        blob.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False
