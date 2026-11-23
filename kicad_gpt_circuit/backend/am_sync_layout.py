"""Single-sheet layout for the two AD633 multipliers and unity-gain Sallen–Key stage."""
from schematic_export import _id, _instance, _label, _pin_offset, _point, _wire, _xy


# This template requires these exact physical connections, including the feedback
# capacitor and the follower. Other receiver topologies go to the general exporter.
SIGNALS = {
    "MSG_BIASED": "J1.1 U1.1", "CARRIER": "J4.1 U1.3",
    "AM": "U1.7 U2.1", "LO": "J2.1 U2.3", "MIX": "U2.7 R1.1",
    "FILTER_1": "R1.2 R2.1 C1.1", "FILTER_2": "R2.2 C2.1 U3.3",
    "AUDIO_OUT": "U3.6 U3.2 C1.2 J3.1",
    "VCC15": "J5.1 U1.8 C3.1 U2.8 C5.1 U3.7 C7.1",
    "VEE15": "J5.3 U1.5 C4.1 U2.5 C6.1 U3.4 C8.1",
    "GND": "J5.2 J1.2 J2.2 J3.2 J4.2 U1.2 U1.4 U1.6 U2.2 U2.4 U2.6 "
           "C2.2 C3.2 C4.2 C5.2 C6.2 C7.2 C8.2",
}
PARTS = {
    **dict.fromkeys(("U1", "U2"), "ProjectCustom:AD633JN"),
    "U3": "Amplifier_Operational:OP07",
    **{f"J{i}": "Connector_Generic:Conn_01x02" for i in range(1, 5)},
    "J5": "Connector_Generic:Conn_01x03",
    **dict.fromkeys(("R1", "R2"), "Device:R"),
    **{f"C{i}": "Device:C" for i in range(1, 9)},
}


def write_sync_receiver_if_matched(components, symbols, pin_nets, stock, output_dir):
    if {c["ref"]: c["lib_id"] for c in components} != PARTS:
        return None
    if {tuple(p.split(".")): net for net, nodes in SIGNALS.items() for p in nodes.split()} != pin_nets:
        return None
    # The supplied AD633 pin numbers are also used by other library graphics.
    # This drawing uses a multiplier with signal inputs on the left and W on the right.
    multiplier = symbols[PARTS["U1"]].units[1]
    expected_angles = {"1": 0, "2": 0, "3": 0, "4": 0, "5": 90, "6": 90, "7": 180, "8": 270}
    if {p.number: p.angle for p in multiplier.pins} != expected_angles:
        return None
    sheet = _id("sheet", "design")
    parts = {c["ref"]: c for c in components}
    elements = [
        f'(kicad_sch (version 20250114) (generator "kicad_agent") (uuid "{sheet}") (paper "A4")',
        '(title_block (title "AM synchronous detector") (rev "3"))',
        "(lib_symbols", *(s.definition for s in symbols.values()), ")",
    ]
    pins = {}

    def place(ref, xy, fields, rotation=0, mirror=False):
        geom = symbols[parts[ref]["lib_id"]]
        elements.append(_instance(parts[ref], 1, geom, xy, fields, sheet, rotation=rotation,
                                  mirror_y=mirror, centered=True))
        for p in geom.units[1].pins:
            dx, dy = _pin_offset(p, rotation, mirror)
            pins[f"{ref}.{p.number}"] = _point(xy[0] + dx, xy[1] + dy)

    def wire(net, *vertices):
        points = [pins[v] if isinstance(v, str) else v for v in vertices]
        for a, b in zip(points, points[1:]):
            if a == b:
                continue
            if a[0] != b[0] and a[1] != b[1]:
                raise ValueError(f"Nonorthogonal {net} segment from {a} to {b}")
            elements.append(_wire(net, a, b))

    def dot(name, p):
        elements.append(f'(junction (at {_xy(p)}) (diameter 0) (color 0 0 0 0) '
                        f'(uuid "{_id("junction", name, p)}"))')

    def label(name, at, right=True):
        elements.append(_label(name, at, (1 if right else -1, 0)))

    def title(text, at, size=1.75):
        elements.append(f'(text "{text}" (at {_xy(at)} 0) (effects (font (size {size} {size}) '
                        f'(bold yes)) (justify left)) (uuid "{_id("text", text)}"))')

    def ground(tip_name, points):
        wire("GND", tip_name, *points)
        label("GND", points[-1])

    def supply(refpin, name, delta_y, right=False):
        x, y = pins[refpin]
        tip = _point(x, y + delta_y)
        wire(name, refpin, tip)
        label(name, tip, right)

    def tapped_run(name, start, end, x):
        y = pins[start][1]
        tap, tip = (x, y), _point(x, y - 3.81)
        wire(name, start, tap, end)
        wire(name, tap, tip)
        dot(name, tap)
        label(name, tip)

    # A straight signal spine lines up W/X1 and the op amp noninverting input.
    place("U1", (60.96, 76.20), (66.04, 58.42))
    place("U2", (119.38, 76.20), (124.46, 58.42))
    place("U3", (222.25, 71.12), (234.95, 58.42))
    place("J1", (17.78, 68.58), (20.32, 60.96), mirror=True)
    place("J4", (17.78, 88.90), (17.78, 81.28), mirror=True)
    place("J2", (80.01, 101.60), (80.01, 93.98), mirror=True)
    place("J3", (278.13, 71.12), (278.13, 63.50))
    place("R1", (158.75, 68.58), (158.75, 60.96), rotation=90)
    place("R2", (187.96, 68.58), (187.96, 60.96), rotation=90)
    place("C1", (207.01, 43.18), (207.01, 35.56), rotation=90)
    place("C2", (199.39, 87.63), (193.04, 86.36))
    place("J5", (25.40, 142.24), (25.40, 132.08), mirror=True)
    banks = [("C3", "C4", 68.58), ("C5", "C6", 127.00), ("C7", "C8", 222.25)]
    for high, low, x in banks:
        place(high, (x, 133.35), (x + 6.35, 132.08))
        place(low, (x, 152.40), (x + 6.35, 151.13), rotation=180)

    title("AM modulator", (17.78, 31.75))
    title("Synchronous mixer", (101.60, 31.75))
    title("Sallen-Key low-pass filter", (151.13, 31.75))
    title("Dual supply and local bypass", (17.78, 109.22))
    for n, (_, _, x) in enumerate(banks, 1):
        title(f"U{n} bypass", (x - 6.35, 115.57), 1.27)

    tapped_run("MSG_BIASED", "J1.1", "U1.1", 26.67)
    tapped_run("AM", "U1.7", "U2.1", 86.36)
    tapped_run("MIX", "U2.7", "R1.1", 142.24)
    # Both carrier inputs enter Y1, on their own trace below the message signal.
    for net, connector, dest, x in [("CARRIER", "J4.1", "U1.3", 34.29), ("LO", "J2.1", "U2.3", 92.71)]:
        y1, y2 = pins[connector][1], pins[dest][1]
        anchor = (x, _point(0, y1 - 3.81)[1])
        wire(net, connector, (x, y1), anchor, (x, y2), dest)
        label(net, anchor, net != "CARRIER")

    # Separate loops: C1 returns to the R1/R2 midpoint above the signal spine.
    # The op amp's direct negative feedback wraps below its body.
    spine_y = pins["R1.2"][1]
    f1 = (172.72, spine_y)
    f1_label = (f1[0], 54.61)
    wire("FILTER_1", "R1.2", f1, "R2.1")
    wire("FILTER_1", f1, f1_label, (f1[0], pins["C1.1"][1]), "C1.1")
    dot("FILTER_1", f1)
    label("FILTER_1", f1_label, False)
    f2 = (pins["C2.1"][0], spine_y)
    f2_label = (f2[0], 74.93)
    wire("FILTER_2", "R2.2", f2, "U3.3")
    wire("FILTER_2", f2, f2_label, "C2.1")
    dot("FILTER_2", f2)
    label("FILTER_2", f2_label, False)
    ground("C2.2", [(f2[0], 96.52)])

    out_y = pins["U3.6"][1]
    follower, feedback = (242.57, out_y), (255.27, out_y)
    wire("AUDIO_OUT", "U3.6", follower, feedback, "J3.1")
    wire("AUDIO_OUT", "U3.2", (210.82, pins["U3.2"][1]), (210.82, 97.79),
         (follower[0], 97.79), follower)
    out_label = (feedback[0], 54.61)
    wire("AUDIO_OUT", "C1.2", (feedback[0], pins["C1.2"][1]), out_label, feedback)
    label("AUDIO_OUT", out_label)
    dot("AUDIO_OUT", follower)
    dot("AUDIO_OUT", feedback)
    supply("U3.7", "VCC15", -3.81)
    supply("U3.4", "VEE15", 3.81, True)
    for num in ("1", "8"):
        refpin = "U3." + num
        elements.append(f'(no_connect (at {_xy(pins[refpin])}) (uuid "{_id("no-connect", refpin)}"))')

    for ref in ("U1", "U2"):
        supply(ref + ".8", "VCC15", -3.81)
        supply(ref + ".5", "VEE15", 3.81)
        for p in ("2", "4"):
            x, y = pins[ref + "." + p]
            end = _point(x - 2.54, y)
            wire("GND", ref + "." + p, end)
            label("GND", end, False)
        x, y = pins[ref + ".6"]
        ground(ref + ".6", [_point(x, y + 3.81)])
    for ref in ("J1", "J2", "J3", "J4"):
        x, y = pins[ref + ".2"]
        bend = _point(x + (-2.54 if ref == "J3" else 2.54), y)
        ground(ref + ".2", [bend, _point(bend[0], y + 2.54)])

    # Supply and bypass distribution occupy their own band. The middle GND line
    # joins the two capacitors for each IC, with junctions at each bank.
    rail_x, end_x = 43.18, 243.84
    for name, num, y in [("VCC15", "1", 123.19), ("GND", "2", 142.24), ("VEE15", "3", 161.29)]:
        connector = "J5." + num
        taps = [(x, y) for _, _, x in banks]
        wire(name, connector, (rail_x, pins[connector][1]), (rail_x, y), *taps, (end_x, y))
        label(name, (end_x, y))
        for (high, low, _), tap in zip(banks, taps):
            legs = {"VCC15": [high + ".1"], "VEE15": [low + ".1"],
                    "GND": [high + ".2", low + ".2"]}[name]
            for leg in legs:
                wire(name, tap, leg)
            dot(name, tap)

    elements.extend(['(sheet_instances (path "/" (page "1")))', "(embedded_fonts no)", ")"])
    path = output_dir / "design.kicad_sch"
    path.write_text("\n".join(elements) + "\n", encoding="utf-8")
    return path
