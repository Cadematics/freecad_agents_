"""Configurable LLMProvider supporting deterministic mock mode and live LLM providers."""

from __future__ import annotations

import ast
import json
import logging
import math
import os
import re
from typing import Any
from uuid import uuid4

from backend.core.schemas import (
    CamExportSpec,
    MeshSpec,
    PartSpec,
    SimSpec,
    TaskItem,
)
from backend.mcp_bridge.executor import validate_script_safety

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\b(?:Bearer|api[_-]?key)\s*[=:]\s*\S+", flags=re.IGNORECASE),
)

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "single": 1,
    "two": 2,
    "pair": 2,
    "dual": 2,
    "double": 2,
    "three": 3,
    "triple": 3,
    "four": 4,
    "quad": 4,
    "five": 5,
    "six": 6,
    "eight": 8,
    "ten": 10,
    "twelve": 12,
}


def _redact_secrets(text: str) -> str:
    """Remove any accidental API key tokens from log/error strings."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def _coerce_response_text(content: Any) -> str:
    """Normalize LangChain message content (string or structured content blocks) to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
        return "\n".join(parts)
    return str(content)


def _extract_python_block(text: str) -> str:
    """Extract Python code from markdown fences or raw LLM output."""
    fenced = re.findall(
        r"^[ \t]*```([A-Za-z0-9_+-]*)[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$",
        text,
        flags=re.DOTALL | re.MULTILINE,
    )
    if fenced:
        py_blocks = [
            body
            for lang, body in fenced
            if lang.strip().lower() in ("", "python", "python3", "py")
        ]
        candidates = py_blocks or [body for _, body in fenced]
        for block in candidates:
            if re.search(r"\bdef\s+build\s*\(", block):
                return block.strip() + "\n"
        longest = max(candidates, key=len)
        return longest.strip() + "\n"

    stripped = text.strip()
    try:
        ast.parse(stripped)
        return stripped + "\n"
    except SyntaxError:
        lines = stripped.splitlines()
        for idx, line in enumerate(lines):
            if re.match(r"^\s*(?:def\s+build\s*\(|import\s+|from\s+|\"\"\"|''')", line):
                candidate = "\n".join(lines[idx:]).strip()
                return candidate + "\n"
        return stripped + "\n"


def _extract_json_object(text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from fenced or raw LLM output."""
    fenced = re.findall(
        r"^[ \t]*```([A-Za-z0-9_+-]*)[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$",
        text,
        flags=re.DOTALL | re.MULTILINE,
    )
    raw = text.strip()
    for lang, body in fenced:
        if lang.strip().lower() in ("", "json"):
            raw = body.strip()
            break
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(raw[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("LLM response did not contain a valid JSON object.")


def _find_freecad_antipatterns(tree: ast.AST) -> list[str]:
    """Detect common FreeCAD 1.1.4 script errors statically before execution."""
    issues: list[str] = []

    def _is_vector_call(node: ast.AST) -> bool:
        if not isinstance(node, ast.Call):
            return False
        if isinstance(node.func, ast.Name) and node.func.id == "Vector":
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr == "Vector":
            return True
        return False

    def _is_boundbox_expr(node: ast.AST, bbox_vars: set[str]) -> bool:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and sub.attr == "BoundBox":
                return True
            if isinstance(sub, ast.Name) and sub.id in bbox_vars:
                return True
            if isinstance(sub, ast.Attribute) and sub.attr in (
                "XLength",
                "YLength",
                "ZLength",
                "XMin",
                "XMax",
                "YMin",
                "YMax",
                "ZMin",
                "ZMax",
            ):
                if isinstance(sub.value, ast.Name) and sub.value.id in bbox_vars:
                    return True
                if isinstance(sub.value, ast.Attribute) and sub.value.attr == "BoundBox":
                    return True
        return False

    vector_vars: set[str] = set()
    bbox_vars: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            if _is_vector_call(node.value):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        vector_vars.add(target.id)
            if any(
                isinstance(sub, ast.Attribute) and sub.attr == "BoundBox"
                for sub in ast.walk(node.value)
            ):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        bbox_vars.add(target.id)
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == "BoundBox":
                    issues.append("Shape.BoundBox is read-only in FreeCAD; do not assign to '.BoundBox'.")
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            if isinstance(node.target, ast.Attribute) and node.target.attr == "BoundBox":
                issues.append("Shape.BoundBox is read-only in FreeCAD; do not assign to '.BoundBox'.")

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("X", "Y", "Z"):
            if (isinstance(node.value, ast.Name) and node.value.id in vector_vars) or _is_vector_call(
                node.value
            ):
                issues.append(
                    f"FreeCAD Base.Vector uses lowercase '.{node.attr.lower()}', not uppercase '.{node.attr}'."
                )
        elif isinstance(node, ast.If):
            has_raise = any(isinstance(sub, ast.Raise) for sub in ast.walk(node))
            if has_raise and _is_boundbox_expr(node.test, bbox_vars):
                issues.append(
                    "Remove self-imposed BoundBox dimension checks / raise guards from build(doc, spec); "
                    "the external Verifier validates dimensions after execution."
                )
        elif isinstance(node, ast.Assert):
            if _is_boundbox_expr(node.test, bbox_vars):
                issues.append(
                    "Remove self-imposed BoundBox assert checks from build(doc, spec); "
                    "the external Verifier validates dimensions after execution."
                )

    return list(dict.fromkeys(issues))


def _validate_cad_script(candidate: str) -> None:
    """Ensure candidate script parses, defines build(doc, spec), passes AST safety and FreeCAD checks."""
    tree = ast.parse(candidate)
    has_build = any(
        isinstance(node, ast.FunctionDef) and node.name == "build"
        for node in tree.body
    )
    if not has_build:
        raise ValueError("Generated script is missing a top-level `def build(doc, spec):` function.")

    violations = validate_script_safety(candidate)
    if violations:
        raise ValueError("Generated script violated AST security guard: " + "; ".join(violations))

    antipatterns = _find_freecad_antipatterns(tree)
    if antipatterns:
        raise ValueError("Generated script failed FreeCAD static validation: " + "; ".join(antipatterns))


def _compute_hole_positions(
    length: float,
    width: float,
    hole_count: int,
    hole_pattern: str,
    edge_offset: float,
) -> list[list[float]]:
    """Compute clean (x, y) hole center coordinates inside [0, length] x [0, width]."""
    off_x = min(max(edge_offset, 1.0), max(1.0, length / 2.0 - 0.5))
    off_y = min(max(edge_offset, 1.0), max(1.0, width / 2.0 - 0.5))

    if hole_pattern == "corner":
        corners = [
            [round(off_x, 3), round(off_y, 3)],
            [round(length - off_x, 3), round(off_y, 3)],
            [round(length - off_x, 3), round(width - off_y, 3)],
            [round(off_x, 3), round(width - off_y, 3)],
        ]
        if hole_count <= 1:
            return [corners[0]]
        if hole_count == 2:
            # Opposite diagonal corners for a 2-corner mounting plate
            return [corners[0], corners[2]]
        if hole_count == 3:
            return corners[:3]
        return corners

    if hole_pattern == "bolt_circle" and hole_count >= 2:
        cx, cy = length / 2.0, width / 2.0
        pcd_r = max(1.0, min(length, width) / 2.0 - off_y)
        positions: list[list[float]] = []
        for idx in range(hole_count):
            angle = 2.0 * math.pi * idx / hole_count
            positions.append(
                [round(cx + pcd_r * math.cos(angle), 3), round(cy + pcd_r * math.sin(angle), 3)]
            )
        return positions

    if hole_pattern == "grid" and hole_count >= 4:
        cols = max(2, int(round(math.sqrt(hole_count))))
        rows = max(2, math.ceil(hole_count / cols))
        xs = [
            off_x + (length - 2.0 * off_x) * (c / (cols - 1))
            for c in range(cols)
        ]
        ys = [
            off_y + (width - 2.0 * off_y) * (r / (rows - 1))
            for r in range(rows)
        ]
        pts = [[round(x, 3), round(y, 3)] for y in ys for x in xs]
        return pts[:hole_count]

    if hole_pattern == "linear" and hole_count >= 2:
        ys_mid = round(width / 2.0, 3)
        span = max(0.0, length - 2.0 * off_x)
        return [
            [round(off_x + span * (idx / (hole_count - 1)), 3), ys_mid]
            for idx in range(hole_count)
        ]

    return [[round(length / 2.0, 3), round(width / 2.0, 3)]]


def _parse_dimensions_from_prompt(prompt: str) -> dict[str, Any]:
    """Deterministically extract geometric dimensions and multi-hole/feature specs from a prompt."""
    params: dict[str, Any] = {}
    lower = prompt.lower()

    is_cylindrical = bool(
        re.search(r"\b(?:pipe|tube|cylinder|cylindrical|shaft|rod|sleeve|bushing)\b", lower)
    ) and not bool(re.search(r"\b(?:plate|bracket|box|block|flange)\b", lower))

    if is_cylindrical:
        # Length / height of pipe or cylinder
        len_m = (
            re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:long|tall|high|length)\b", lower)
            or re.search(r"(?:length|height|len)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
        )
        length = float(len_m.group(1)) if len_m else 100.0

        # Outer diameter / radius
        od_m = (
            re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:outer\s*diameter|outside\s*diameter|od)\b", lower)
            or re.search(r"(?:outer\s*diameter|outside\s*diameter|od)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
            or re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:diameter|dia\.?)\s*(?:pipe|tube|cylinder|shaft|rod|sleeve)", lower)
        )
        or_m = (
            re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:outer\s*radius|radius)\b", lower)
            or re.search(r"(?:outer\s*radius|radius)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
        )
        if od_m:
            outer_diameter = float(od_m.group(1))
        elif or_m:
            outer_diameter = round(float(or_m.group(1)) * 2.0, 4)
        else:
            outer_diameter = 30.0

        # Inner diameter / bore / wall thickness
        id_m = (
            re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:inner\s*diameter|inside\s*diameter|id|bore)\b", lower)
            or re.search(r"(?:inner\s*diameter|inside\s*diameter|id|bore)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
        )
        wall_m = (
            re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:wall\s*thickness|wall)\b", lower)
            or re.search(r"wall\s*(?:thickness)?\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
        )
        inner_diameter: float | None = None
        if id_m:
            inner_diameter = float(id_m.group(1))
        elif wall_m:
            inner_diameter = max(0.0, round(outer_diameter - 2.0 * float(wall_m.group(1)), 4))
        elif "hollow" in lower or "pipe" in lower or "tube" in lower:
            inner_diameter = round(outer_diameter * 0.7, 4)

        params["shape_type"] = "hollow_cylinder" if (inner_diameter and inner_diameter > 0.0) else "cylinder"
        params["length"] = length
        params["outer_diameter"] = outer_diameter
        params["outer_radius"] = round(outer_diameter / 2.0, 4)
        if inner_diameter is not None and 0.0 < inner_diameter < outer_diameter:
            params["inner_diameter"] = inner_diameter
            params["inner_radius"] = round(inner_diameter / 2.0, 4)
            params["wall_thickness"] = round((outer_diameter - inner_diameter) / 2.0, 4)

        # Cross-drilled / radial hole perpendicular to pipe axis
        if re.search(r"\bholes?\b", lower):
            ch_m = (
                re.search(
                    r"(\d+(?:\.\d+)?)\s*mm\s*(?:(?:diameter|dia\.?|ø|cross[- ]?drilled|cross|radial|transverse|through[- ]?)\s+){0,3}holes?\b",
                    lower,
                )
                or re.search(r"holes?\s*(?:of|with)?\s*(?:diameter|dia\.?|ø|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower)
            )
            hole_d = float(ch_m.group(1)) if ch_m else 6.0
            hole_r = round(hole_d / 2.0, 4)
            is_cross = bool(
                re.search(r"\b(?:cross[- ]?drilled|cross|perpendicular|radial|transverse|midpoint)\b", lower)
            )
            params["hole_diameter"] = hole_d
            params["hole_radius"] = hole_r
            params["hole_count"] = 1
            if is_cross:
                params["cross_hole_diameter"] = hole_d
                params["cross_hole_radius"] = hole_r
                params["cross_hole_axis"] = "x"
                params["cross_hole_z"] = round(length / 2.0, 3)
                params["cross_hole_span"] = round(outer_diameter + 4.0, 3)

        return params

    # Pattern: 80x40x6mm or 80 x 40 x 6 mm
    triple = re.search(
        r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:mm|cm|m|in)?",
        lower,
    )
    if triple:
        params["length"] = float(triple.group(1))
        params["width"] = float(triple.group(2))
        params["thickness"] = float(triple.group(3))
    else:
        pair = re.search(
            r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(?:mm|cm|m|in)?",
            lower,
        )
        if pair:
            params["length"] = float(pair.group(1))
            params["width"] = float(pair.group(2))
            params["thickness"] = 6.0

    # Named parameters fallback
    for key, aliases in (
        ("length", ("length", "len")),
        ("width", ("width",)),
        ("thickness", ("thickness", "thick", "height")),
    ):
        if key not in params:
            for alias in aliases:
                m = re.search(rf"{alias}\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*(?:mm)?", lower)
                if m:
                    params[key] = float(m.group(1))
                    break

    # Defaults for primary envelope
    params.setdefault("length", 80.0)
    params.setdefault("width", 40.0)
    params.setdefault("thickness", 6.0)

    # Hole feature extraction (count, diameter/radius, pattern, edge offset, positions)
    has_hole = bool(re.search(r"\bholes?\b", lower))
    if has_hole:
        hole_radius: float | None = None
        hole_diameter: float | None = None

        # Explicit radius patterns
        rad_before = re.search(
            r"(\d+(?:\.\d+)?)\s*mm\s*(?:radius|rad)\s*(?:[a-z0-9-]+\s+){0,3}holes?\b",
            lower,
        )
        rad_after = re.search(
            r"holes?\s*(?:of|with)?\s*(?:radius|rad|r)\s*(?:=|:)?\s*(\d+(?:\.\d+)?)\s*mm",
            lower,
        )
        # Explicit diameter patterns
        diam_before = re.search(
            r"(?:ø|diameter|dia\.?)\s*(\d+(?:\.\d+)?)\s*mm\s*(?:[a-z0-9-]+\s+){0,3}holes?\b",
            lower,
        )
        diam_mid = re.search(
            r"(\d+(?:\.\d+)?)\s*mm\s*(?:diameter|dia\.?|ø)\s*(?:[a-z0-9-]+\s+){0,3}holes?\b",
            lower,
        )
        diam_after = re.search(
            r"holes?\s*(?:of|with)?\s*(?:diameter|dia\.?|ø|d)\s*(?:=|:)?\s*(\d+(?:\.\d+)?)\s*mm",
            lower,
        )
        # Metric fastener hole shorthand (e.g. M4 corner holes)
        metric_hole = re.search(
            r"\bm(\d+(?:\.\d+)?)\s+(?:[a-z0-9-]+\s+){0,3}holes?\b",
            lower,
        )
        # Standard engineering hole spec (e.g. "two 4mm corner holes", "a 5mm hole", "4mm through-hole")
        general_hole = re.search(
            r"(\d+(?:\.\d+)?)\s*mm\s+(?:(?:through[- ]?|corner|mounting|bolt|center|central|clearance|counterbore|countersunk|grid|linear)\s+){0,3}holes?\b",
            lower,
        )
        general_after = re.search(
            r"holes?\s*(?:of|with)?\s*(?:=|:)?\s*(\d+(?:\.\d+)?)\s*mm",
            lower,
        )

        if rad_before:
            hole_radius = float(rad_before.group(1))
            hole_diameter = round(hole_radius * 2.0, 4)
        elif rad_after:
            hole_radius = float(rad_after.group(1))
            hole_diameter = round(hole_radius * 2.0, 4)
        elif diam_before:
            hole_diameter = float(diam_before.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        elif diam_mid:
            hole_diameter = float(diam_mid.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        elif diam_after:
            hole_diameter = float(diam_after.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        elif metric_hole:
            hole_diameter = float(metric_hole.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        elif general_hole:
            hole_diameter = float(general_hole.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        elif general_after:
            hole_diameter = float(general_after.group(1))
            hole_radius = round(hole_diameter / 2.0, 4)
        else:
            hole_diameter = 10.0
            hole_radius = 5.0

        # Hole count extraction
        hole_count: int | None = None
        words_alt = "|".join(_NUMBER_WORDS.keys())
        count_match = re.search(
            rf"\b({words_alt}|\d+)\s*(?:of\s+)?(?:x\s*)?"
            r"(?:(?:ø|diameter|dia\.?|radius|rad)\s*)?"
            r"(?:(?:\d+(?:\.\d+)?\s*mm|m\d+(?:\.\d+)?)\s*)?"
            r"(?:(?:diameter|dia\.?|ø|radius|rad|through[- ]?|corner|mounting|bolt|center|central|clearance|counterbore|countersunk|grid|linear)\s*){0,4}"
            r"holes?\b",
            lower,
        )
        if count_match:
            token = count_match.group(1)
            if token in _NUMBER_WORDS:
                hole_count = _NUMBER_WORDS[token]
            elif token.isdigit():
                val = int(token)
                # Avoid mistaking the hole size ("4" in "4mm holes") for the count
                if not re.search(rf"\b{val}\s*mm\b", count_match.group(0)):
                    hole_count = max(1, val)

        # Hole pattern / placement extraction
        if re.search(r"\bcorners?\b", lower):
            hole_pattern = "corner"
        elif re.search(r"\b(?:bolt\s*circle|pcd|circular)\b", lower):
            hole_pattern = "bolt_circle"
        elif re.search(r"\b(?:grid|array|matrix)\b", lower):
            hole_pattern = "grid"
        elif re.search(r"\b(?:linear|row|along|line)\b", lower):
            hole_pattern = "linear"
        elif re.search(r"\b(?:center|centered|central)\b", lower):
            hole_pattern = "center"
        else:
            hole_pattern = ""

        if hole_count is None:
            if hole_pattern == "corner" and re.search(r"\bholes\b", lower):
                hole_count = 4
            elif re.search(r"\bholes\b", lower):
                hole_count = 2
            else:
                hole_count = 1

        if not hole_pattern:
            if hole_count == 1:
                hole_pattern = "center"
            elif hole_count == 4 and any(kw in lower for kw in ("plate", "mounting", "flange")):
                hole_pattern = "corner"
            else:
                hole_pattern = "linear"

        # Edge offset extraction
        edge_offset_m = re.search(
            r"(\d+(?:\.\d+)?)\s*mm\s*(?:from\s+(?:the\s+)?edges?|edge\s*offset|inset|margin)",
            lower,
        ) or re.search(
            r"(?:edge\s*offset|inset|margin)\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm",
            lower,
        )
        length = float(params["length"])
        width = float(params["width"])
        if edge_offset_m:
            hole_edge_offset = float(edge_offset_m.group(1))
        else:
            hole_edge_offset = round(
                min(max(hole_diameter * 1.5, hole_radius + 3.0), min(length, width) / 4.0),
                3,
            )

        params["hole_radius"] = hole_radius
        params["hole_diameter"] = hole_diameter
        params["hole_count"] = hole_count
        params["hole_pattern"] = hole_pattern
        if hole_pattern != "center" or hole_count > 1:
            params["hole_edge_offset"] = hole_edge_offset
        params["hole_positions"] = _compute_hole_positions(
            length=length,
            width=width,
            hole_count=hole_count,
            hole_pattern=hole_pattern,
            edge_offset=hole_edge_offset,
        )

    # Optional fillet or chamfer radius
    fillet = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*fillet", lower) or re.search(
        r"fillet\s*(?:of|radius|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower
    )
    if fillet:
        params["fillet_radius"] = float(fillet.group(1))

    chamfer = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*chamfer", lower) or re.search(
        r"chamfer\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower
    )
    if chamfer:
        params["chamfer_size"] = float(chamfer.group(1))

    return params


def _parse_exports_from_prompt(prompt: str, conventions: dict[str, Any]) -> list[str]:
    lower = prompt.lower()
    requested: list[str] = []
    for fmt, keywords in (
        ("fcstd", ("fcstd", "freecad")),
        ("step", ("step", "stp")),
        ("stl", ("stl",)),
        ("glb", ("glb", "gltf")),
        ("iges", ("iges", "igs")),
        ("obj", ("obj",)),
    ):
        if any(re.search(rf"\b{kw}\b", lower) for kw in keywords):
            requested.append(fmt)

    if not requested:
        default_exports = conventions.get("default_exports", ["fcstd", "step", "stl", "glb"])
        requested = list(default_exports)
    else:
        # Always retain fcstd and glb for auditability and 3D web preview
        for base_fmt in ("fcstd", "glb"):
            if base_fmt not in requested:
                requested.append(base_fmt)

    return list(dict.fromkeys(requested))


def build_parametric_script(spec: PartSpec) -> str:
    """Deterministically generate a clean FreeCAD parametric script implementing build(doc, spec)."""
    desc = spec.description.lower()
    params = spec.params
    length = float(params.get("length", 80.0))
    width = float(params.get("width", 40.0))
    thickness = float(params.get("thickness", 6.0))
    hole_radius = params.get("hole_radius")
    hole_diameter = params.get("hole_diameter")
    if hole_radius is None and hole_diameter is not None:
        hole_radius = float(hole_diameter) / 2.0
    hole_positions = params.get("hole_positions")
    hole_count = int(params.get("hole_count", len(hole_positions) if isinstance(hole_positions, list) and hole_positions else (1 if hole_radius is not None else 0)))
    hole_pattern = str(params.get("hole_pattern", "center" if hole_count == 1 else "corner"))
    hole_edge_offset = float(
        params.get(
            "hole_edge_offset",
            min(max((float(hole_radius or 2.0) * 3.0), 5.0), min(length, width) / 4.0),
        )
    )
    fillet_radius = params.get("fillet_radius")

    is_cylindrical = (
        str(params.get("shape_type", "")).lower() in ("cylinder", "hollow_cylinder")
        or ("outer_diameter" in params and not ("width" in params and "thickness" in params))
        or (
            any(kw in desc for kw in ("cylinder", "cylindrical", "pipe", "tube"))
            and not any(kw in desc for kw in ("bracket", "plate", "box", "block"))
        )
    )

    if is_cylindrical:
        cyl_length = float(params.get("length", params.get("height", thickness)))
        outer_d = float(
            params.get(
                "outer_diameter",
                float(params.get("outer_radius", params.get("radius", length / 2.0))) * 2.0,
            )
        )
        inner_d = float(params.get("inner_diameter", 0.0) or 0.0)
        cross_r = float(params.get("cross_hole_radius", 0.0) or 0.0)
        if cross_r <= 0.0 and params.get("cross_hole_diameter"):
            cross_r = float(params["cross_hole_diameter"]) / 2.0
        cross_z = float(params.get("cross_hole_z", cyl_length / 2.0))
        cross_span = float(params.get("cross_hole_span", outer_d + 4.0))

        inner_block = ""
        if 0.0 < inner_d < outer_d:
            inner_block = (
                f'    inner_diameter = float(params.get("inner_diameter", {inner_d!r}))\n'
                "    if 0.0 < inner_diameter < outer_diameter:\n"
                "        inner_bore = Part.makeCylinder(\n"
                "            inner_diameter / 2.0,\n"
                "            length + 2.0,\n"
                "            FreeCAD.Vector(0.0, 0.0, -1.0),\n"
                "            FreeCAD.Vector(0.0, 0.0, 1.0),\n"
                "        )\n"
                "        shape = shape.cut(inner_bore)\n"
            )

        cross_block = ""
        if cross_r > 0.0:
            cross_block = (
                f'    cross_hole_radius = float(params.get("cross_hole_radius", {cross_r!r}))\n'
                f'    cross_hole_z = float(params.get("cross_hole_z", {cross_z!r}))\n'
                f'    cross_hole_span = float(params.get("cross_hole_span", {cross_span!r}))\n'
                "    if cross_hole_radius > 0.0:\n"
                "        cross_hole = Part.makeCylinder(\n"
                "            cross_hole_radius,\n"
                "            cross_hole_span,\n"
                "            FreeCAD.Vector(-cross_hole_span / 2.0, 0.0, cross_hole_z),\n"
                "            FreeCAD.Vector(1.0, 0.0, 0.0),\n"
                "        )\n"
                "        shape = shape.cut(cross_hole)\n"
            )

        return (
            '"""Auto-generated parametric cylinder/pipe FreeCAD script."""\n\n'
            "def build(doc, spec):\n"
            "    import FreeCAD\n"
            "    import Part\n\n"
            '    params = spec.get("params", {}) if isinstance(spec, dict) else {}\n'
            f'    length = float(params.get("length", params.get("height", {cyl_length!r})))\n'
            f'    outer_diameter = float(params.get("outer_diameter", float(params.get("radius", {outer_d / 2.0!r})) * 2.0))\n'
            "    shape = Part.makeCylinder(outer_diameter / 2.0, length)\n"
            f"{inner_block}"
            f"{cross_block}"
            '    obj = doc.addObject("Part::Feature", "CylinderPart")\n'
            "    obj.Shape = shape\n"
            "    doc.recompute()\n"
            "    return obj\n"
        )

    hole_block = ""
    if hole_radius is not None and float(hole_radius) > 0.0:
        default_positions = (
            hole_positions
            if isinstance(hole_positions, list) and hole_positions
            else _compute_hole_positions(
                length=length,
                width=width,
                hole_count=max(1, hole_count),
                hole_pattern=hole_pattern,
                edge_offset=hole_edge_offset,
            )
        )
        hole_block = (
            f'    hole_radius = float(params.get("hole_radius", {float(hole_radius)!r}))\n'
            f'    hole_positions = params.get("hole_positions", {default_positions!r})\n'
            "    if not isinstance(hole_positions, list) or not hole_positions:\n"
            "        hole_positions = [[length / 2.0, width / 2.0]]\n"
            "    max_r = min(length, width) / 2.0 - 0.5\n"
            "    if hole_radius > 0.0 and hole_radius < max_r:\n"
            "        for pos in hole_positions:\n"
            "            hx = max(hole_radius + 0.5, min(length - hole_radius - 0.5, float(pos[0])))\n"
            "            hy = max(hole_radius + 0.5, min(width - hole_radius - 0.5, float(pos[1])))\n"
            "            hole = Part.makeCylinder(\n"
            "                hole_radius,\n"
            "                thickness + 2.0,\n"
            "                FreeCAD.Vector(hx, hy, -1.0),\n"
            "                FreeCAD.Vector(0.0, 0.0, 1.0),\n"
            "            )\n"
            "            shape = shape.cut(hole)\n"
        )

    fillet_block = ""
    if fillet_radius is not None and float(fillet_radius) > 0.0:
        fillet_block = (
            f'    fillet_radius = float(params.get("fillet_radius", {float(fillet_radius)!r}))\n'
            "    if 0.0 < fillet_radius < min(length, width, thickness) / 2.0:\n"
            "        try:\n"
            "            z_edges = [\n"
            "                e for e in shape.Edges\n"
            "                if abs(e.BoundBox.XLength) < 1e-4 and abs(e.BoundBox.YLength) < 1e-4\n"
            "            ]\n"
            "            if z_edges:\n"
            "                shape = shape.makeFillet(fillet_radius, z_edges)\n"
            "        except Exception:\n"
            "            pass\n"
        )

    return (
        '"""Auto-generated parametric FreeCAD part script."""\n\n'
        "def build(doc, spec):\n"
        "    import FreeCAD\n"
        "    import Part\n\n"
        '    params = spec.get("params", {}) if isinstance(spec, dict) else {}\n'
        f'    length = float(params.get("length", {length!r}))\n'
        f'    width = float(params.get("width", {width!r}))\n'
        f'    thickness = float(params.get("thickness", {thickness!r}))\n'
        "    shape = Part.makeBox(length, width, thickness)\n"
        f"{hole_block}"
        f"{fillet_block}"
        '    obj = doc.addObject("Part::Feature", "ParametricPart")\n'
        "    obj.Shape = shape\n"
        "    doc.recompute()\n"
        "    return obj\n"
    )


class LLMProvider:
    """Unified LLM abstraction supporting deterministic mock mode and configurable live models."""

    def __init__(
        self,
        mode: str | None = None,
        *,
        live_model: Any | None = None,
        provider_name: str | None = None,
        model_name: str | None = None,
    ) -> None:
        resolved = (mode or os.getenv("LLM_MODE", "mock")).strip().lower()
        self.mode = resolved if resolved in ("mock", "live") else "mock"
        self._live_model: Any | None = live_model
        self._explicit_provider_name = provider_name
        self._explicit_model_name = model_name
        self._init_error: str = ""
        self.last_call_info: dict[str, Any] = {
            "operation": "",
            "live_llm_used": False,
            "llm_fallback": False,
            "llm_provider": self.provider_name,
            "llm_model": self.model_name,
            "fallback_reason": "",
        }

    def _detect_provider_config(self) -> tuple[str, str, str]:
        """Resolve active (provider_name, model_name, config_error) without reading secrets into logs."""
        if self.mode != "live":
            return ("mock", "deterministic-mock", "")

        if self._live_model is not None:
            prov = self._explicit_provider_name or "custom"
            mod = (
                self._explicit_model_name
                or getattr(self._live_model, "model_name", None)
                or getattr(self._live_model, "model", None)
                or self._live_model.__class__.__name__
            )
            return (str(prov), str(mod), "")

        preferred = os.getenv("LLM_PROVIDER", "").strip().lower()

        if (preferred in ("", "openai")) and os.getenv("OPENAI_API_KEY", "").strip():
            return ("openai", os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini", "")

        if (preferred in ("", "gemini", "google")) and (
            os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        ):
            return ("gemini", os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash", "")

        if (preferred in ("", "anthropic")) and os.getenv("ANTHROPIC_API_KEY", "").strip():
            return (
                "anthropic",
                os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest").strip() or "claude-3-5-sonnet-latest",
                "",
            )

        if (preferred in ("", "ollama")) and os.getenv("OLLAMA_BASE_URL", "").strip():
            return (
                "ollama",
                os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b").strip() or "qwen2.5-coder:7b",
                "",
            )

        if preferred:
            return (
                preferred,
                "",
                f"LLM_MODE=live with LLM_PROVIDER={preferred}, but required credentials/URL are missing.",
            )
        return (
            "none",
            "",
            "LLM_MODE=live but no provider credentials found (set OPENAI_API_KEY, GEMINI_API_KEY, ANTHROPIC_API_KEY, or OLLAMA_BASE_URL).",
        )

    @property
    def provider_name(self) -> str:
        prov, _, _ = self._detect_provider_config()
        return prov

    @property
    def model_name(self) -> str:
        _, mod, _ = self._detect_provider_config()
        return mod

    @property
    def config_error(self) -> str:
        if self._init_error:
            return self._init_error
        _, _, err = self._detect_provider_config()
        return err

    @property
    def is_live_configured(self) -> bool:
        if self.mode != "live":
            return False
        prov, _, err = self._detect_provider_config()
        return prov != "none" and not err and not self._init_error

    def _record_call_info(
        self,
        *,
        operation: str,
        live_llm_used: bool,
        llm_fallback: bool,
        provider: str,
        model: str,
        fallback_reason: str = "",
        error_class: str = "",
    ) -> dict[str, Any]:
        safe_reason = _redact_secrets(fallback_reason)
        info = {
            "operation": operation,
            "live_llm_used": live_llm_used,
            "llm_fallback": llm_fallback,
            "llm_provider": provider,
            "llm_model": model,
            "fallback_reason": safe_reason,
        }
        self.last_call_info = info
        if llm_fallback:
            logger.warning(
                "LLM fallback triggered: operation=%s llm_fallback=%s provider=%s model=%s error_class=%s reason=%s",
                operation,
                True,
                provider,
                model,
                error_class or "Fallback",
                safe_reason,
                extra={
                    "llm_fallback": True,
                    "operation": operation,
                    "llm_provider": provider,
                    "llm_model": model,
                    "error_class": error_class or "Fallback",
                    "fallback_reason": safe_reason,
                },
            )
        elif live_llm_used:
            logger.info(
                "LLM live call succeeded: operation=%s llm_fallback=%s provider=%s model=%s",
                operation,
                False,
                provider,
                model,
                extra={
                    "llm_fallback": False,
                    "operation": operation,
                    "llm_provider": provider,
                    "llm_model": model,
                },
            )
        return info

    def _get_live_model(self) -> tuple[Any | None, str, str, str]:
        """Return (model_instance, provider_name, model_name, error_reason)."""
        if self.mode != "live":
            return (None, "mock", "deterministic-mock", "")

        prov, mod, cfg_err = self._detect_provider_config()
        if self._live_model is not None:
            return (self._live_model, prov, mod, "")

        if cfg_err:
            return (None, prov, mod, cfg_err)

        try:
            if prov == "openai":
                from langchain_openai import ChatOpenAI

                self._live_model = ChatOpenAI(
                    model=mod,
                    api_key=os.getenv("OPENAI_API_KEY", "").strip(),
                    temperature=0.1,
                )
            elif prov == "gemini":
                from langchain_google_genai import ChatGoogleGenerativeAI

                api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
                self._live_model = ChatGoogleGenerativeAI(
                    model=mod,
                    google_api_key=api_key,
                    temperature=0.1,
                )
            elif prov == "anthropic":
                from langchain_anthropic import ChatAnthropic

                self._live_model = ChatAnthropic(
                    model=mod,
                    api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
                    temperature=0.1,
                )
            elif prov == "ollama":
                from langchain_ollama import ChatOllama

                self._live_model = ChatOllama(
                    base_url=os.getenv("OLLAMA_BASE_URL", "").strip(),
                    model=mod,
                    temperature=0.1,
                )
            else:
                return (None, prov, mod, f"Unsupported LLM provider '{prov}'.")

            self._explicit_provider_name = prov
            self._explicit_model_name = mod
            self._init_error = ""
            return (self._live_model, prov, mod, "")
        except Exception as exc:
            err = _redact_secrets(f"{type(exc).__name__}: {exc}")
            self._init_error = err
            return (None, prov, mod, err)

    def _refine_plan_with_live_llm(
        self,
        *,
        user_prompt: str,
        baseline_params: dict[str, Any],
        baseline_exports: list[str],
        conventions: dict[str, Any],
        lessons: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[str], dict[str, Any], dict[str, Any]]:
        """Invoke live LLM to extract rich PartSpec params and workflow flags, with explicit fallback logging."""
        model, prov, mod, cfg_err = self._get_live_model()
        if self.mode != "live":
            meta = self._record_call_info(
                operation="plan_request",
                live_llm_used=False,
                llm_fallback=False,
                provider="mock",
                model="deterministic-mock",
            )
            return baseline_params, baseline_exports, {}, meta

        if model is None:
            meta = self._record_call_info(
                operation="plan_request",
                live_llm_used=False,
                llm_fallback=True,
                provider=prov,
                model=mod,
                fallback_reason=cfg_err or "Live LLM model unavailable.",
                error_class="ConfigurationError",
            )
            return baseline_params, baseline_exports, {}, meta

        lessons_text = "\n".join(
            f"- {item.get('error_signature', '')}: {item.get('fix_note', '')}"
            for item in lessons[:5]
        )
        prompt = (
            "You are a CAD engineering planner for FreeCAD 1.1.4. Parse the user's CAD request into strict JSON.\n"
            "Return ONLY a single JSON object (no prose) with keys:\n"
            '- "params": object containing numeric mm dimensions matching the part geometry:\n'
            '  * For rectangular plates/brackets/boxes: "shape_type": "box", "length", "width", "thickness", plus any hole/fillet/chamfer params '
            '("hole_count", "hole_diameter", "hole_radius", "hole_pattern", "hole_edge_offset", "hole_positions", "fillet_radius", "chamfer_size").\n'
            '  * For cylindrical pipes/tubes/shafts: "shape_type": "hollow_cylinder" (or "cylinder"), "length", "outer_diameter", "outer_radius", '
            '"inner_diameter" & "inner_radius" (if hollow), and for cross-drilled holes perpendicular to the cylinder axis: '
            '"cross_hole_diameter", "cross_hole_radius", "cross_hole_axis": "x", "cross_hole_z" (e.g. length/2), "cross_hole_span" (outer_diameter + 4.0). '
            'Do NOT map pipe outer_diameter/wall_thickness into rectangular plate "width"/"thickness" fields.\n'
            '- "features": list of concise feature descriptions extracted from the prompt.\n'
            '- "exports": list of lowercase format names from ["fcstd", "step", "stl", "glb", "iges", "obj"].\n'
            '- "needs_mesh": bool, "needs_sim": bool, "needs_drawing": bool, "needs_cam": bool.\n'
            "Rules:\n"
            "1. When a prompt says e.g. '4mm holes' or '10mm cross-drilled hole' without saying 'radius', treat it as DIAMETER (radius = diameter / 2).\n"
            "2. Keep all plate hole_positions strictly inside [0, length] x [0, width] with safe edge margins.\n"
            f"User prompt: {user_prompt}\n"
            f"Project conventions: {json.dumps(conventions)}\n"
            f"Baseline parsed params: {json.dumps(baseline_params)}\n"
            f"Past lessons: {lessons_text or 'None'}\n"
        )
        try:
            resp = model.invoke(prompt)
            text = _coerce_response_text(getattr(resp, "content", resp))
            parsed = _extract_json_object(text)

            merged_params = dict(baseline_params)
            llm_params = parsed.get("params")
            if isinstance(llm_params, dict):
                for key, val in llm_params.items():
                    if val is not None:
                        merged_params[str(key)] = val

            # Strip spurious plate width/thickness if this is a cylindrical pipe/tube
            if str(merged_params.get("shape_type", "")).lower() in ("cylinder", "hollow_cylinder") or (
                "outer_diameter" in merged_params and "outer_diameter" in baseline_params
            ):
                merged_params.pop("width", None)
                merged_params.pop("thickness", None)

            # Keep diameter/radius synchronized if LLM provided only one
            if "hole_diameter" in merged_params and "hole_radius" not in merged_params:
                merged_params["hole_radius"] = round(float(merged_params["hole_diameter"]) / 2.0, 4)
            elif "hole_radius" in merged_params and "hole_diameter" not in merged_params:
                merged_params["hole_diameter"] = round(float(merged_params["hole_radius"]) * 2.0, 4)

            if isinstance(parsed.get("features"), list) and parsed["features"]:
                merged_params["features"] = [str(f) for f in parsed["features"]]

            exports = list(baseline_exports)
            if isinstance(parsed.get("exports"), list) and parsed["exports"]:
                valid_fmts = {"fcstd", "step", "stl", "glb", "iges", "obj"}
                llm_exports = [
                    str(f).lower().lstrip(".")
                    for f in parsed["exports"]
                    if str(f).lower().lstrip(".") in valid_fmts
                ]
                if llm_exports:
                    for base_fmt in ("fcstd", "glb"):
                        if base_fmt not in llm_exports:
                            llm_exports.append(base_fmt)
                    exports = list(dict.fromkeys(llm_exports))

            flags: dict[str, Any] = {}
            for flag in ("needs_mesh", "needs_sim", "needs_drawing", "needs_cam"):
                if isinstance(parsed.get(flag), bool):
                    flags[flag] = parsed[flag]

            meta = self._record_call_info(
                operation="plan_request",
                live_llm_used=True,
                llm_fallback=False,
                provider=prov,
                model=mod,
            )
            return merged_params, exports, flags, meta
        except Exception as exc:
            meta = self._record_call_info(
                operation="plan_request",
                live_llm_used=False,
                llm_fallback=True,
                provider=prov,
                model=mod,
                fallback_reason=f"{type(exc).__name__}: {exc}",
                error_class=type(exc).__name__,
            )
            return baseline_params, baseline_exports, {}, meta

    def plan_request(
        self,
        user_prompt: str,
        conventions: dict[str, Any] | None = None,
        lessons: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Parse user prompt into canonical specs and an ordered list of TaskItems."""
        convs = conventions or {}
        lesson_list = lessons or []
        lower = user_prompt.lower()
        units = str(convs.get("units", "mm"))
        if units not in ("mm", "cm", "m", "in"):
            units = "mm"

        baseline_params = _parse_dimensions_from_prompt(user_prompt)
        baseline_exports = _parse_exports_from_prompt(user_prompt, convs)

        params, exports, llm_flags, llm_meta = self._refine_plan_with_live_llm(
            user_prompt=user_prompt,
            baseline_params=baseline_params,
            baseline_exports=baseline_exports,
            conventions=convs,
            lessons=lesson_list,
        )

        part_spec = PartSpec(
            job_id=f"job-{uuid4().hex[:8]}",
            units=units,  # type: ignore[arg-type]
            description=user_prompt.strip() or "Parametric CAD part",
            params=params,
            exports=exports,
            constraints={
                "tolerance_mm": float(convs.get("tolerance_mm", 0.01)),
                "lessons_applied": len(lesson_list),
            },
        )

        needs_sim = bool(
            llm_flags.get("needs_sim")
            or any(
                kw in lower
                for kw in ("fem", "fea", "simulat", "stress", "calculix", "modal", "thermal", "load")
            )
        )
        needs_mesh = bool(
            needs_sim
            or llm_flags.get("needs_mesh")
            or any(kw in lower for kw in ("mesh", "gmsh", "netgen", "watertight", "cfd"))
        )
        needs_drawing = bool(
            llm_flags.get("needs_drawing")
            or any(kw in lower for kw in ("drawing", "techdraw", "2d", "dxf", "pdf"))
        )
        needs_cam = bool(
            llm_flags.get("needs_cam")
            or any(kw in lower for kw in ("gcode", "g-code", "toolpath", "cnc", "cam"))
        )
        needs_export = needs_drawing or needs_cam or any(
            kw in lower for kw in ("export", "step", "stl", "glb", "iges", "obj")
        )

        mesh_spec: MeshSpec | None = None
        if needs_mesh:
            mesh_size = 3.0 if "fine" in lower else 5.0
            mesh_m = re.search(
                r"mesh\s*(?:size)?\s*(?:of|=|:)?\s*(\d+(?:\.\d+)?)\s*mm", lower
            ) or re.search(r"(\d+(?:\.\d+)?)\s*mm\s*mesh", lower)
            if mesh_m:
                mesh_size = float(mesh_m.group(1))
            mesh_spec = MeshSpec(
                mesh_size_mm=mesh_size,
                algorithm="netgen" if "netgen" in lower else "gmsh",
                element_order="first" if "first" in lower else "second",
                patch_groups={"fixed_face": "Face1", "load_face": "Face2"},
            )

        sim_spec: SimSpec | None = None
        if needs_sim:
            analysis_type = "static"
            if "modal" in lower:
                analysis_type = "modal"
            elif "thermal" in lower:
                analysis_type = "thermal"
            sim_spec = SimSpec(
                analysis_type=analysis_type,  # type: ignore[arg-type]
                material=convs.get(
                    "preferred_material",
                    {
                        "name": "Steel-Generic",
                        "youngs_modulus_mpa": 210000.0,
                        "poisson_ratio": 0.3,
                        "density_kg_m3": 7850.0,
                    },
                ),
                loads=[{"type": "force", "magnitude_n": 500.0, "direction": [0.0, 0.0, -1.0]}],
                fixtures=[{"type": "fixed", "face": "Face1"}],
                mesh=mesh_spec or MeshSpec(),
            )

        cam_spec: CamExportSpec | None = None
        if needs_export:
            cam_spec = CamExportSpec(
                exports=exports,
                generate_drawing=needs_drawing,
                drawing_views=["front", "top", "right", "iso"],
                cam_post_processor="grbl" if needs_cam else None,
            )

        plan: list[TaskItem] = [
            TaskItem(
                id="t1",
                agent="cad_builder",
                description=f"Generate and execute parametric FreeCAD geometry for: {part_spec.description}",
                status="pending",
                depends_on=[],
            )
        ]
        prev_id = "t1"

        if mesh_spec is not None:
            tid = f"t{len(plan) + 1}"
            plan.append(
                TaskItem(
                    id=tid,
                    agent="mesh_prep",
                    description=f"Validate solid watertightness and prepare {mesh_spec.algorithm} mesh ({mesh_spec.mesh_size_mm} mm)",
                    status="pending",
                    depends_on=[prev_id],
                )
            )
            prev_id = tid

        if sim_spec is not None:
            tid = f"t{len(plan) + 1}"
            plan.append(
                TaskItem(
                    id=tid,
                    agent="simulation",
                    description=f"Configure FreeCAD FEM {sim_spec.analysis_type} analysis and solver setup",
                    status="pending",
                    depends_on=[prev_id],
                )
            )
            prev_id = tid

        if cam_spec is not None:
            tid = f"t{len(plan) + 1}"
            plan.append(
                TaskItem(
                    id=tid,
                    agent="cam_export",
                    description=f"Export CAD/CAM artifacts ({', '.join(cam_spec.exports)})",
                    status="pending",
                    depends_on=[prev_id],
                )
            )

        return {
            "part_spec": part_spec,
            "mesh_spec": mesh_spec,
            "sim_spec": sim_spec,
            "cam_spec": cam_spec,
            "plan": plan,
            "llm_meta": llm_meta,
        }

    def generate_cad_script_with_meta(
        self,
        spec: PartSpec,
        lessons: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Generate a FreeCAD script implementing `build(doc, spec)` along with LLM telemetry."""
        model, prov, mod, cfg_err = self._get_live_model()
        if self.mode != "live":
            meta = self._record_call_info(
                operation="generate_cad_script",
                live_llm_used=False,
                llm_fallback=False,
                provider="mock",
                model="deterministic-mock",
            )
            return {"script": build_parametric_script(spec), **meta}

        if model is None:
            meta = self._record_call_info(
                operation="generate_cad_script",
                live_llm_used=False,
                llm_fallback=True,
                provider=prov,
                model=mod,
                fallback_reason=cfg_err or "Live LLM model unavailable.",
                error_class="ConfigurationError",
            )
            return {"script": build_parametric_script(spec), **meta}

        lessons_text = "\n".join(
            f"- {item.get('error_signature', '')}: {item.get('fix_note', '')}"
            for item in (lessons or [])[:5]
        )
        prompt = (
            "Write ONLY valid Python 3 code for FreeCAD 1.1.4 defining a top-level function `def build(doc, spec):`.\n"
            "Requirements:\n"
            "1. Only import safe geometry modules inside `build`: `import FreeCAD`, `import Part`, and optionally `import math`. "
            "NEVER import `os`, `sys`, `subprocess`, `shutil`, `socket`, `ctypes`, `urllib`, `requests`, `httpx`, or `multiprocessing`, "
            "and NEVER call `eval`, `exec`, `compile`, or `__import__` (scripts are checked by an AST security guard).\n"
            "2. `spec` is a plain Python `dict` (NOT a Pydantic object). Read parameters via `params = spec.get('params', {}) if isinstance(spec, dict) else {}`.\n"
            "3. FreeCAD 1.1.4 API rules:\n"
            "   - `FreeCAD.Vector` / `Base.Vector` uses LOWERCASE `.x`, `.y`, `.z` — NEVER `.X`, `.Y`, `.Z`.\n"
            "   - `Shape.BoundBox` uses `.XLength`, `.YLength`, `.ZLength` and is READ-ONLY — NEVER assign to `.BoundBox`.\n"
            "   - NEVER add self-imposed `BoundBox` validation checks, `expected_bounding_box` checks, `assert`, or `raise ValueError(...)` dimension guards inside `build(doc, spec)`. An external Verifier node validates dimensions after execution.\n"
            "4. Implement EVERY geometric feature requested in `spec['description']` and `spec['params']`:\n"
            "   - For rectangular plates/brackets/boxes: anchor at `(0, 0, 0)` with `Part.makeBox(length, width, thickness)` and cut Z through-holes using `Part.makeCylinder(radius, thickness + 2.0, FreeCAD.Vector(x, y, -1.0), FreeCAD.Vector(0, 0, 1))`.\n"
            "   - For cylindrical pipes/tubes: read cylindrical parameters (`outer_diameter`, `inner_diameter`, `length`) rather than plate `width`/`thickness`. Create outer cylinder `Part.makeCylinder(outer_diameter / 2.0, length)` and cut inner bore extending past both ends: `Part.makeCylinder(inner_diameter / 2.0, length + 2.0, FreeCAD.Vector(0, 0, -1.0), FreeCAD.Vector(0, 0, 1))`.\n"
            "   - For cross-drilled holes perpendicular to a Z-axis pipe/cylinder (e.g. along X through midpoint `z = length / 2.0`): explicitly specify origin, span exceeding `outer_diameter`, and perpendicular axis vector: `Part.makeCylinder(r, outer_diameter + 4.0, FreeCAD.Vector(-(outer_diameter / 2.0 + 2.0), 0.0, length / 2.0), FreeCAD.Vector(1.0, 0.0, 0.0))`.\n"
            "5. Add the resulting shape to `doc` with `obj = doc.addObject('Part::Feature', 'ParametricPart')`, "
            "set `obj.Shape = shape`, call `doc.recompute()`, and `return obj`.\n"
            "6. Return ONLY the Python code (inside a single ```python block or plain Python, no prose).\n\n"
            f"PartSpec JSON:\n{spec.model_dump_json(indent=2)}\n\n"
            f"Past lessons to avoid:\n{lessons_text or 'None'}\n"
        )
        try:
            resp = model.invoke(prompt)
            raw_text = _coerce_response_text(getattr(resp, "content", resp))
            candidate = _extract_python_block(raw_text)
            _validate_cad_script(candidate)
            meta = self._record_call_info(
                operation="generate_cad_script",
                live_llm_used=True,
                llm_fallback=False,
                provider=prov,
                model=mod,
            )
            return {"script": candidate, **meta}
        except Exception as exc:
            meta = self._record_call_info(
                operation="generate_cad_script",
                live_llm_used=False,
                llm_fallback=True,
                provider=prov,
                model=mod,
                fallback_reason=f"{type(exc).__name__}: {exc}",
                error_class=type(exc).__name__,
            )
            return {"script": build_parametric_script(spec), **meta}

    def generate_cad_script(
        self,
        spec: PartSpec,
        lessons: list[dict[str, Any]] | None = None,
    ) -> str:
        """Generate a FreeCAD script implementing `build(doc, spec)`."""
        result = self.generate_cad_script_with_meta(spec=spec, lessons=lessons)
        return str(result["script"])

    def propose_repair(
        self,
        spec: PartSpec,
        current_script: str,
        errors: list[str],
        lessons: list[dict[str, Any]] | None = None,
        traceback_text: str = "",
    ) -> dict[str, Any]:
        """Produce a diagnostic error signature, fix note, patched script, and LLM telemetry."""
        error_text = "; ".join(errors) if errors else "Unknown verification failure"
        error_signature = error_text[:240]

        model, prov, mod, cfg_err = self._get_live_model()
        if self.mode == "live":
            if model is not None:
                lessons_text = "\n".join(
                    f"- {item.get('error_signature', '')}: {item.get('fix_note', '')}"
                    for item in (lessons or [])[:5]
                )
                tb_section = f"\nFull FreeCAD Traceback/Stderr:\n{traceback_text.strip()}\n" if traceback_text.strip() else ""
                prompt = (
                    "Repair this FreeCAD 1.1.4 Python script so `def build(doc, spec):` executes cleanly, "
                    "passes the AST security guard (only `FreeCAD`, `Part`, `math`; no `os`, `subprocess`, `shutil`, `eval`, `exec`), "
                    "and satisfies ALL features and dimensions in the PartSpec.\n"
                    "FreeCAD 1.1.4 Repair Rules:\n"
                    "- `FreeCAD.Vector` / `Base.Vector` uses LOWERCASE `.x`, `.y`, `.z` — NEVER `.X`, `.Y`, `.Z`.\n"
                    "- `Shape.BoundBox` uses `.XLength`, `.YLength`, `.ZLength` and is READ-ONLY — NEVER assign to `.BoundBox`.\n"
                    "- REMOVE any self-imposed `BoundBox` validation checks, `expected_bounding_box`, `assert`, or `raise ValueError(...)` guards inside `build(doc, spec)`.\n"
                    "- For cylindrical/pipe parts, read `outer_diameter`, `inner_diameter`, `length` (not plate `width`/`thickness`), extend inner bore from `z=-1.0` with height `length + 2.0`, "
                    "and cut cross-drilled holes perpendicular to the Z pipe axis along X: `Part.makeCylinder(r, span, FreeCAD.Vector(-span/2.0, 0.0, z), FreeCAD.Vector(1.0, 0.0, 0.0))`.\n"
                    f"PartSpec JSON:\n{spec.model_dump_json(indent=2)}\n"
                    f"Errors:\n{error_text}\n"
                    f"{tb_section}"
                    f"Past lessons:\n{lessons_text or 'None'}\n"
                    f"Current Script:\n```python\n{current_script}\n```\n"
                    "Return ONLY the fixed Python code."
                )
                try:
                    resp = model.invoke(prompt)
                    raw_text = _coerce_response_text(getattr(resp, "content", resp))
                    candidate = _extract_python_block(raw_text)
                    _validate_cad_script(candidate)
                    if candidate.strip() == current_script.strip():
                        raise ValueError("Live LLM repair returned an unchanged script.")
                    meta = self._record_call_info(
                        operation="propose_repair",
                        live_llm_used=True,
                        llm_fallback=False,
                        provider=prov,
                        model=mod,
                    )
                    return {
                        "error_signature": error_signature,
                        "fix_note": f"LLM ({prov}/{mod}) patched script for errors: {error_signature}",
                        "patched_script": candidate,
                        **meta,
                    }
                except Exception as exc:
                    meta = self._record_call_info(
                        operation="propose_repair",
                        live_llm_used=False,
                        llm_fallback=True,
                        provider=prov,
                        model=mod,
                        fallback_reason=f"{type(exc).__name__}: {exc}",
                        error_class=type(exc).__name__,
                    )
            else:
                meta = self._record_call_info(
                    operation="propose_repair",
                    live_llm_used=False,
                    llm_fallback=True,
                    provider=prov,
                    model=mod,
                    fallback_reason=cfg_err or "Live LLM model unavailable.",
                    error_class="ConfigurationError",
                )
        else:
            meta = self._record_call_info(
                operation="propose_repair",
                live_llm_used=False,
                llm_fallback=False,
                provider="mock",
                model="deterministic-mock",
            )

        # Deterministic repair: regenerate clean parametric build(doc, spec) matching PartSpec
        if "syntax" in error_text.lower() or "invalid syntax" in error_text.lower():
            fix_note = "Replaced syntactically invalid FreeCAD script with validated parametric build(doc, spec)."
        elif "expected" in error_text.lower() or "boundingbox" in error_text.lower():
            fix_note = "Aligned FreeCAD box/cylinder dimensions strictly to PartSpec params."
        else:
            fix_note = "Regenerated validated FreeCAD parametric script with safe boolean cut bounds."

        return {
            "error_signature": error_signature,
            "fix_note": fix_note,
            "patched_script": build_parametric_script(spec),
            **meta,
        }
