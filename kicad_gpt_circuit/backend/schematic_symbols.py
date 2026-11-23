"""Embed native KiCad symbols and expose the terminal positions of their normal units."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re

from circuit_validation.netlist.sexpr_parser import parse_sexpr
from netlist_export import CUSTOM_LIBRARY, quote
from netlist_plan import _STRUCTURE, _children, _index_library, _library_path, _split_id


@dataclass(frozen=True)
class PinGeometry:
    number: str
    name: str
    x: float
    y: float
    angle: int
    hidden: bool
    type: str


@dataclass
class UnitGeometry:
    pins: list[PinGeometry]
    bounds: tuple[float, float, float, float]


@dataclass
class SymbolGeometry:
    lib_id: str
    definition: str
    units: dict[int, UnitGeometry]
    properties: dict[str, str]


def _fields(text):
    """Split direct child forms while retaining KiCad's quoted vs. unquoted tokens."""
    depth = 0
    for match in _STRUCTURE.finditer(text):
        value = match.group()
        if value == "(":
            if depth == 1:
                start = match.start()
            depth += 1
        elif value == ")":
            depth -= 1
            if depth == 1:
                field = text[start:match.end()]
                yield parse_sexpr(field), field


def _merged_fields(lib_id, path, part):
    text, spans = _index_library(path, path.stat().st_mtime_ns)
    ancestry = {}
    name = part
    while name:
        if name in ancestry or name not in spans:
            raise ValueError(f"{lib_id}: invalid inheritance chain at {name!r}")
        fields = list(_fields(text[slice(*spans[name])]))
        ancestry[name] = fields
        name = next((form[1] for form, _ in fields if form[0] == "extends"), None)

    metadata, geometry, properties = {}, {}, {}
    for ancestor, fields in reversed(ancestry.items()):
        for form, raw in fields:
            kind = form[0]
            if kind == "symbol":
                # Native unit names contain the *unqualified* part name and two indices.
                match = re.fullmatch(re.escape(ancestor) + r"_(\d+)_(\d+)", form[1])
                if not match:
                    raise ValueError(f"{lib_id}: unsupported unit name {form[1]!r}")
                unit, variant = map(int, match.groups())
                new_name = f"{part}_{unit}_{variant}"
                pos = re.match(r'^\(\s*symbol\s+"(?:\\.|[^"\\])*"', raw).end()
                geometry[unit, variant] = form, "(symbol " + quote(new_name) + raw[pos:]
            elif kind == "property":
                properties[form[1]] = form[2]
                metadata[(kind, form[1])] = raw
            elif kind != "extends":
                metadata[kind] = raw
    # Write unit definitions after metadata, as KiCad does in cached lib_symbols.
    raw_fields = [*metadata.values(), *(raw for _, raw in geometry.values())]
    return geometry, properties, "(symbol " + quote(lib_id) + "\n" + "\n".join(raw_fields) + "\n)"


def _graphic_points(form):
    kind = form[0]
    if kind in {"polyline", "bezier"}:
        for pts in _children(form, "pts"):
            for point in _children(pts, "xy"):
                yield float(point[1]), float(point[2])
    elif kind == "circle":
        center = _children(form, "center")[0]
        radius = float(_children(form, "radius")[0][1])
        x, y = float(center[1]), float(center[2])
        yield x - radius, y - radius
        yield x + radius, y + radius
    elif kind == "arc":
        # The extremum of a curved outline can fall between its three control points.
        coordinates = [(float(p[1]), float(p[2]))
                       for tag in ("start", "mid", "end") for p in _children(form, tag)]
        yield from coordinates
        if len(coordinates) != 3:
            return
        (x0, y0), (x1, y1), (x2, y2) = coordinates
        ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
        det = 2 * (ax * by - ay * bx)
        if abs(det) < 1e-12:
            return
        norm_a, norm_b = ax * ax + ay * ay, bx * bx + by * by
        cx = x0 + (by * norm_a - ay * norm_b) / det
        cy = y0 + (ax * norm_b - bx * norm_a) / det
        start, mid, end = [math.atan2(y - cy, x - cx) for x, y in coordinates]
        if (mid - start) % math.tau > (end - start) % math.tau:
            start, end = end, start
        radius = math.hypot(x0 - cx, y0 - cy)
        for angle in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
            if (angle - start) % math.tau <= (end - start) % math.tau:
                yield cx + radius * math.cos(angle), cy + radius * math.sin(angle)
    elif kind in {"rectangle", "text", "text_box"}:
        for tag in ("start", "mid", "end", "at"):
            for point in _children(form, tag):
                yield float(point[1]), float(point[2])


def load_symbol(lib_id: str, symbol_dir: Path, custom_dir: Path) -> SymbolGeometry:
    """Resolve extends and combine common unit 0 and normal representation 1 for each unit.

    Coordinates are symbol-local millimetres with +Y up. The contact point is at
    the outer end of a pin. Coincident and hidden pins retain their own numbers.
    """
    lib, part = _split_id(lib_id)
    path = _library_path(custom_dir if lib == CUSTOM_LIBRARY else symbol_dir, lib)
    geometry, properties, definition = _merged_fields(lib_id, path, part)
    unit_count = max((unit for unit, variant in geometry), default=1)
    units = {}
    for index in range(1, max(1, unit_count) + 1):
        pins, points = [], []
        for (unit, variant), (form, _) in geometry.items():
            if unit not in (0, index) or variant not in (0, 1):
                continue
            for shape in form[2:]:
                if not isinstance(shape, list):
                    continue
                if shape[0] != "pin":
                    points.extend(_graphic_points(shape))
                    continue
                at = _children(shape, "at")[0]
                x, y, angle = float(at[1]), float(at[2]), int(float(at[3])) % 360
                hidden = "hide" in shape or ["hide", "yes"] in shape
                pins.append(PinGeometry(
                    _children(shape, "number")[0][1], _children(shape, "name")[0][1],
                    x, y, angle, hidden, shape[1],
                ))
                length = float(_children(shape, "length")[0][1])
                radians = math.radians(angle)
                points.extend([(x, y), (x + length * math.cos(radians), y + length * math.sin(radians))])
        if not points:
            points = [(-1.27, -1.27), (1.27, 1.27)]
        xs, ys = zip(*points)
        units[index] = UnitGeometry(pins, (min(xs), min(ys), max(xs), max(ys)))
    return SymbolGeometry(lib_id, definition, units, properties)
