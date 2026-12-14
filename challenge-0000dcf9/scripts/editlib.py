#!/usr/bin/env python3
"""Shared machinery for region-scoped generative figure editing.

Everything in this module is deterministic. It never calls a model.
Its job is to make a generative edit *containable* and *checkable*:

  * discover case inputs by content (never by filename),
  * turn a human region description into a pixel mask,
  * crop a region for the image model and composite its answer back
    so that pixels outside the editable mask are byte-identical,
  * measure the four invariants that the task's scored dimensions need.

Dependencies: Pillow + numpy. Both are probed with importlib.util.find_spec
and every entry point degrades honestly when they are absent.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SKILL_VERSION = "1.0.0"
SKILL_NAME = "local-figure-edit-guard"

# Deliverable keys we understand in an output_contract, and the documented
# default used when /input/case.json is missing or unparseable.
DEFAULT_OUTPUT_CONTRACT: Dict[str, Dict[str, Any]] = {
    "figure": {"type": "path", "required": True, "value": "figure.png"},
    "comparison": {"type": "path", "required": True, "value": "before_after.png"},
    "changes": {"type": "path", "required": True, "value": "changes.md"},
}

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
VECTOR_SUFFIXES = {".svg"}


# --------------------------------------------------------------------------
# dependency probing
# --------------------------------------------------------------------------

def have(module: str) -> bool:
    """True when `module` is importable, without importing it."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def dep_report() -> Dict[str, bool]:
    return {"PIL": have("PIL"), "numpy": have("numpy"), "yaml": have("yaml")}


def require_imaging() -> Tuple[Any, Any]:
    """Import Pillow + numpy or raise a DepMissing with a repair instruction."""
    missing = [name for name, ok in (("PIL", have("PIL")), ("numpy", have("numpy"))) if not ok]
    if missing:
        raise DepMissing(
            "Pillow and numpy are required for pixel work; missing: "
            + ", ".join(missing)
            + ". Do not fabricate an edited figure. Re-run with these available, "
            "or report status=blocked with this message in uncertainty."
        )
    from PIL import Image  # noqa: PLC0415  (deliberately late: probed above)
    import numpy as np  # noqa: PLC0415

    Image.MAX_IMAGE_PIXELS = None  # scientific figures are legitimately large
    return Image, np


class DepMissing(RuntimeError):
    pass


class PlanError(ValueError):
    """An edit plan that cannot be honoured; message is a repair instruction."""


# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------

def sha256_file(path: os.PathLike | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: os.PathLike | str, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path: os.PathLike | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def skill_dir() -> Path:
    """Package root: $SKILL_DIR when set, else the parent of scripts/."""
    env = os.environ.get("SKILL_DIR")
    if env and Path(env).is_dir():
        return Path(env).resolve()
    return Path(__file__).resolve().parent.parent


def load_rules(explicit: Optional[str] = None) -> Dict[str, Any]:
    """Thresholds from rules/edit_rules.yaml; falls back to built-in defaults."""
    defaults: Dict[str, Any] = {
        "context_margin_px": 48,
        "feather_px": 2,
        "min_target_changed_frac": 0.02,
        "pixel_tolerance": 0,
        "max_repair_rounds": 3,
        "svg_embedded_raster_area_frac": 0.5,
        "cli_candidates": [],
        "endpoint_env_vars": [
            "IMAGE_MODEL_ENDPOINT",
            "IMAGE_EDIT_ENDPOINT",
            "IMAGE_API_BASE",
        ],
        "key_env_vars": ["IMAGE_MODEL_API_KEY", "IMAGE_API_KEY"],
        "model_env_vars": ["IMAGE_MODEL", "IMAGE_MODEL_NAME"],
    }
    path = Path(explicit) if explicit else skill_dir() / "rules" / "edit_rules.yaml"
    if not path.is_file() or not have("yaml"):
        return defaults
    try:
        import yaml  # noqa: PLC0415

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001 -- a broken rules file must not stop
        # the run; defaults are documented in README and in this function.
        defaults["rules_load_error"] = f"{type(exc).__name__}: {exc}"
        return defaults
    if isinstance(data, dict):
        for k, v in data.items():
            if v is not None:
                defaults[k] = v
    return defaults


def resolve_output_dir(case: Optional[Dict[str, Any]] = None) -> Path:
    """OUTPUT_DIR -> case.json:output_root -> /app/output -> ./output."""
    env = os.environ.get("OUTPUT_DIR")
    if env:
        return Path(env).resolve()
    if case and isinstance(case.get("output_root"), str) and case["output_root"]:
        return Path(case["output_root"]).resolve()
    app = Path("/app/output")
    try:
        app.mkdir(parents=True, exist_ok=True)
        if os.access(app, os.W_OK):
            return app.resolve()
    except OSError:
        pass
    return Path("output").resolve()


def resolve_work_dir() -> Path:
    env = os.environ.get("WORK_DIR")
    if env:
        p = Path(env)
    else:
        p = Path("/app/work")
        try:
            p.mkdir(parents=True, exist_ok=True)
            if not os.access(p, os.W_OK):
                p = Path("work")
        except OSError:
            p = Path("work")
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


# --------------------------------------------------------------------------
# input autodiscovery (by content, never by filename)
# --------------------------------------------------------------------------

_VERSION_KEYS = {"versions", "version_history", "rounds", "history", "base_version",
                 "current_version", "lineage", "chain"}
_SCOPE_KEYS = {"capability_scope", "capabilities", "allowed", "supported",
               "scope", "allow", "deny", "forbidden"}
_TASK_HINTS = ("保护", "修改", "底图", "版本", "目标", "protect", "modify", "region",
               "base image", "round")


def _probe_image(path: Path) -> Optional[Dict[str, Any]]:
    if not have("PIL"):
        return None
    try:
        from PIL import Image  # noqa: PLC0415

        Image.MAX_IMAGE_PIXELS = None
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            return {"width": im.width, "height": im.height, "format": im.format,
                    "mode": im.mode}
    except Exception:  # noqa: BLE001 -- "is this an image?" must never raise;
        # a non-image or truncated file is simply not classified as an image.
        return None


def discover_inputs(roots: Sequence[os.PathLike | str]) -> Dict[str, Any]:
    """Classify every file under `roots` by content.

    Returns {"images": [...], "json": [...], "text": [...], "vectors": [...],
             "case": {...}|None, "versions": {...}|None, "scope": {...}|None,
             "task_text": [...], "notes": [...]}
    """
    out: Dict[str, Any] = {"images": [], "json": [], "text": [], "vectors": [],
                           "case": None, "case_path": None, "versions": None,
                           "versions_path": None, "scope": None,
                           "task_text": [], "notes": []}
    seen: set[str] = set()
    for root in roots:
        rp = Path(root)
        if not rp.exists():
            continue
        paths = sorted(rp.rglob("*")) if rp.is_dir() else [rp]
        for p in paths:
            if not p.is_file() or p.is_symlink():
                continue
            key = str(p.resolve())
            if key in seen:
                continue
            seen.add(key)
            try:
                size = p.stat().st_size
            except OSError:
                continue
            rec: Dict[str, Any] = {"path": str(p.resolve()), "bytes": size}
            img = _probe_image(p)
            if img:
                rec.update(img)
                rec["sha256"] = sha256_file(p)
                rec["pixels"] = img["width"] * img["height"]
                out["images"].append(rec)
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                out["notes"].append(f"unreadable or binary, skipped: {p}")
                continue
            if p.suffix.lower() in VECTOR_SUFFIXES or text.lstrip()[:200].find("<svg") >= 0:
                rec["sha256"] = sha256_file(p)
                out["vectors"].append(rec)
                continue
            stripped = text.lstrip()
            if stripped[:1] in "{[":
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    data = None
                if data is not None:
                    rec["data"] = data
                    out["json"].append(rec)
                    if isinstance(data, dict):
                        keys = set(data.keys())
                        if "output_contract" in keys or "case_id" in keys:
                            if out["case"] is None or "output_contract" in keys:
                                out["case"] = data
                                out["case_path"] = rec["path"]
                        elif keys & _VERSION_KEYS:
                            out["versions"] = data
                            out["versions_path"] = rec["path"]
                        elif keys & _SCOPE_KEYS:
                            out["scope"] = data
                    continue
            rec["text"] = text
            out["text"].append(rec)
            if any(h in text for h in _TASK_HINTS) or p.suffix.lower() in {".md", ".txt"}:
                out["task_text"].append(rec)
    return out


def declared_shas(disc: Dict[str, Any]) -> Dict[str, str]:
    """sha256 -> declaring source, harvested from case.json and versions.json."""
    found: Dict[str, str] = {}
    case = disc.get("case") or {}
    for f in case.get("input_files") or []:
        if isinstance(f, dict) and f.get("sha256"):
            found[str(f["sha256"]).lower()] = f"case.input_files:{f.get('path', '?')}"

    def walk(node: Any, trail: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", v):
                    found.setdefault(v.lower(), f"{trail}.{k}")
                else:
                    walk(v, f"{trail}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{trail}[{i}]")

    if disc.get("versions"):
        walk(disc["versions"], "versions")
    return found


# --------------------------------------------------------------------------
# region specs -> masks
# --------------------------------------------------------------------------

def _to_px(value: float, extent: int, units: str) -> int:
    if units == "frac":
        return int(round(float(value) * extent))
    return int(round(float(value)))


def _norm_bbox(coords: Sequence[float], size: Tuple[int, int], units: str,
               label: str) -> Tuple[int, int, int, int]:
    if len(coords) != 4:
        raise PlanError(
            f"region '{label}': bbox needs exactly 4 numbers [x0,y0,x1,y1]; got {len(coords)}."
        )
    w, h = size
    x0 = _to_px(coords[0], w, units)
    y0 = _to_px(coords[1], h, units)
    x1 = _to_px(coords[2], w, units)
    y1 = _to_px(coords[3], h, units)
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(w, x1), min(h, y1)
    if cx1 - cx0 < 1 or cy1 - cy0 < 1:
        raise PlanError(
            f"region '{label}': bbox [{x0},{y0},{x1},{y1}] is empty after clipping to the "
            f"{w}x{h} canvas. Re-read the region description and give pixel coordinates "
            f"inside the canvas, or set \"units\":\"frac\" and use 0..1 values."
        )
    if (cx0, cy0, cx1, cy1) != (x0, y0, x1, y1):
        raise PlanError(
            f"region '{label}': bbox [{x0},{y0},{x1},{y1}] falls partly outside the {w}x{h} "
            f"canvas. Clamp it yourself to [{cx0},{cy0},{cx1},{cy1}] if that is what you meant, "
            f"so the record says what was actually edited."
        )
    return x0, y0, x1, y1


def build_mask(shapes: Iterable[Dict[str, Any]], size: Tuple[int, int],
               label: str = "region") -> Any:
    """Rasterise a list of region shapes into a boolean mask of `size`."""
    Image, np = require_imaging()
    from PIL import ImageDraw  # noqa: PLC0415

    w, h = size
    canvas = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(canvas)
    drew = False
    for i, shape in enumerate(shapes or []):
        if not isinstance(shape, dict):
            raise PlanError(f"region '{label}'[{i}]: each entry must be an object with a \"kind\".")
        kind = str(shape.get("kind", "bbox")).lower()
        units = str(shape.get("units", "px")).lower()
        tag = f"{label}[{i}]"
        if kind in ("bbox", "rect", "rectangle"):
            x0, y0, x1, y1 = _norm_bbox(shape.get("coords", []), (w, h), units, tag)
            draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=255)
            drew = True
        elif kind in ("polygon", "poly"):
            pts = shape.get("points") or []
            if len(pts) < 3:
                raise PlanError(f"region '{tag}': polygon needs at least 3 points.")
            flat = [(_to_px(p[0], w, units), _to_px(p[1], h, units)) for p in pts]
            draw.polygon(flat, fill=255)
            drew = True
        elif kind in ("ellipse", "circle"):
            x0, y0, x1, y1 = _norm_bbox(shape.get("coords", []), (w, h), units, tag)
            draw.ellipse([x0, y0, x1 - 1, y1 - 1], fill=255)
            drew = True
        elif kind in ("mask_file", "mask"):
            mp = shape.get("path")
            if not mp or not Path(mp).is_file():
                raise PlanError(f"region '{tag}': mask_file path {mp!r} does not exist.")
            with Image.open(mp) as m:
                m = m.convert("L")
                if m.size != (w, h):
                    m = m.resize((w, h), Image.NEAREST)
                arr = np.array(m) > 127
            canvas = Image.fromarray(
                ((np.array(canvas) > 127) | arr).astype("uint8") * 255, "L")
            draw = ImageDraw.Draw(canvas)
            drew = True
        elif kind == "whole_canvas":
            draw.rectangle([0, 0, w - 1, h - 1], fill=255)
            drew = True
        else:
            raise PlanError(
                f"region '{tag}': unknown kind {kind!r}. Use one of: bbox, polygon, "
                "ellipse, mask_file, whole_canvas."
            )
    if not drew:
        return np.zeros((h, w), dtype=bool)
    return np.array(canvas) > 127


def effective_mask(target: Any, protect: Any) -> Any:
    """Pixels the model is allowed to change: inside target, outside protect."""
    return target & ~protect


def mask_bbox(mask: Any) -> Optional[Tuple[int, int, int, int]]:
    _, np = require_imaging()
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


# --------------------------------------------------------------------------
# generative region round-trip
# --------------------------------------------------------------------------

def crop_for_model(base_path: os.PathLike | str, mask: Any, margin: int) -> Tuple[Any, Tuple[int, int, int, int]]:
    """Crop the editable region with surrounding context for the image model."""
    Image, _np = require_imaging()
    bb = mask_bbox(mask)
    if bb is None:
        raise PlanError(
            "The editable mask is empty (target minus protect left nothing). "
            "Either the target region is wrong or a protect region covers all of it. "
            "Fix the coordinates in editplan.json."
        )
    with Image.open(base_path) as im:
        im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
        w, h = im.size
        x0 = max(0, bb[0] - margin)
        y0 = max(0, bb[1] - margin)
        x1 = min(w, bb[2] + margin)
        y1 = min(h, bb[3] + margin)
        return im.crop((x0, y0, x1, y1)), (x0, y0, x1, y1)


def feather_alpha(mask: Any, feather_px: int) -> Any:
    """Alpha in [0,1], smooth inside the mask and exactly 0 outside it.

    Blurring the mask then multiplying by the strict mask keeps every pixel
    outside the mask at exactly zero, so the protection guarantee survives the
    cosmetic blend that makes the seam invisible.
    """
    Image, np = require_imaging()
    if feather_px <= 0:
        return mask.astype("float32")
    from PIL import ImageFilter  # noqa: PLC0415

    m = Image.fromarray(mask.astype("uint8") * 255, "L")
    blurred = np.asarray(m.filter(ImageFilter.GaussianBlur(float(feather_px))),
                         dtype="float32") / 255.0
    return blurred * mask.astype("float32")


def composite(base_path: os.PathLike | str, generated_path: os.PathLike | str,
              mask: Any, crop_box: Optional[Tuple[int, int, int, int]],
              feather_px: int, out_path: os.PathLike | str) -> Dict[str, Any]:
    """Paste the model's pixels into the editable mask only.

    `crop_box` is the region the model was given. When it is None the model
    returned a full frame and we take its pixels at full-frame coordinates;
    either way only mask pixels move, so everything else stays byte-identical.
    """
    Image, np = require_imaging()
    with Image.open(base_path) as b:
        base = b.convert("RGB")
    bw, bh = base.size
    with Image.open(generated_path) as g:
        gen = g.convert("RGB")
    resized_note = None
    if crop_box is None:
        if gen.size != (bw, bh):
            resized_note = f"generated full frame {gen.size[0]}x{gen.size[1]} resized to {bw}x{bh}"
            gen = gen.resize((bw, bh), Image.LANCZOS)
        gen_full = gen
    else:
        cx0, cy0, cx1, cy1 = crop_box
        want = (cx1 - cx0, cy1 - cy0)
        if gen.size != want:
            resized_note = (f"generated region {gen.size[0]}x{gen.size[1]} resized to "
                            f"{want[0]}x{want[1]} to realign with the crop box")
            gen = gen.resize(want, Image.LANCZOS)
        gen_full = Image.new("RGB", (bw, bh), (0, 0, 0))
        gen_full.paste(base, (0, 0))
        gen_full.paste(gen, (cx0, cy0))

    a = feather_alpha(mask, feather_px)[:, :, None]
    base_a = np.asarray(base, dtype="float32")
    gen_a = np.asarray(gen_full, dtype="float32")
    merged = base_a * (1.0 - a) + gen_a * a
    # Snap untouched pixels back to the exact base bytes: float round-trips can
    # perturb a value by 1 LSB and that would be a real protection violation.
    out = np.rint(merged).astype("uint8")
    keep = ~(a[:, :, 0] > 0.0)
    out[keep] = np.asarray(base, dtype="uint8")[keep]
    Image.fromarray(out, "RGB").save(out_path, format="PNG", optimize=True)
    return {
        "canvas": [bw, bh],
        "crop_box": list(crop_box) if crop_box else None,
        "feather_px": feather_px,
        "editable_px": int(mask.sum()),
        "resize_note": resized_note,
    }


# --------------------------------------------------------------------------
# measurement primitives used by verify.py
# --------------------------------------------------------------------------

def changed_mask(base_path: os.PathLike | str, out_path: os.PathLike | str,
                 tolerance: int = 0) -> Tuple[Any, Tuple[int, int], Tuple[int, int]]:
    """Per-pixel "this pixel differs" mask between two images."""
    Image, np = require_imaging()
    with Image.open(base_path) as b:
        bsize = b.size
        base = np.asarray(b.convert("RGB"), dtype="int16")
    with Image.open(out_path) as o:
        osize = o.size
        out = np.asarray(o.convert("RGB"), dtype="int16")
    if base.shape != out.shape:
        return None, bsize, osize
    diff = np.abs(out - base).max(axis=2)
    return diff > int(tolerance), bsize, osize


def before_after(base_path: os.PathLike | str, out_path: os.PathLike | str,
                 mask: Any, dest: os.PathLike | str,
                 labels: Tuple[str, str] = ("BEFORE (base version)", "AFTER (this round)")) -> Dict[str, Any]:
    """Side-by-side contrast sheet with the edited region outlined."""
    Image, np = require_imaging()
    from PIL import ImageDraw  # noqa: PLC0415

    with Image.open(base_path) as b:
        before = b.convert("RGB")
    with Image.open(out_path) as o:
        after = o.convert("RGB")
    if after.size != before.size:
        after = after.resize(before.size, Image.LANCZOS)
    w, h = before.size
    bar = max(18, min(64, h // 24))
    gap = max(8, w // 100)
    sheet = Image.new("RGB", (w * 2 + gap, h + bar), (255, 255, 255))
    sheet.paste(before, (0, bar))
    sheet.paste(after, (w + gap, bar))
    draw = ImageDraw.Draw(sheet)
    draw.text((4, 3), labels[0], fill=(0, 0, 0))
    draw.text((w + gap + 4, 3), labels[1], fill=(0, 0, 0))
    bb = mask_bbox(mask) if mask is not None else None
    if bb:
        lw = max(2, min(w, h) // 400)
        for ox in (0, w + gap):
            draw.rectangle([bb[0] + ox, bb[1] + bar, bb[2] + ox, bb[3] + bar],
                           outline=(220, 30, 30), width=lw)
    sheet.save(dest, format="PNG", optimize=True)
    return {"path": str(Path(dest).resolve()), "size": list(sheet.size),
            "outlined_bbox": list(bb) if bb else None}


def svg_report(path: os.PathLike | str, area_frac_limit: float) -> Dict[str, Any]:
    """Parse an SVG deliverable and look for a smuggled raster layer."""
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    text = Path(path).read_text(encoding="utf-8", errors="replace")
    rep: Dict[str, Any] = {"parsed": False, "embedded_images": 0,
                           "embedded_data_uris": 0, "root_tag": None,
                           "suspect_full_canvas_raster": False}
    try:
        root = ET.fromstring(text)
        rep["parsed"] = True
        rep["root_tag"] = root.tag.rsplit("}", 1)[-1]
    except ET.ParseError as exc:
        rep["parse_error"] = str(exc)
        return rep
    images = [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "image"]
    rep["embedded_images"] = len(images)
    rep["embedded_data_uris"] = sum(
        1 for el in images
        for v in el.attrib.values()
        if isinstance(v, str) and v.strip().startswith("data:image")
    )
    root_w = _svg_len(root.get("width"))
    root_h = _svg_len(root.get("height"))
    if root_w and root_h:
        for el in images:
            iw, ih = _svg_len(el.get("width")), _svg_len(el.get("height"))
            if iw and ih and (iw * ih) / (root_w * root_h) >= float(area_frac_limit):
                rep["suspect_full_canvas_raster"] = True
    elif images:
        rep["suspect_full_canvas_raster"] = True
    return rep


def _svg_len(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    m = re.match(r"\s*([0-9.]+)", value)
    return float(m.group(1)) if m else None


# --------------------------------------------------------------------------
# verdict object: must-fix vs must-disclose
# --------------------------------------------------------------------------

class Verdict:
    """Two separate lists, by design.

    `must_fix` blocks the deliverable and every message is an instruction the
    model can act on. `must_disclose` never blocks; it is copied verbatim into
    result.json's `uncertainty` so an honest caveat reaches the reviewer
    instead of a silent pass. `all_pass` is decided by `must_fix` alone, so a
    report can never contradict the status it ships with.
    """

    def __init__(self) -> None:
        self.checks: Dict[str, Dict[str, Any]] = {}
        self.must_fix: List[Dict[str, str]] = []
        self.must_disclose: List[Dict[str, str]] = []

    def record(self, name: str, status: str, metrics: Optional[Dict[str, Any]] = None,
               message: str = "") -> None:
        if status not in ("pass", "fail", "warn", "skipped"):
            raise ValueError(f"bad check status {status!r}")
        self.checks[name] = {"status": status, "metrics": metrics or {},
                             "message": message}
        if status == "fail":
            self.must_fix.append({"check": name, "instruction": message})
        elif status == "warn":
            self.must_disclose.append({"check": name, "note": message})

    CORE_CHECKS = ("pixel_guard", "target_changed", "inheritance", "figure_valid")

    @property
    def all_pass(self) -> bool:
        """Decided by must_fix alone, so a report can never contradict a status."""
        return not self.must_fix

    @property
    def unmeasured(self) -> List[str]:
        """Core invariants that could not be measured. Never counted as passes."""
        return [k for k in self.CORE_CHECKS
                if self.checks.get(k, {}).get("status") == "skipped"]

    @property
    def verified(self) -> bool:
        """True only when every core invariant was actually measured and held."""
        return self.all_pass and not self.unmeasured

    def as_dict(self) -> Dict[str, Any]:
        return {
            "schema": "local-figure-edit-verdict/v1",
            "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
            "all_pass": self.all_pass,
            "verified": self.verified,
            "unmeasured": self.unmeasured,
            "checks": self.checks,
            "must_fix": self.must_fix,
            "must_disclose": self.must_disclose,
            "deps": dep_report(),
        }
