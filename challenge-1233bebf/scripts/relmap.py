#!/usr/bin/env python3
"""Shared library for relation-diagram arrow correction and layout reflow.

Nothing here prints or exits; the four CLI scripts do that. Three groups:

  discovery   find and classify the case inputs by CONTENT, not by filename,
              and resolve the output / work directories.
  relations   parse the case's authoritative relation list out of whatever
              shape it arrives in, and parse the model's layout.json.
  geometry    exact box / segment arithmetic for the legibility invariants,
              plus the optional pixel probes that tie layout.json to the
              figure that was actually produced.

Pillow and numpy are probed with importlib.util.find_spec and are optional.
Without them every pixel-level check records `skipped` -- never `pass`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SKILL_NAME = "relation-diagram-reflow-guard"
SKILL_VERSION = "1.0.0"

# Default output contract, used only when /input/case.json is absent or
# unparseable. Taken from the published case G02-R01 and disclosed as a
# fallback whenever it is used.
DEFAULT_CONTRACT: Dict[str, Dict[str, Any]] = {
    "figure": {"type": "path", "required": True, "value": "figure.png"},
    "changes": {"type": "path", "required": True, "value": "changes.md"},
}

# Cap on how many directory entries one input root is classified from, so a
# bare `--input .` on a large tree cannot stall the run.
_MAX_SCAN = 2000

RASTER_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
VECTOR_SUFFIXES = {".svg"}

DEFAULT_RULES: Dict[str, Any] = {
    "target_aspect_tolerance": 0.06,
    "min_canvas_margin_px": 16,
    "min_font_px": 11,
    "min_node_gap_px": 8,
    "box_overlap_tolerance_px": 1.0,
    "edge_through_node_min_chord_px": 2.0,
    "edge_node_clearance_px": 4.0,
    "label_edge_min_overlap_px": 2.0,
    "empty_box_ink_frac": 0.001,
    "background_tolerance": 14,
    "svg_embedded_raster_area_frac": 0.5,
    "max_repair_rounds": 3,
    "cli_candidates": [],
    "endpoint_env_vars": ["IMAGE_MODEL_ENDPOINT", "IMAGE_EDIT_ENDPOINT", "IMAGE_API_BASE"],
    "key_env_vars": ["IMAGE_MODEL_API_KEY", "IMAGE_API_KEY"],
    "model_env_vars": ["IMAGE_MODEL", "IMAGE_MODEL_NAME"],
}


# --------------------------------------------------------------------------
# dependencies
# --------------------------------------------------------------------------

def have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def dep_report() -> Dict[str, bool]:
    return {"PIL": have("PIL"), "numpy": have("numpy"), "yaml": have("yaml")}


class DepMissing(RuntimeError):
    pass


def require_imaging() -> Tuple[Any, Any]:
    missing = [m for m in ("PIL", "numpy") if not have(m)]
    if missing:
        raise DepMissing(
            "pixel probes need " + " and ".join(missing)
            + "; the affected checks are recorded as skipped, not as pass")
    from PIL import Image  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    return Image, np


class PlanError(ValueError):
    """A layout.json or relation list that cannot be used as given."""


# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------

def sha256_file(path: os.PathLike | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: os.PathLike | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: os.PathLike | str, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def skill_dir() -> Path:
    env = os.environ.get("SKILL_DIR")
    if env and Path(env).is_dir():
        return Path(env).resolve()
    return Path(__file__).resolve().parent.parent


def load_rules(explicit: Optional[str] = None) -> Dict[str, Any]:
    """Rules from YAML when available, else the built-in defaults.

    Reports how it got them under the reserved key `_source` so callers can
    disclose a fallback instead of silently using different thresholds.
    """
    out = dict(DEFAULT_RULES)
    out["_source"] = "built-in defaults"
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(skill_dir() / "rules" / "layout_rules.yaml")
    for cand in candidates:
        if not cand.is_file():
            continue
        text = cand.read_text(encoding="utf-8")
        data: Optional[Dict[str, Any]] = None
        if have("yaml"):
            import yaml  # noqa: PLC0415
            try:
                loaded = yaml.safe_load(text)
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:  # noqa: BLE001 -- malformed rules must not kill a run
                data = None
        if data is None:
            data = _mini_yaml(text)
        if data:
            out.update(data)
            out["_source"] = str(cand)
        return out
    return out


def _mini_yaml(text: str) -> Dict[str, Any]:
    """Enough YAML for this one flat file, for an env with no PyYAML.

    Handles `key: scalar`, `key:` followed by `  - item`, and `key: []`.
    """
    data: Dict[str, Any] = {}
    cur: Optional[str] = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip() if not raw.strip().startswith("#") else ""
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and line.strip().startswith("-"):
            if cur is None:
                continue
            item = line.strip()[1:].strip().strip("\"'")
            if isinstance(data.get(cur), list):
                data[cur].append(item)
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        cur = key.strip()
        val = val.strip()
        if val in ("", "[]"):
            data[cur] = []
            continue
        val = val.strip("\"'")
        try:
            data[cur] = int(val)
        except ValueError:
            try:
                data[cur] = float(val)
            except ValueError:
                data[cur] = {"true": True, "false": False}.get(val.lower(), val)
    return data


def resolve_output_dir(case: Optional[Dict[str, Any]] = None) -> Path:
    """OUTPUT_DIR -> case.json:output_root -> /app/output -> ./output.

    Always returns an absolute path to a directory that exists and is
    writable, so result.json has somewhere to land on every branch.
    """
    cands: List[Path] = []
    env = os.environ.get("OUTPUT_DIR")
    if env:
        cands.append(Path(env))
    if case:
        root = case.get("output_root")
        if isinstance(root, str) and root:
            cands.append(Path(root))
    cands.append(Path("/app/output"))
    cands.append(Path.cwd() / "output")
    for c in cands:
        try:
            c.mkdir(parents=True, exist_ok=True)
            probe = c / ".writable"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return c.resolve()
        except Exception:  # noqa: BLE001 -- try the next candidate
            continue
    fallback = Path.cwd() / "output"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback.resolve()


def resolve_work_dir() -> Path:
    for cand in (os.environ.get("WORK_DIR"), "/app/work", None):
        p = Path(cand) if cand else (Path.cwd() / "work")
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".writable"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return p.resolve()
        except Exception:  # noqa: BLE001
            continue
    p = Path.cwd() / "work"
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


# --------------------------------------------------------------------------
# discovery -- by content, not by filename
# --------------------------------------------------------------------------

_RELATION_KEYS = {"relations", "relationships", "edges", "links", "arrows", "connections",
                  "关系", "连线", "正确关系", "关系清单", "箭头", "edge_list", "relation_list"}
_NODE_KEYS = {"nodes", "node_list", "entities", "objects", "items", "boxes",
              "节点", "节点清单", "对象", "元素"}
_SCOPE_KEYS = {"capability_scope", "capabilities", "allowed", "allowed_changes",
               "scope", "permitted", "可修改", "修改范围", "允许修改"}
_LAYOUT_KEYS = {"target_layout", "layout", "orientation", "canvas", "版面", "目标版面",
                "aspect_ratio", "page", "format"}


def _probe_raster(path: Path) -> Optional[Dict[str, Any]]:
    if not have("PIL"):
        return None
    from PIL import Image  # noqa: PLC0415
    try:
        with Image.open(path) as im:
            return {"width": im.width, "height": im.height, "format": im.format,
                    "mode": im.mode}
    except Exception:  # noqa: BLE001 -- not an image we can read
        return None


def classify_json(obj: Any) -> List[str]:
    """What roles a parsed JSON document plausibly plays in this task."""
    roles: List[str] = []
    if not isinstance(obj, dict):
        if isinstance(obj, list) and obj and isinstance(obj[0], (dict, str)):
            roles.append("relations")
        return roles
    keys = set(obj.keys())
    lower = {str(k).lower() for k in keys}
    if "output_contract" in lower or "case_id" in lower and "input_files" in lower:
        roles.append("case")
    if lower & {k.lower() for k in _RELATION_KEYS}:
        roles.append("relations")
    if lower & {k.lower() for k in _NODE_KEYS}:
        roles.append("nodes")
    if lower & {k.lower() for k in _SCOPE_KEYS}:
        roles.append("scope")
    if lower & {k.lower() for k in _LAYOUT_KEYS}:
        roles.append("layout_target")
    if "nodes" in lower and ("edges" in lower or "arrows" in lower) and "canvas" in lower:
        roles.append("layout_emitted")
    return roles


def discover_inputs(roots: Sequence[os.PathLike | str]) -> Dict[str, Any]:
    """Walk the given roots and classify everything found.

    Returns images, json documents with their roles, text documents, and the
    best-guess picks for the four things this task needs: the original figure,
    the relation list, the capability scope and the case file.
    """
    found: Dict[str, Any] = {
        "roots": [str(r) for r in roots],
        "images": [], "vectors": [], "json": [], "text": [], "other": [],
        "picks": {}, "notes": [],
    }
    seen: set = set()
    for root in roots:
        rp = Path(root)
        if not rp.exists():
            found["notes"].append(f"input root {rp} does not exist")
            continue
        paths = sorted(rp.rglob("*")) if rp.is_dir() else [rp]
        if len(paths) > _MAX_SCAN:
            found["notes"].append(
                f"{rp} holds {len(paths)} entries; only the first {_MAX_SCAN} were "
                f"classified. Point --input at the case's input directory instead of a "
                f"whole tree.")
            paths = paths[:_MAX_SCAN]
        for p in paths:
            if p.is_symlink() or not p.is_file():
                continue
            try:
                key = p.resolve()
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            rec: Dict[str, Any] = {"path": str(p.resolve()), "bytes": p.stat().st_size}
            try:
                rec["sha256"] = sha256_file(p)
            except OSError:
                rec["sha256"] = None
            suf = p.suffix.lower()
            probe = _probe_raster(p) if suf in RASTER_SUFFIXES else None
            if probe:
                rec.update(probe)
                rec["aspect"] = round(probe["width"] / probe["height"], 4) if probe["height"] else None
                rec["orientation"] = orientation_of(probe["width"], probe["height"])
                found["images"].append(rec)
                continue
            if suf in RASTER_SUFFIXES:
                rec["note"] = "raster extension but could not be opened (Pillow absent or file corrupt)"
                found["images"].append(rec)
                continue
            if suf in VECTOR_SUFFIXES:
                found["vectors"].append(rec)
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                found["other"].append(rec)
                continue
            if suf == ".json" or text.lstrip()[:1] in "{[":
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError as exc:
                    rec["parse_error"] = str(exc)
                    found["text"].append(rec)
                    continue
                rec["roles"] = classify_json(obj)
                rec["doc"] = obj
                found["json"].append(rec)
                continue
            rec["chars"] = len(text)
            rec["head"] = text[:400]
            found["text"].append(rec)

    def first_with_role(role: str) -> Optional[Dict[str, Any]]:
        for rec in found["json"]:
            if role in (rec.get("roles") or []):
                return rec
        return None

    case = first_with_role("case")
    if case:
        found["picks"]["case"] = case["path"]
    rel = first_with_role("relations") or first_with_role("nodes")
    if rel:
        found["picks"]["relations"] = rel["path"]
    scope = first_with_role("scope")
    if scope:
        found["picks"]["capability_scope"] = scope["path"]
    # Relations may be stated only in prose. Record that so prepare.py can say
    # so rather than silently finding nothing.
    if not rel:
        for rec in found["text"]:
            if any(tok in (rec.get("head") or "") for tok in ("->", "→", "箭头", "关系")):
                found["picks"]["relations_prose"] = rec["path"]
                break
    readable = [r for r in found["images"] if r.get("width")]
    if readable:
        # The original diagram is the largest readable raster under the input
        # roots. In this case family there is exactly one.
        best = max(readable, key=lambda r: r["width"] * r["height"])
        found["picks"]["original"] = best["path"]
        found["picks"]["original_size"] = [best["width"], best["height"]]
        found["picks"]["original_confidence"] = (
            "only-image-present" if len(readable) == 1 else "largest-image-guess")
    elif found["images"]:
        found["picks"]["original"] = found["images"][0]["path"]
        found["picks"]["original_confidence"] = "unreadable-image-only"
    return found


def orientation_of(width: float, height: float) -> str:
    if not height:
        return "unknown"
    ratio = width / height
    if ratio > 1.05:
        return "landscape"
    if ratio < 0.95:
        return "portrait"
    return "square"


# --------------------------------------------------------------------------
# relations -- parsing the authoritative list
# --------------------------------------------------------------------------

_FROM_KEYS = ("from", "source", "src", "start", "tail", "subject", "cause", "u", "a",
              "起点", "源", "来源", "起始", "主体")
_TO_KEYS = ("to", "target", "dst", "dest", "end", "head", "object", "effect_on", "v", "b",
            "终点", "目标", "指向", "受体", "客体")
_TYPE_KEYS = ("type", "kind", "arrow", "arrow_type", "arrowhead", "relation", "relation_type",
              "effect", "sign", "semantics", "meaning", "作用", "含义", "类型", "箭头类型")
_LABEL_KEYS = ("label", "text", "name", "title", "caption", "标签", "文字", "名称")
_BIDI_KEYS = ("bidirectional", "bidi", "both", "mutual", "undirected", "双向", "互相")

_ARROW_RE = re.compile(
    r"^\s*(?P<a>.+?)\s*(?P<op><->|<-->|<=>|->|-->|=>|→|⇒|⟶|←|<-|<--|⟷|↔)\s*(?P<b>.+?)\s*$")

_TYPE_SYNONYM = {
    "activation": "activation", "activate": "activation", "activates": "activation",
    "promote": "activation", "promotes": "activation", "positive": "activation",
    "stimulate": "activation", "up": "activation", "+": "activation",
    "激活": "activation", "promotion": "activation", "促进": "activation",
    "上调": "activation", "正向": "activation",
    "inhibition": "inhibition", "inhibit": "inhibition", "inhibits": "inhibition",
    "repress": "inhibition", "represses": "inhibition", "negative": "inhibition",
    "suppress": "inhibition", "block": "inhibition", "down": "inhibition", "-": "inhibition",
    "抑制": "inhibition", "下调": "inhibition", "阻断": "inhibition", "负向": "inhibition",
    "conversion": "conversion", "convert": "conversion", "转化": "conversion",
    "transform": "conversion", "flow": "flow", "流向": "flow",
    "binding": "binding", "bind": "binding", "结合": "binding",
    "transport": "transport", "运输": "transport", "转运": "transport",
    "association": "association", "关联": "association",
}


def norm_name(value: Any) -> str:
    """Comparison key for a node name.

    NFKC, collapse whitespace, strip surrounding punctuation, casefold. Keeps
    CJK intact. Two names that differ only in these ways are the same node --
    which is the behaviour we want, because the model retypes names when it
    writes layout.json.
    """
    text = unicodedata.normalize("NFKC", str(value)).strip()
    text = re.sub(r"\s+", " ", text)
    text = text.strip(" \t\r\n:：,，.。;；\"'“”‘’()（）[]【】")
    return text.casefold()


def norm_type(value: Any) -> Optional[str]:
    if value is None:
        return None
    raw = unicodedata.normalize("NFKC", str(value)).strip()
    if not raw:
        return None
    key = raw.casefold()
    if key in _TYPE_SYNONYM:
        return _TYPE_SYNONYM[key]
    for token, canon in _TYPE_SYNONYM.items():
        if token and token in key:
            return canon
    return key  # unknown vocabulary: compared literally, never silently dropped


def _pick(d: Dict[str, Any], keys: Sequence[str]) -> Optional[Any]:
    low = {str(k).casefold(): v for k, v in d.items()}
    for k in keys:
        if k.casefold() in low:
            val = low[k.casefold()]
            if val not in (None, ""):
                return val
    return None


def _edge_from_string(text: str) -> List[Dict[str, Any]]:
    """`A -> B`, `A <-> B`, `A → B (抑制)`, `B <- A` into edge dicts."""
    body = unicodedata.normalize("NFKC", text).strip()
    etype: Optional[str] = None
    m_type = re.search(r"[（(]\s*([^（）()]+?)\s*[)）]\s*$", body)
    if m_type:
        etype = m_type.group(1)
        body = body[: m_type.start()].strip()
    m = _ARROW_RE.match(body)
    if not m:
        return []
    a, op, b = m.group("a").strip(), m.group("op"), m.group("b").strip()
    if op in ("<-", "<--", "←"):
        a, b = b, a
        op = "->"
    bidi = op in ("<->", "<-->", "<=>", "⟷", "↔")
    label = None
    for sep in ("|", "："):
        if sep in b:
            b, label = [x.strip() for x in b.split(sep, 1)]
            break
    edge = {"from": a, "to": b, "type": etype, "label": label, "bidirectional": bidi}
    return [edge]


def _walk_for_lists(obj: Any, keyset: set, depth: int = 0) -> List[Any]:
    """Collect every list sitting under any key in keyset, at any depth."""
    out: List[Any] = []
    if depth > 6:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).casefold() in {x.casefold() for x in keyset} and isinstance(v, list):
                out.extend(v)
            else:
                out.extend(_walk_for_lists(v, keyset, depth + 1))
    elif isinstance(obj, list):
        for item in obj:
            out.extend(_walk_for_lists(item, keyset, depth + 1))
    return out


def parse_relation_spec(obj: Any) -> Dict[str, Any]:
    """The case's authoritative node + relation list, from any plausible shape.

    Returns {"nodes": [...display names...], "edges": [edge, ...],
             "target_layout": {...}, "warnings": [...]}
    where edge = {"from","to","type","label","bidirectional"} with display
    names, plus "key" = (norm_from, norm_to).
    """
    warnings: List[str] = []
    raw_edges: List[Any] = []
    raw_nodes: List[Any] = []

    if isinstance(obj, list):
        raw_edges = list(obj)
    elif isinstance(obj, dict):
        raw_edges = _walk_for_lists(obj, _RELATION_KEYS)
        raw_nodes = _walk_for_lists(obj, _NODE_KEYS)
        if not raw_edges:
            # Some inputs put the adjacency directly under node records.
            for rec in raw_nodes:
                if isinstance(rec, dict):
                    name = _pick(rec, _LABEL_KEYS) or _pick(rec, ("id",))
                    for key in ("targets", "to", "children", "outgoing", "指向"):
                        vals = rec.get(key)
                        if isinstance(vals, list) and name:
                            raw_edges += [{"from": name, "to": v} for v in vals]
    else:
        warnings.append("relation document is neither an object nor a list")

    edges: List[Dict[str, Any]] = []
    for item in raw_edges:
        if isinstance(item, str):
            parsed = _edge_from_string(item)
            if not parsed:
                warnings.append(f"could not read a direction out of {item!r}")
            edges.extend(parsed)
        elif isinstance(item, dict):
            a = _pick(item, _FROM_KEYS)
            b = _pick(item, _TO_KEYS)
            if a is None or b is None:
                text = _pick(item, ("relation", "text", "expr", "edge", "描述"))
                if isinstance(text, str):
                    parsed = _edge_from_string(text)
                    if parsed:
                        for p in parsed:
                            p["type"] = p.get("type") or _pick(item, _TYPE_KEYS)
                            p["label"] = p.get("label") or _pick(item, _LABEL_KEYS)
                        edges.extend(parsed)
                        continue
                warnings.append(f"relation entry without a usable from/to pair: {item!r}")
                continue
            bidi_raw = _pick(item, _BIDI_KEYS)
            bidi = bool(bidi_raw) and str(bidi_raw).casefold() not in ("false", "0", "no", "否")
            edges.append({"from": a, "to": b,
                          "type": _pick(item, _TYPE_KEYS),
                          "label": _pick(item, _LABEL_KEYS),
                          "bidirectional": bidi})
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            edges.append({"from": item[0], "to": item[1],
                          "type": item[2] if len(item) > 2 else None,
                          "label": None, "bidirectional": False})
        else:
            warnings.append(f"unreadable relation entry of type {type(item).__name__}")

    nodes: List[str] = []
    for item in raw_nodes:
        if isinstance(item, str):
            nodes.append(item)
        elif isinstance(item, dict):
            name = _pick(item, _LABEL_KEYS) or _pick(item, ("id", "node", "key"))
            if name is not None:
                nodes.append(str(name))
    # Any endpoint is a node whether or not the node list mentioned it.
    for e in edges:
        for side in ("from", "to"):
            nodes.append(str(e[side]))

    seen: Dict[str, str] = {}
    for n in nodes:
        k = norm_name(n)
        if k and k not in seen:
            seen[k] = str(n).strip()

    for e in edges:
        e["from"] = str(e["from"]).strip()
        e["to"] = str(e["to"]).strip()
        # Keep the case's own wording for display, and a canonical form for
        # comparison: "promotes" and "激活" must compare equal, but the change
        # record should quote the word the input actually used.
        e["type_raw"] = (str(e["type"]).strip() if e.get("type") not in (None, "") else None)
        e["type"] = norm_type(e.get("type"))
        e["key"] = (norm_name(e["from"]), norm_name(e["to"]))
        if e["key"][0] == e["key"][1]:
            warnings.append(f"self-loop in the relation list: {e['from']} -> {e['to']}")

    target = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).casefold() in {x.casefold() for x in _LAYOUT_KEYS}:
                target[str(k)] = v
    return {"nodes": list(seen.values()), "node_keys": list(seen.keys()),
            "edges": edges, "target_layout": target, "warnings": warnings}


# --------------------------------------------------------------------------
# layout.json -- what the model declares about the figure it produced
# --------------------------------------------------------------------------

def parse_layout(obj: Any) -> Dict[str, Any]:
    """Validate and normalise the model's layout.json.

    Raises PlanError on anything that makes the document unusable, with a
    message written as an instruction to the model, not as a stack trace.
    """
    if not isinstance(obj, dict):
        raise PlanError("layout.json must be a JSON object with keys canvas, nodes, edges.")
    canvas = obj.get("canvas")
    if isinstance(canvas, dict):
        cw, ch = canvas.get("width"), canvas.get("height")
    elif isinstance(canvas, (list, tuple)) and len(canvas) == 2:
        cw, ch = canvas
    else:
        raise PlanError(
            'layout.json needs "canvas": {"width": W, "height": H} in pixels, matching '
            "the figure you actually saved.")
    try:
        cw, ch = float(cw), float(ch)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"canvas width/height must be numbers, not {cw!r}/{ch!r}") from exc
    if cw <= 0 or ch <= 0:
        raise PlanError(f"canvas must be positive, got {cw}x{ch}")

    nodes_raw = obj.get("nodes")
    if not isinstance(nodes_raw, list) or not nodes_raw:
        raise PlanError(
            'layout.json needs "nodes": a non-empty list of '
            '{"name": "...", "box": [x0,y0,x1,y1]}. One entry per node in the '
            "case's relation list -- re-laying out a diagram may never drop a node.")
    nodes: List[Dict[str, Any]] = []
    for i, rec in enumerate(nodes_raw):
        if not isinstance(rec, dict):
            raise PlanError(f"nodes[{i}] must be an object, got {type(rec).__name__}")
        name = _pick(rec, _LABEL_KEYS) or _pick(rec, ("id", "node", "key"))
        if name is None:
            raise PlanError(f'nodes[{i}] has no "name"; every node box must carry the '
                            "node's visible name so it can be matched to the relation list")
        box = _box(rec.get("box") or rec.get("bbox") or rec.get("rect"), f"nodes[{i}].box")
        entry = {
            "name": str(name).strip(),
            "key": norm_name(name),
            "box": box,
            "aliases": [norm_name(a) for a in (rec.get("aliases") or []) if str(a).strip()],
            "label_box": _box(rec.get("label_box"), f"nodes[{i}].label_box", optional=True),
            "font_px": _num(rec.get("font_px") or rec.get("font_size")),
            "id": str(rec.get("id") or name).strip(),
        }
        nodes.append(entry)

    edges_raw = obj.get("edges") or obj.get("arrows") or []
    if not isinstance(edges_raw, list):
        raise PlanError('layout.json "edges" must be a list')
    edges: List[Dict[str, Any]] = []
    for i, rec in enumerate(edges_raw):
        if isinstance(rec, str):
            got = _edge_from_string(rec)
            if not got:
                raise PlanError(f'edges[{i}]={rec!r} has no readable direction; write '
                                '{"from": "A", "to": "B"} instead')
            rec = got[0]
        if not isinstance(rec, dict):
            raise PlanError(f"edges[{i}] must be an object or an \"A -> B\" string")
        a, b = _pick(rec, _FROM_KEYS), _pick(rec, _TO_KEYS)
        if a is None or b is None:
            raise PlanError(
                f'edges[{i}] needs "from" and "to" naming the node the arrow TAIL leaves '
                f"and the node the arrow HEAD touches. Direction is carried by this pair.")
        bidi_raw = _pick(rec, _BIDI_KEYS)
        pts = rec.get("points") or rec.get("polyline") or rec.get("path")
        polyline: List[Tuple[float, float]] = []
        if isinstance(pts, list):
            for pt in pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    polyline.append((float(pt[0]), float(pt[1])))
                elif isinstance(pt, dict) and "x" in pt and "y" in pt:
                    polyline.append((float(pt["x"]), float(pt["y"])))
        edges.append({
            "from": str(a).strip(), "to": str(b).strip(),
            "key": (norm_name(a), norm_name(b)),
            "type": norm_type(_pick(rec, _TYPE_KEYS)),
            "label": _pick(rec, _LABEL_KEYS),
            "label_box": _box(rec.get("label_box"), f"edges[{i}].label_box", optional=True),
            "font_px": _num(rec.get("font_px") or rec.get("font_size")),
            "bidirectional": bool(bidi_raw) and str(bidi_raw).casefold()
            not in ("false", "0", "no", "否"),
            "polyline": polyline,
            "index": i,
        })

    extras: List[Dict[str, Any]] = []
    for i, rec in enumerate(obj.get("text_blocks") or obj.get("labels") or []):
        if isinstance(rec, dict):
            extras.append({
                "text": str(_pick(rec, _LABEL_KEYS) or f"text[{i}]"),
                "box": _box(rec.get("box") or rec.get("bbox"), f"text_blocks[{i}].box"),
                "font_px": _num(rec.get("font_px") or rec.get("font_size")),
            })

    return {"canvas": (cw, ch), "nodes": nodes, "edges": edges, "text_blocks": extras,
            "orientation": orientation_of(cw, ch),
            "declared_figure": obj.get("figure") or obj.get("image"),
            "method": obj.get("method"), "raw": obj}


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _box(value: Any, where: str, optional: bool = False) -> Optional[Tuple[float, float, float, float]]:
    if value is None:
        if optional:
            return None
        raise PlanError(f'{where} is required: [x0, y0, x1, y1] in pixels, origin top-left')
    if isinstance(value, dict):
        if {"x0", "y0", "x1", "y1"} <= set(value):
            value = [value["x0"], value["y0"], value["x1"], value["y1"]]
        elif {"x", "y", "w", "h"} <= set(value):
            value = [value["x"], value["y"], value["x"] + value["w"], value["y"] + value["h"]]
        elif {"x", "y", "width", "height"} <= set(value):
            value = [value["x"], value["y"], value["x"] + value["width"],
                     value["y"] + value["height"]]
        else:
            raise PlanError(f"{where} object must have x0/y0/x1/y1 or x/y/w/h")
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise PlanError(f"{where} must be [x0, y0, x1, y1], got {value!r}")
    try:
        x0, y0, x1, y1 = (float(v) for v in value)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"{where} must be four numbers, got {value!r}") from exc
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return (x0, y0, x1, y1)


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------

def overlap_area(a: Sequence[float], b: Sequence[float]) -> float:
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return dx * dy if dx > 0 and dy > 0 else 0.0


def overlap_extent(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float]:
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return (max(dx, 0.0), max(dy, 0.0))


def box_gap(a: Sequence[float], b: Sequence[float]) -> float:
    """Shortest distance between two axis-aligned boxes; 0 if they touch."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def inset(box: Sequence[float], amount: float) -> Tuple[float, float, float, float]:
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    nx0, ny0 = min(x0 + amount, cx), min(y0 + amount, cy)
    nx1, ny1 = max(x1 - amount, cx), max(y1 - amount, cy)
    return (nx0, ny0, nx1, ny1)


def segment_box_chord(p0: Sequence[float], p1: Sequence[float],
                      box: Sequence[float]) -> float:
    """Length of the part of segment p0->p1 that lies inside `box`.

    Liang-Barsky. A segment that only grazes a boundary returns ~0, which is
    what keeps "the arrow leaves the edge of its own node" from being reported
    as "the arrow passes through a node".
    """
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0),
                 (-dy, y0 - box[1]), (dy, box[3] - y0)):
        if p == 0:
            if q < 0:
                return 0.0
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return 0.0
            t0 = max(t0, r)
        else:
            if r < t0:
                return 0.0
            t1 = min(t1, r)
    if t1 <= t0:
        return 0.0
    return math.hypot(dx, dy) * (t1 - t0)


def polyline_box_chord(points: Sequence[Sequence[float]], box: Sequence[float]) -> float:
    total = 0.0
    for i in range(len(points) - 1):
        total += segment_box_chord(points[i], points[i + 1], box)
    return total


def segments_cross(a0: Sequence[float], a1: Sequence[float],
                   b0: Sequence[float], b1: Sequence[float]) -> bool:
    """Proper crossing of two open segments (shared endpoints do not count)."""
    def o(p: Sequence[float], q: Sequence[float], r: Sequence[float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    eps = 1e-9
    d1, d2 = o(a0, a1, b0), o(a0, a1, b1)
    d3, d4 = o(b0, b1, a0), o(b0, b1, a1)
    if abs(d1) < eps or abs(d2) < eps or abs(d3) < eps or abs(d4) < eps:
        return False
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def polylines_cross_count(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> int:
    n = 0
    for i in range(len(a) - 1):
        for j in range(len(b) - 1):
            if segments_cross(a[i], a[i + 1], b[j], b[j + 1]):
                n += 1
    return n


def edge_route(edge: Dict[str, Any]) -> Optional[List[Tuple[float, float]]]:
    """The edge's route, ONLY if layout.json declared one.

    Deliberately does not fall back to a centre-to-centre line. A straight
    line between two node centres runs through whatever sits between them, so
    inferring it would report "the arrow passes through node X" about a figure
    where the arrow is in fact routed around X. Geometry nobody declared is
    unmeasured, and unmeasured is disclosed, not failed.
    """
    pts = edge.get("polyline") or []
    return list(pts) if len(pts) >= 2 else None


# --------------------------------------------------------------------------
# pixel probes -- the only tie between layout.json and the saved figure
# --------------------------------------------------------------------------

def image_size(path: os.PathLike | str) -> Tuple[int, int, str]:
    Image, _np = require_imaging()
    with Image.open(path) as im:
        return im.width, im.height, (im.format or "")


def background_colour(path: os.PathLike | str) -> Tuple[int, int, int]:
    """Modal colour of a 1-px frame around the canvas."""
    Image, np = require_imaging()
    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGB"))
    frame = np.concatenate([arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]], axis=0)
    quant = (frame // 8).astype(np.int32)
    codes = quant[:, 0] * 4096 + quant[:, 1] * 64 + quant[:, 2]
    vals, counts = np.unique(codes, return_counts=True)
    code = int(vals[int(np.argmax(counts))])
    return ((code // 4096) * 8 + 4, ((code // 64) % 64) * 8 + 4, (code % 64) * 8 + 4)


def ink_fraction(path: os.PathLike | str, box: Sequence[float],
                 bg: Tuple[int, int, int], tolerance: int) -> Optional[float]:
    """Fraction of pixels inside `box` that differ from the background.

    None when the box does not intersect the canvas at all.
    """
    Image, np = require_imaging()
    with Image.open(path) as im:
        w, h = im.width, im.height
        x0 = max(0, int(math.floor(box[0])))
        y0 = max(0, int(math.floor(box[1])))
        x1 = min(w, int(math.ceil(box[2])))
        y1 = min(h, int(math.ceil(box[3])))
        if x1 <= x0 or y1 <= y0:
            return None
        crop = np.asarray(im.convert("RGB").crop((x0, y0, x1, y1)), dtype=np.int16)
    diff = np.abs(crop - np.array(bg, dtype=np.int16)).max(axis=2)
    return float((diff > tolerance).mean())


def svg_report(path: os.PathLike | str, area_frac_limit: float) -> Dict[str, Any]:
    """Is this SVG a real vector, or a bitmap in a vector wrapper?"""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    rep: Dict[str, Any] = {"is_svg": "<svg" in text.lower(),
                           "drawing_elements": 0, "embedded_rasters": 0,
                           "raster_is_whole_canvas": False}
    for tag in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse", "text"):
        rep["drawing_elements"] += len(re.findall(rf"<{tag}\b", text, re.I))
    images = re.findall(r"<image\b[^>]*>", text, re.I)
    rep["embedded_rasters"] = len(images)
    m = re.search(r"<svg\b[^>]*>", text, re.I)
    cw = ch = None
    if m:
        head = m.group(0)
        cw = _svg_len(re.search(r'\bwidth\s*=\s*"([^"]+)"', head))
        ch = _svg_len(re.search(r'\bheight\s*=\s*"([^"]+)"', head))
        vb = re.search(r'\bviewBox\s*=\s*"([^"]+)"', head)
        if vb and (cw is None or ch is None):
            parts = vb.group(1).replace(",", " ").split()
            if len(parts) == 4:
                cw, ch = float(parts[2]), float(parts[3])
    rep["canvas"] = [cw, ch]
    if cw and ch:
        for img in images:
            iw = _svg_len(re.search(r'\bwidth\s*=\s*"([^"]+)"', img))
            ih = _svg_len(re.search(r'\bheight\s*=\s*"([^"]+)"', img))
            if iw and ih and (iw * ih) / (cw * ch) >= area_frac_limit:
                rep["raster_is_whole_canvas"] = True
    return rep


def _svg_len(match: Any) -> Optional[float]:
    if not match:
        return None
    raw = re.sub(r"[a-zA-Z%]+$", "", match.group(1).strip())
    try:
        return float(raw)
    except ValueError:
        return None


# --------------------------------------------------------------------------
# verdict record
# --------------------------------------------------------------------------

class Verdict:
    """Ordered record of checks. `skipped` is never counted as a pass.

    `message` is written to be read by the model that has to fix the figure,
    so it says what to change, not what the code observed.
    """

    ORDER = ("relation_fidelity", "node_inventory", "legibility",
             "layout_target", "plan_image_consistency", "figure_valid")

    def __init__(self, context: Optional[Dict[str, Any]] = None) -> None:
        self.checks: Dict[str, Dict[str, Any]] = {}
        self.context: Dict[str, Any] = dict(context or {})

    def record(self, name: str, status: str, detail: Dict[str, Any], message: str) -> None:
        if status not in ("pass", "fail", "warn", "skipped"):
            raise ValueError(f"bad status {status!r}")
        self.checks[name] = {"status": status, "detail": detail, "message": message}

    def _by_status(self, status: str) -> List[str]:
        keys = [k for k in self.ORDER if k in self.checks]
        keys += [k for k in self.checks if k not in self.ORDER]
        return [k for k in keys if self.checks[k]["status"] == status]

    def must_fix(self) -> List[str]:
        return [self.checks[k]["message"] for k in self._by_status("fail")]

    def must_disclose(self) -> List[str]:
        out = [self.checks[k]["message"] for k in self._by_status("warn")]
        out += [f"not measured -- {self.checks[k]['message']}" for k in self._by_status("skipped")]
        return out

    def all_pass(self) -> bool:
        return bool(self.checks) and all(c["status"] == "pass" for c in self.checks.values())

    def status_word(self) -> str:
        if self._by_status("fail"):
            return "partial"
        if self._by_status("skipped") or self._by_status("warn"):
            return "partial"
        return "completed" if self.checks else "blocked"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "skill": SKILL_NAME, "skill_version": SKILL_VERSION,
            "context": self.context,
            "checks": {k: self.checks[k] for k in
                       ([k for k in self.ORDER if k in self.checks]
                        + [k for k in self.checks if k not in self.ORDER])},
            "all_pass": self.all_pass(),
            "verified": self._by_status("pass"),
            "failed": self._by_status("fail"),
            "disclosed": self._by_status("warn"),
            "unmeasured": self._by_status("skipped"),
            "must_fix": self.must_fix(),
            "must_disclose": self.must_disclose(),
            "status_word": self.status_word(),
        }


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)
