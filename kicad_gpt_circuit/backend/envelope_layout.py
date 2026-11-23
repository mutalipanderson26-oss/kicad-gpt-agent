"""Draw a series capacitor/positive diode detector with a parallel RC load."""
from schematic_symbols import load_symbol
from schematic_export import _id, _instance, _label, _pin_offset, _point, _wire, _xy


def _roles(components, symbols, pin_nets):
    if len(components) != 6 or len(pin_nets) != 12 or len(set(pin_nets.values())) != 4:
        return None
    groups = {"capacitor": [], "resistor": [], "diode": [], "port": []}
    for comp in components:
        lib_id = comp["lib_id"]
        geom = symbols[lib_id]
        if set(geom.units) != {1} or len(geom.units[1].pins) != 2:
            return None
        pins = geom.units[1].pins
        mapping = {pin_nets.get((comp["ref"], p.number)): p for p in pins}
        if None in mapping or len(mapping) != 2:
            return None
        lib, name = lib_id.split(":", 1)
        if lib == "Device" and name in {"C", "C_Small", "C_Polarized", "C_Polarized_Small"}:
            kind = "capacitor"
        elif lib == "Device" and name in {"R", "R_Small", "R_US", "R_Small_US"}:
            kind = "resistor"
        elif {p.name.upper() for p in pins} == {"A", "K"}:
            kind = "diode"
        elif lib.startswith("Connector"):
            kind = "port"
        else:
            return None
        groups[kind].append((comp, mapping))
    if [len(groups[k]) for k in ("capacitor", "resistor", "diode", "port")] != [2, 1, 1, 2]:
        return None
    diode, = groups["diode"]
    resistor, = groups["resistor"]
    polarized_nets = {p.name.upper(): n for n, p in diode[1].items()}
    anode, output = polarized_nets["A"], polarized_nets["K"]
    if output not in resistor[1]:
        return None
    ground = next(n for n in resistor[1] if n != output)
    shunt = [item for item in groups["capacitor"] if set(item[1]) == {output, ground}]
    series = [item for item in groups["capacitor"] if anode in item[1]]
    if len(shunt) != 1 or len(series) != 1:
        return None
    input_net = next(n for n in series[0][1] if n != anode)
    if len({anode, output, ground, input_net}) != 4:
        return None
    inlet = [item for item in groups["port"] if set(item[1]) == {input_net, ground}]
    outlet = [item for item in groups["port"] if set(item[1]) == {output, ground}]
    if len(inlet) != 1 or len(outlet) != 1:
        return None
    for _, mapping in (inlet[0], outlet[0]):
        if any(p.name.casefold() in {"ext", "shield"} and n != ground for n, p in mapping.items()):
            return None
    return (inlet[0], series[0], diode, shunt[0], resistor, outlet[0]), (input_net, anode, output, ground)


def _outward(pin, rotation, mirror_y):
    # Library pin angles point inwards in the library's +Y-up coordinates.
    dx, dy = {0: (-1, 0), 90: (0, -1), 180: (1, 0), 270: (0, 1)}[(pin.angle + rotation) % 360]
    return (-dx if mirror_y else dx, -dy)


def write_envelope_if_matched(components, symbols, pin_nets, stock, output_dir):
    match = _roles(components, symbols, pin_nets)
    if not match:
        return None
    roles, (input_net, anode, output, ground) = match
    sheet = _id("sheet", "design")
    # Order follows the signal path. Each pair identifies the first and second terminal electrically.
    connections = [(input_net, ground), (input_net, anode), (anode, output),
                   (output, ground), (output, ground), (output, ground)]
    x_positions = [63.50, 100.33, 133.35, 165.10, 194.31, 229.87]
    signal_y, shunt_y, ground_y = 81.28, 101.60, 120.65
    # This compact drawing has fixed bays. The general layout measures and expands
    # its sheet for longer names or large symbols that would not fit those bays.
    widths = [max(len(c["ref"]), len(c["value"])) * 1.55 + 1.27 for c, _ in roles]
    previous_right = 10.16
    for i in (0, 1, 2, 5):
        left, right = x_positions[i] - widths[i] / 2, x_positions[i] + widths[i] / 2
        if left < previous_right + 2.54 or right > 285.75:
            return None
        previous_right = right
    for i in (3, 4):
        if x_positions[i] + 5.08 + widths[i] > x_positions[i + 1] - 3.81:
            return None
    label_columns = (77.47, 109.22, 204.47, 285.75)
    for start, end, name in zip(label_columns, label_columns[1:], (input_net, anode, output)):
        if start + len(name) * 1.5 + 5.08 > end:
            return None
    if 179.07 + len(ground) * 1.5 + 5.08 > 285.75:
        return None
    if any(max(abs(v) for v in symbols[c["lib_id"]].units[1].bounds) > 8.89 for c, _ in roles):
        return None
    instances, terminals = [], []
    for i, ((comp, mapping), (first, second), x) in enumerate(zip(roles, connections, x_positions)):
        port = i in (0, 5)
        shunt = i in (3, 4)
        first_dir = (1, 0) if i == 0 else (0, -1) if shunt else (-1, 0)
        origin_y = shunt_y if shunt else signal_y
        transforms = [(r, mirror) for mirror in ([False, True] if port else [False]) for r in (0, 90, 180, 270)]
        for rotation, mirror in transforms:
            p, q = mapping[first], mapping[second]
            a, b = _pin_offset(p, rotation, mirror), _pin_offset(q, rotation, mirror)
            d1, d2 = _outward(p, rotation, mirror), _outward(q, rotation, mirror)
            if d1 != first_dir:
                continue
            if port:
                if d2 not in ((0, 1), d1) or b[1] <= a[1]:
                    continue
            elif d2 != (-d1[0], -d1[1]) or (a[0] != b[0] if shunt else a[1] != b[1]):
                continue
            if not shunt:
                origin_y = signal_y - a[1]
            origin = _point(x, origin_y)
            pts = {first: _point(x + a[0], origin_y + a[1]), second: _point(x + b[0], origin_y + b[1])}
            terminals.append((pts, d2))
            fields = _point(x + 5.08 + widths[i] / 2, origin_y - 1.27) if shunt else _point(x, signal_y - 8.89)
            instances.append(_instance(comp, 1, symbols[comp["lib_id"]], origin, fields, sheet, rotation=rotation,
                                       mirror_y=mirror, centered=True))
            break
        else:
            # Symbols with unusual physical terminal arrangements still use the general renderer.
            return None

    gnd = None
    definitions = list(symbols.values())
    if ground == "GND":
        try:
            gnd = load_symbol("power:GND", stock, output_dir)
        except (ValueError, FileNotFoundError):
            # A private stock library may omit power:GND. The labelled rail alone
            # carries the same connectivity and net name.
            pass
    if gnd is not None:
        definitions.append(gnd)
    elements = [f'(kicad_sch (version 20250114) (generator "kicad_agent") (uuid "{sheet}") (paper "A4")',
                "(lib_symbols", *(g.definition for g in definitions), ")", *instances]
    pin = [t[0] for t in terminals]

    def wire(net, *points):
        elements.extend(_wire(net, p, q) for p, q in zip(points, points[1:]) if p != q)

    def dot(net, point):
        elements.append(f'(junction (at {_xy(point)}) (diameter 0) (color 0 0 0 0) '
                        f'(uuid "{_id("junction", net, point)}"))')

    # Global labels preserve the names of even the intermediate nets on readback.
    # Attach them on short vertical branches above the uninterrupted signal line.
    for name, start, stop, label_x, branches in (
        (input_net, pin[0][input_net], pin[1][input_net], 77.47, []),
        (anode, pin[1][anode], pin[2][anode], 109.22, []),
        (output, pin[2][output], pin[5][output], 204.47, [pin[3][output], pin[4][output]]),
    ):
        tap = (label_x, signal_y)
        raised = _point(label_x, signal_y - 3.81)
        junctions = [tap, *((p[0], signal_y) for p in branches)]
        wire(name, start, *sorted(junctions), stop)
        wire(name, tap, raised)
        elements.append(_label(name, raised, (1, 0)))
        for point in junctions:
            dot(name, point)
        for point in branches:
            wire(name, (point[0], signal_y), point)

    rail = set()
    for i in (0, 3, 4, 5):
        endpoint = pin[i][ground]
        direction = terminals[i][1]
        corner = _point(endpoint[0] + direction[0] * 3.81, endpoint[1])
        rail_pin = (corner[0], ground_y)
        wire(ground, endpoint, corner, rail_pin)
        rail.add(rail_pin)
    gnd_tap = (179.07, ground_y)
    rail.add(gnd_tap)
    ordered = sorted(rail)
    wire(ground, *ordered)
    for point in ordered[1:-1]:
        dot(ground, point)
    gnd_at = _point(gnd_tap[0], ground_y + 5.08)
    wire(ground, gnd_tap, gnd_at)
    if gnd is not None:
        power = {"ref": "#PWR01", "value": "GND", "lib_id": "power:GND"}
        elements.append(_instance(power, 1, gnd, gnd_at, (gnd_at[0], gnd_at[1] + 2.54), sheet, centered=True))
    else:
        elements.append(_label(ground, gnd_at, (1, 0)))
    elements.extend(['(sheet_instances (path "/" (page "1")))', "(embedded_fonts no)", ")"])
    path = output_dir / "design.kicad_sch"
    path.write_text("\n".join(elements) + "\n", encoding="utf-8")
    return path
