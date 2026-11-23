"""Orient discrete passives and align simple series/shunt networks on a signal spine."""
from collections import defaultdict
from dataclasses import replace
import re


def _ground(name):
    return bool(name and name.upper() in {"0", "GND", "AGND", "DGND", "PGND", "VSS", "GROUND"})


def _input(name):
    return bool(re.search(r"(?:^|_)(?:RF_?IN|VIN|INPUT|IN)(?:$|_)", name.upper()))


def _output(name):
    return bool(re.search(r"(?:^|_)(?:VOUT|OUTPUT|OUT)(?:$|_)", name.upper()))


def _rotate(x, y, angle):
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle]


def rotated_unit(unit, angle):
    if not angle:
        return unit
    pins = []
    for p in unit.pins:
        x, y = _rotate(p.x, p.y, angle)
        pins.append(replace(p, x=x, y=y, angle=(p.angle + angle) % 360))
    x1, y1, x2, y2 = unit.bounds
    xs, ys = zip(*(_rotate(x, y, angle) for x in (x1, x2) for y in (y1, y2)))
    return replace(unit, pins=pins, bounds=(min(xs), min(ys), max(xs), max(ys)))


def passive_placement(components, symbols, pin_nets):
    """Return rotations and optional (grid column, row) positions for a passive ladder."""
    rotations, ends, pins = {}, {}, {}
    for part in components:
        ref, lib_id = part["ref"], part["lib_id"]
        # Retain the symbol designer's orientation on switches, connectors and ICs.
        if not re.fullmatch(r"Device:(?:[RCLD](?:_.*)?|LED(?:_.*)?)", lib_id):
            continue
        symbol = symbols[lib_id]
        unit = symbol.units[1]
        if len(symbol.units) != 1 or len(unit.pins) != 2:
            continue
        a, b = unit.pins
        if (a.angle - b.angle) % 360 != 180 or (a.x != b.x and a.y != b.y):
            continue
        if (a.angle % 180 == 0 and a.y != b.y) or (a.angle % 180 == 90 and a.x != b.x):
            continue
        nets = [pin_nets.get((ref, p.number)) for p in (a, b)]
        if not all(nets) or nets[0] == nets[1]:
            continue
        ends[ref] = nets
        pins[ref] = dict(zip(nets, (a, b)))
        ground = next((n for n in nets if _ground(n)), None)
        if ground:
            rotations[ref] = (90 - pins[ref][ground].angle) % 360  # ground pin faces down
        else:
            left = next((n for n in nets if _input(n)), None)
            if left is None:
                left = next((n for n in nets if not _output(n) and pins[ref][n].name.upper() in {"A", "ANODE"}), None)
            left = left or next((n for n in nets if not _output(n)), nets[0])
            rotations[ref] = (-pins[ref][left].angle) % 360

    ports = [part for part in components if part["ref"] not in ends]
    port = None
    if len(ports) == 1 and ends:
        candidate = ports[0]
        sym = symbols[candidate["lib_id"]]
        pp = sym.units[1].pins
        if (candidate["lib_id"].startswith(("Connector:", "Connector_Generic:")) and len(sym.units) == 1
                and pp and len({p.angle for p in pp}) == 1 and pp[0].angle in (0, 180)
                and any(_input(pin_nets.get((candidate["ref"], p.number), "")) for p in pp)):
            port = candidate
    if ports and port is None:
        return rotations, {}
    backbone, shunts = defaultdict(list), defaultdict(list)
    for ref, (a, b) in ends.items():
        if _ground(a) or _ground(b):
            if _ground(a) and _ground(b):
                return rotations, {}
            shunts[b if _ground(a) else a].append(ref)
        else:
            backbone[a].append((ref, b))
            backbone[b].append((ref, a))
    tips = [n for n, edges in backbone.items() if len(edges) == 1]
    if len(tips) != 2 or any(len(e) > 2 for e in backbone.values()) or shunts.keys() - backbone.keys():
        return rotations, {}
    current = min(tips, key=lambda n: (not _input(n), _output(n), n in shunts, n))
    positions, chain_rotations = {}, {}
    col, previous = 0, None
    while True:
        for ref in sorted(shunts.get(current, ())):
            positions[ref] = (col, 1)
            col += 1
        onward = [(ref, n) for ref, n in backbone[current] if ref != previous]
        if not onward:
            break
        ref, following = onward[0]
        positions[ref] = (col, 0)
        chain_rotations[ref] = (-pins[ref][current].angle) % 360
        col += 1
        previous, current = ref, following
    if len(positions) != len(ends):
        return rotations, {}
    # A tapped resistor string reads naturally from the input at the top to ground.
    if (port is None and len(shunts) == 1 and current in shunts and len(shunts[current]) == 1
            and all(p["lib_id"] in {"Device:R", "Device:R_US"} for p in components)):
        positions = {ref: (0, i) for i, ref in enumerate(positions)}
        chain_rotations = {ref: (angle + 270) % 360 for ref, angle in chain_rotations.items()}
    rotations.update(chain_rotations)
    if port:
        pins = symbols[port["lib_id"]].units[1].pins
        # Face the header into the circuit. Keep the actual numbered pads and nets.
        rotations[port["ref"]] = (180 - pins[0].angle) % 360
        positions = {ref: (col + 1, row) for ref, (col, row) in positions.items()}
        positions[port["ref"]] = (0, 0)
    return rotations, positions
