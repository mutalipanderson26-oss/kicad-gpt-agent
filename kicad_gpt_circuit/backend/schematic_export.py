"""Write a native, single-sheet KiCad 9 drawing from the same validated connectivity plan."""
from __future__ import annotations

from collections import defaultdict
from heapq import heappop, heappush
import math
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from netlist_export import quote
from netlist_plan import find_symbol_dir
from passive_layout import passive_placement, rotated_unit
from schematic_symbols import load_symbol


GRID = 1.27
# Pin angles point into the symbol in library coordinates (+Y up).
OUTWARD = {0: (-1, 0), 90: (0, 1), 180: (1, 0), 270: (0, -1)}
LABEL_ANGLE = {(-1, 0): 180, (1, 0): 0, (0, 1): 270, (0, -1): 90}


def _id(*parts):
    return str(uuid5(NAMESPACE_URL, "urn:kicad-agent:" + repr(parts)))


def _point(x, y):
    return round(x, 5), round(y, 5)


def _xy(point):
    return " ".join(f"{n:.5f}".rstrip("0").rstrip(".") or "0" for n in point)


def _grid_up(x):
    return round(math.ceil(x / GRID - 1e-8) * GRID, 5)


def _pin_offset(pin, rotation=0, mirror_y=False):
    """Convert a library terminal position to a sheet-coordinate offset."""
    x, y = pin.x, pin.y
    for _ in range((rotation % 360) // 90):
        x, y = -y, x
    return _point(-x if mirror_y else x, -y)


def _instance(component, unit, geom, origin, fields, sheet, *, rotation=0, mirror_y=False, centered=False):
    ref = component["ref"]
    uid = (str(uuid5(NAMESPACE_URL, "urn:kicad-agent:component:" + ref)) if unit == 1
           else _id("unit", ref, unit))
    pos = _xy(origin)
    mirror = "(mirror y)" if mirror_y else ""
    lines = [f'(symbol (lib_id {quote(component["lib_id"])}) (at {pos} {rotation}) {mirror} (unit {unit})',
             f'(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "{uid}")']
    for name, value, yoff in [("Reference", ref, 0), ("Value", component["value"], 2.54)]:
        hidden = "(hide yes)" if name == "Reference" and ref.startswith("#") else ""
        at = _xy(_point(fields[0], fields[1] + yoff))
        justify = "" if centered else "(justify left)"
        lines.append(f'(property "{name}" {quote(value)} (at {at} {rotation % 180}) '
                     f'(effects (font (size 1.27 1.27)) {justify} {hidden}))')
    for name in ["Footprint", "Datasheet", "Description"]:
        value = component.get("footprint", "") if name == "Footprint" else geom.properties.get(name, "")
        lines.append(f'(property "{name}" {quote(value)} (at {pos} 0) '
                     '(effects (font (size 1.27 1.27)) (hide yes)))')
    for number in sorted({p.number for p in geom.units[unit].pins}):
        lines.append(f'(pin {quote(number)} (uuid "{_id("pin", ref, unit, number)}"))')
    lines.append(f'(instances (project "design" (path "/{sheet}" (reference {quote(ref)}) (unit {unit})))) )')
    return "\n".join(lines)


def _sheet_size(width, height):
    for name, w, h in [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420),
                       ("A1", 841, 594), ("A0", 1189, 841)]:
        if width <= w and height <= h:
            return f'(paper "{name}")', w, h
    return f'(paper "User" {math.ceil(width)} {math.ceil(height)})', width, height


def _tiles(components, symbols, pin_nets, rotations):
    tiles = []
    for comp in components:
        symbol = symbols[comp["lib_id"]]
        for index, unit in symbol.units.items():
            unit = rotated_unit(unit, rotations.get(comp["ref"], 0))
            xmin, ymin, xmax, ymax = unit.bounds
            top_pin = any(pin.angle == 270 for pin in unit.pins)
            left = xmax + 2.54 if top_pin else xmin
            top = -1.27 if top_pin else -ymax - 6.35
            text_width = 1.35 * max(len(comp["ref"]) + 2, len(comp["value"]))
            outline = (min(xmin, left), min(-ymax, top - 1),
                       max(xmax, left + text_width), max(-ymin, top + 3.8))
            margins = [5.08] * 4
            for pin in unit.pins:
                net = pin_nets.get((comp["ref"], pin.number))
                if net:
                    side = {0: 0, 90: 3, 180: 2, 270: 1}[pin.angle]
                    margins[side] = max(margins[side], 5.08 + 1.1 * len(net))
            x1, y1, x2, y2 = outline
            bounds = (x1-margins[0], y1-margins[1], x2+margins[2], y2+margins[3])
            tiles.append((comp, index, unit, (left, top, text_width), bounds))
    # Put the larger functional blocks first and keep units of each reference together.
    tiles.sort(key=lambda t: (-sum(len(u.pins) for u in symbols[t[0]["lib_id"]].units.values()),
                              -sum(p.angle == 180 for u in symbols[t[0]["lib_id"]].units.values() for p in u.pins),
                              t[0]["ref"], t[1]))
    return tiles


def _layout(tiles, positions, pin_nets):
    columns = math.ceil(math.sqrt(len(tiles)))
    cells = [positions[t[0]["ref"]] if positions else (i % columns, i // columns)
             for i, t in enumerate(tiles)]
    offsets = [(0, 0)] * len(tiles)
    if positions:
        header_index = next((i for i, t in enumerate(tiles) if t[0]["lib_id"].startswith(
            ("Connector:", "Connector_Generic:"))), None)
        if header_index is not None:
            header = tiles[header_index]
            series = min((t for t in tiles if t is not header and positions[t[0]["ref"]][1] == 0),
                         key=lambda t: positions[t[0]["ref"]][0])
            left_pin = next(p for p in series[2].pins if p.angle == 0)
            net = pin_nets[series[0]["ref"], left_pin.number]
            for pin in header[2].pins:
                if pin_nets.get((header[0]["ref"], pin.number)) == net:
                    offsets[header_index] = (0, pin.y - left_pin.y)
                    break
    # Use a shared origin on each row/column. Centering each symbol's text box
    # independently would offset pins as soon as one component has a longer value.
    def axis_centers(axis, margin, label_block):
        count = max(cell[axis] for cell in cells) + 1
        before, after = [0] * count, [0] * count
        for cell, tile, offset in zip(cells, tiles, offsets):
            idx, bounds = cell[axis], tile[4]
            before[idx] = max(before[idx], _grid_up(-bounds[axis] - offset[axis]))
            after[idx] = max(after[idx], _grid_up(bounds[axis + 2] + offset[axis]))
        gap = GRID * (4 if positions else 8)
        centers = []
        cursor = 0
        for low, high in zip(before, after):
            centers.append(cursor + low)
            cursor += low + high + gap
        span = cursor - gap
        return centers, span, span + 2 * margin + label_block

    xs, width, needed_w = axis_centers(0, 15, 0)
    ys, height, needed_h = axis_centers(1, 15, 18)
    paper, w, h = _sheet_size(needed_w, needed_h)
    left, top = (w - width) / 2, (h - 18 - height) / 2
    return paper, [(_grid_up(left + xs[c] + dx), _grid_up(top + ys[r] + dy))
                   for (c, r), (dx, dy) in zip(cells, offsets)]


def _label(name, pos, outward):
    angle = LABEL_ANGLE[outward]
    justify = "right" if angle in (180, 270) else "left"
    return (f'(global_label {quote(name)} (shape passive) (at {_xy(pos)} {angle}) '
            f'(effects (font (size 1 1)) (justify {justify})) (uuid "{_id("label", name, pos)}"))')


def _wire(name, p, q):
    return (f'(wire (pts (xy {_xy(p)}) (xy {_xy(q)})) (stroke (width 0) (type default)) '
            f'(uuid "{_id("wire", name, p, q)}"))')


def _path(start, tree, blocked, limits, initial_direction=None, arrival=None, near=None):
    """Route to the first reachable tree contact, charging for bends and tight clearances."""
    if start in tree:
        return [start]
    xmin, ymin, xmax, ymax = limits
    arrival = arrival or {}
    near = near or set()
    # A directly visible pin-aligned segment takes precedence over a dogleg.
    def aligned(goal):
        x, y = start
        if x != goal[0] and y != goal[1]:
            return None
        direction = ((goal[0] > x) - (goal[0] < x), (goal[1] > y) - (goal[1] < y))
        if initial_direction is not None and direction != initial_direction:
            return None
        if goal in arrival and direction != arrival[goal]:
            return None
        steps = abs(goal[0] - x) + abs(goal[1] - y)
        if any((x + direction[0]*i, y + direction[1]*i) in blocked for i in range(1, steps)):
            return None
        return [(x + direction[0]*i, y + direction[1]*i) for i in range(steps + 1)]
    distance = lambda p, q: abs(p[0] - q[0]) + abs(p[1] - q[1])
    goals = sorted(tree, key=lambda p: (distance(start, p), p))
    for goal in goals:
        segment = aligned(goal)
        if segment is not None:
            return segment

    # A bounding-box distance remains admissible as a branching net grows.
    xs, ys = zip(*tree)
    xlo, xhi, ylo, yhi = min(xs), max(xs), min(ys), max(ys)
    def estimate(p):
        return max(xlo-p[0], p[0]-xhi, 0) + max(ylo-p[1], p[1]-yhi, 0)
    prev = initial_direction or (0, 0)
    queue = [(estimate(start), 0, 0, start, prev)]
    dist, parent = {(start, prev): 0}, {}
    while queue:
        _, _, cost, pos, prev = heappop(queue)
        state = (pos, prev)
        if cost != dist[state]:
            continue
        if pos in tree:
            result = [pos]
            while state in parent:
                state = parent[state]
                result.append(state[0])
            return result[::-1]
        for dx, dy in OUTWARD.values():
            direction = (dx, dy)
            if direction == (-prev[0], -prev[1]):
                continue
            x, y = pos[0] + dx, pos[1] + dy
            q = (x, y)
            if not (xmin <= x <= xmax and ymin <= y <= ymax) or (q in blocked and q not in tree):
                continue
            bend = prev != (0, 0) and prev != direction
            cost_next = (cost + 1 + 7*bend + (2 if q in near else 0)
                         + (4 if bend and pos in near else 0)
                         + (2 if min(x-xmin, xmax-x, y-ymin, ymax-y) < 2 else 0)
                         + (5 if q in arrival and arrival[q] != direction else 0))
            new_state = (q, direction)
            if cost_next < dist.get(new_state, math.inf):
                dist[new_state] = cost_next
                parent[new_state] = state
                h = estimate(q)
                heappush(queue, (cost_next + h, h, cost_next, q, direction))
    return None


def _small_routes(contacts, boxes):
    def grid(p):
        return tuple(round(n / GRID) for n in p)

    def mm(p):
        return _point(p[0] * GRID, p[1] * GRID)

    def move(p, direction, steps=1):
        return p[0] + direction[0]*steps, p[1] + direction[1]*steps

    def label_body(name, p, direction):
        # Include the height of the text, not just its baseline.
        width = math.ceil(len(name) * 1.05 / GRID) + 2
        cross = (-direction[1], direction[0])
        return {move(move(p, direction, d), cross, k) for d in range(1, width + 1) for k in (-1, 0, 1)}

    def halo(points):
        return {move(p, d) for p in points for d in OUTWARD.values()} - points

    def separation(p, q):
        return abs(p[0] - q[0]) + abs(p[1] - q[1])

    all_contacts = [c for group in contacts.values() for c in group]
    if not all_contacts or len(all_contacts) > 48 or not all(mm(grid(p)) == p for c in all_contacts for p in c[:2]):
        return [], set()
    static = set()
    for x1, y1, x2, y2 in boxes:
        for x in range(math.ceil(x1/GRID - 0.45), math.floor(x2/GRID + 0.45) + 1):
            for y in range(math.ceil(y1/GRID - 0.45), math.floor(y2/GRID + 0.45) + 1):
                static.add((x, y))
    for pin, end, direction in all_contacts:
        p, q = grid(pin), grid(end)
        static.update(move(p, direction, d) for d in range(separation(p, q) + 1))
    ends_by_name = {name: {grid(end): direct for _, end, direct in group} for name, group in contacts.items()}
    xs, ys = zip(*(p for ends in ends_by_name.values() for p in ends))
    limits = min(xs)-12, min(ys)-12, max(xs)+12, max(ys)+12

    def attach_label(name, tree, blocked):
        # Prefer a horizontal label growing into empty space, with a short vertical
        # spur if the anchor lies inside a horizontal run. Never hide a wire under text.
        cx = (min(p[0] for p in tree) + max(p[0] for p in tree)) / 2
        cy = (min(p[1] for p in tree) + max(p[1] for p in tree)) / 2
        anchors = sorted(tree, key=lambda p: (abs(p[0]-cx) + abs(p[1]-cy), p))
        options = [(0, (0,-1), (1,0)), (0, (0,-1), (-1,0))]
        options.extend((2, spur, horizontal)
                       for spur in ((0,-1), (0,1)) for horizontal in ((1,0),(-1,0)))
        options.extend([(0, (0,-1), (0,-1)), (0, (0,1), (0,1))])
        for length, spur, direction in options:
            for p in anchors:
                tail = [move(p, spur, d) for d in range(1, length + 1)]
                pos = tail[-1] if tail else p
                area = label_body(name, pos, direction)
                if any(cell in blocked or cell in tree for cell in tail):
                    continue
                if not area.isdisjoint(blocked) or not area.isdisjoint(tree):
                    continue
                return [p, *tail], pos, direction, area
        return None

    def route(name, blocked, near):
        ends = ends_by_name[name]
        tree, graph = set(), defaultdict(set)
        def join(path):
            for a, b in zip(path, path[1:]):
                graph[a].add(b)
                graph[b].add(a)
            tree.update(path)
        # A pair that faces each other makes a natural trunk for later taps.
        def trunk_score(pair):
            a, b = pair
            dx = (b[0] > a[0]) - (b[0] < a[0])
            dy = (b[1] > a[1]) - (b[1] < a[1])
            facing = ends[a] == (dx,dy) and ends[b] == (-dx,-dy)
            return (not facing, separation(a,b), a,b)
        ordered = sorted(ends)
        pairs = [(a,b) for i,a in enumerate(ordered) for b in ordered[i+1:]]
        first, second = min(pairs, key=trunk_score) if pairs else (ordered[0], ordered[0])
        tree.add(first)
        todo = set(ends) - tree
        while todo:
            start = second if second in todo else min(todo, key=lambda p: (min(separation(p,q) for q in tree),p))
            # Routing may touch an existing terminal orthogonally. Prefer its pin axis.
            arrival = {p:(-d[0],-d[1]) for p,d in ends.items() if p in tree and not graph.get(p)}
            path = _path(start, tree, blocked, limits, ends[start], arrival, near)
            if path is None:
                return None
            join(path)
            todo -= tree
        label = attach_label(name, tree, blocked)
        if label is None:
            return None
        tail, anchor, direction, area = label
        join(tail)
        # A label on the middle of a straight segment needs an explicit wire endpoint.
        stops = set(ends) | {anchor}
        for p, ns in graph.items():
            if len(ns) != 2 or (len({q[0] for q in ns}) > 1 and len({q[1] for q in ns}) > 1):
                stops.add(p)
        elements = []
        for p in sorted(stops):
            for q in sorted(graph[p]):
                prev = p
                while q not in stops:
                    prev, q = q, next(n for n in graph[q] if n != prev)
                if p < q:
                    elements.append(_wire(name, mm(p), mm(q)))
            if len(graph[p]) + (p in ends) >= 3:
                elements.append(f'(junction (at {_xy(mm(p))}) (diameter 0) (color 0 0 0 0) '
                                f'(uuid "{_id("junction", name, p)}"))')
        elements.append(_label(name, mm(anchor), direction))
        return elements, tree | area

    # Only reserve per-pin label space for nets that actually need the labelled-stub fallback.
    # If a route fails, retry the rest with that net's real labels included as obstacles.
    fallback = {name for name, ends in ends_by_name.items() if len(ends) < 2}
    # Route signal paths before a common rail can separate its endpoints.
    rails = {"GND", "AGND", "DGND", "PGND", "VSS", "VDD", "VCC", "0V", "0"}
    order = sorted(ends_by_name, key=lambda n:(n.strip("/").upper() in rails, len(ends_by_name[n]), n))
    while True:
        blocked = static.copy()
        for name in fallback:
            for p, d in ends_by_name[name].items():
                blocked.update(label_body(name, p, d))
        parts, routed, failed = [], set(), set()
        near = halo(blocked)
        for name in order:
            if name in fallback:
                continue
            result = route(name, blocked, near)
            if result is None:
                failed.add(name)
            else:
                elements, occupied = result
                parts.extend(elements)
                blocked.update(occupied)
                near.update(halo(occupied))
                routed.add(name)
        if not failed:
            return parts, routed
        fallback.update(failed)


def export_schematic(plan, output_dir, *, symbol_dir=None) -> Path:
    output_dir = Path(output_dir)
    components = plan["components"]
    if not components:
        raise ValueError("Cannot draw a schematic without components.")
    stock = find_symbol_dir(symbol_dir) if any(not c["lib_id"].startswith("ProjectCustom:")
                                               for c in components) else output_dir
    symbols = {lib_id: load_symbol(lib_id, stock, output_dir)
               for lib_id in sorted({c["lib_id"] for c in components})}
    pin_nets = {(p["ref"], p["pin"]): n["name"] for n in plan["nets"] for p in n["nodes"]}
    from am_sync_layout import write_sync_receiver_if_matched
    receiver = write_sync_receiver_if_matched(components, symbols, pin_nets, stock, output_dir)
    if receiver is not None:
        return receiver
    from envelope_layout import write_envelope_if_matched
    envelope = write_envelope_if_matched(components, symbols, pin_nets, stock, output_dir)
    if envelope is not None:
        return envelope
    rotations, positions = passive_placement(components, symbols, pin_nets)
    tiles = _tiles(components, symbols, pin_nets, rotations)
    paper, origins = _layout(tiles, positions, pin_nets)
    sheet = _id("sheet", "design")
    elements = [f'(kicad_sch (version 20250114) (generator "kicad_agent") (uuid "{sheet}") {paper}',
                "(lib_symbols", *(s.definition for s in symbols.values()), ")"]
    boxes, seen_pairs = [], set()
    contacts = defaultdict(list)
    for (comp, unit, part, (fx, fy, tw), _), origin in zip(tiles, origins):
        ref = comp["ref"]
        x, y = origin
        fields = _point(x+fx, y+fy)
        elements.append(_instance(comp, unit, symbols[comp["lib_id"]], origin, fields, sheet,
                                  rotation=rotations.get(ref, 0)))
        x1, y1, x2, y2 = part.bounds
        boxes.extend([(x+x1, y-y2, x+x2, y-y1), (x+fx-1, y+fy-1, x+fx+tw, y+fy+3.6)])
        stacked = defaultdict(list)
        for pin in part.pins:
            stacked[_point(x + pin.x, y - pin.y)].append(pin)
        for pos, pins in stacked.items():
            names = {pin_nets.get((ref, pin.number)) for pin in pins}
            if len(names) > 1:
                nums = ", ".join(pin.number for pin in pins)
                raise ValueError(f"{ref} stacked symbol pins {nums} must share the same net or all be unconnected.")
            name = names.pop()
            if name is None:
                continue
            seen_pairs.update((ref,pin.number) for pin in pins)
            pin = next((p for p in pins if not p.hidden), pins[0])
            outward = OUTWARD[pin.angle]
            end = _point(pos[0] + 2.54*outward[0], pos[1] + 2.54*outward[1])
            contacts[name].append((pos, end, outward))
            elements.append(_wire(name, pos, end))
    missing = set(pin_nets) - seen_pairs
    if missing:
        raise ValueError(f"Pins absent from the normal KiCad symbol representation: {sorted(missing)}")
    wires, routed = _small_routes(contacts, boxes)
    elements.extend(wires)
    for name, group in contacts.items():
        if name not in routed:
            elements.extend(_label(name, end, outward) for _, end, outward in group)
    elements.extend(['(sheet_instances (path "/" (page "1")))', "(embedded_fonts no)", ")"])
    dest = output_dir / "design.kicad_sch"
    dest.write_text("\n".join(elements) + "\n", encoding="utf-8")
    return dest
