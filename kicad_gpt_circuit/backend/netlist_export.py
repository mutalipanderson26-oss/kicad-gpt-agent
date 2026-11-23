"""Export a validated connectivity plan in KiCad's native file formats."""

import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from netlist_plan import PIN_TYPES, find_symbol_dir, library_pins


CUSTOM_LIBRARY = "ProjectCustom"
CUSTOM_FILE = CUSTOM_LIBRARY + ".kicad_sym"
SYMBOL_TABLE = (
    '(sym_lib_table\n  (version 7)\n  (lib (name "ProjectCustom") (type "KiCad") '
    '(uri "${KIPRJMOD}/ProjectCustom.kicad_sym") (options "") (descr ""))\n)\n'
)
FONT = "(effects (font (size 1.27 1.27)))"
# Local KiCad coordinates (mm, +Y up). A W-to-X1 cascade runs horizontally;
# the two supply contacts and summing input remain clear of the differential inputs.
AD633_PINS = {
    "1": ("X1", "input", -15.24, 7.62, 0),
    "2": ("X2", "input", -15.24, 2.54, 0),
    "3": ("Y1", "input", -15.24, -2.54, 0),
    "4": ("Y2", "input", -15.24, -7.62, 0),
    "5": ("VS_MINUS", "power_in", -2.54, -17.78, 90),
    "6": ("Z", "input", 5.08, -17.78, 90),
    "7": ("W", "output", 15.24, 7.62, 180),
    "8": ("VS_PLUS", "power_in", -2.54, 17.78, 270),
}


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _reference_prefix(ref: str) -> str:
    return re.sub(r"[0-9]+$", "", ref) or "U"


def _symbol(definition: dict, prefix: str) -> str:
    name = definition["name"]
    pins = definition["pins"]
    is_ad633 = (name == "AD633JN" and len(pins) == len(AD633_PINS) and
                {(p["number"], p["name"], p["type"]) for p in pins} ==
                {(num, p[0], p[1]) for num, p in AD633_PINS.items()})
    if is_ad633:
        half_width, top, bottom = 10.16, 12.7, -12.7
        ref_x = 6.35  # Keep default fields clear of the vertical supply pins.
        positions = {num: info[2:] for num, info in AD633_PINS.items()}
    else:
        # Preserve the declared pin order and place contacts on the 100 mil grid.
        rows = (len(pins) + 1) // 2
        longest = max(len(pin["name"]) for pin in pins)
        half_width = max(4, int(longest * 0.6) + 2) * 2.54
        top, bottom, ref_x = 0.0, -(rows + 1) * 2.54, 0.0
        positions = {}
        for index, pin in enumerate(pins):
            left = index < rows
            row = index if left else index - rows
            x = half_width + 5.08
            positions[pin["number"]] = (-x if left else x, -(row + 1) * 2.54, 0 if left else 180)
    body = [
        f"  (symbol {quote(name)}",
        "    (pin_names (offset 1.016)) (in_bom yes) (on_board yes)",
        f'    (property "Reference" {quote(prefix)} (at {ref_x:.2f} {top + 2.54:.2f} 0) {FONT})',
        f'    (property "Value" {quote(name)} (at {ref_x:.2f} {top + 5.08 if is_ad633 else bottom - 2.54:.2f} 0) {FONT})',
        f'    (symbol {quote(name + "_0_1")} (rectangle',
        f"      (start {-half_width:.2f} {top:.2f}) (end {half_width:.2f} {bottom:.2f})",
        "      (stroke (width 0.254) (type default)) (fill (type background)))",
    ]
    if is_ad633:
        # Multiplication mark in the main signal path, away from all pin names.
        for y1, y2 in [(0, 3.81), (3.81, 0)]:
            body.append(f"      (polyline (pts (xy 2.54 {y1}) (xy 6.35 {y2})) "
                        "(stroke (width 0.38) (type default)) (fill (type none)))")
    body.extend(["    )", f'    (symbol {quote(name + "_1_1")}'])
    name_font = "(effects (font (size 1.4 1.4)))" if is_ad633 else FONT
    for pin in pins:
        if pin["type"] not in PIN_TYPES:
            raise ValueError(f"Unsupported KiCad pin type: {pin['type']}")
        x, y, angle = positions[pin["number"]]
        body.append(
            f'      (pin {pin["type"]} line (at {x:.2f} {y:.2f} '
            f'{angle}) (length 5.08) (name {quote(pin["name"])} {name_font}) '
            f'(number {quote(pin["number"])} {FONT}))'
        )
    body.append("    )\n  )")
    return "\n".join(body)


def export_netlist(plan: dict, output_dir: Path, *, symbol_dir: Path | None = None) -> Path:
    """Write design.net and any project-owned symbol library to a run directory."""
    output_dir = Path(output_dir).resolve()
    components = sorted(plan["components"], key=lambda part: part["ref"])
    custom = {part["name"]: part for part in plan.get("custom_parts", [])}
    pins_by_id = {}
    prefixes = {}
    refs = {}
    libraries = set()
    lines = [
        "(export ", '  (version "D")', '  (design (source "netlist_plan.json")',
        '    (tool "KiCad Agent") (sheet (number 1) (name "/") (tstamps "/")))',
        "  (components",
    ]
    stock_dir = None
    for component in components:
        ref, lib_id = component["ref"], component["lib_id"]
        refs[ref] = lib_id
        library, part = lib_id.split(":", 1)
        libraries.add(library)
        if lib_id not in pins_by_id:
            prefixes[lib_id] = _reference_prefix(ref)
            if library == CUSTOM_LIBRARY:
                pins_by_id[lib_id] = {p["number"]: p for p in custom[part]["pins"]}
            else:
                if stock_dir is None:
                    stock_dir = find_symbol_dir(symbol_dir)
                pins_by_id[lib_id] = library_pins(stock_dir, lib_id)
        # Keep PCB footprint associations stable if the same reference is regenerated.
        uid = uuid5(NAMESPACE_URL, "urn:kicad-agent:component:" + ref)
        lines.extend([
            f'    (comp (ref {quote(ref)}) (value {quote(component["value"])})',
            f'      (footprint {quote(component.get("footprint", ""))})',
            f'      (libsource (lib {quote(library)}) (part {quote(part)}))',
            f'      (sheetpath (names "/") (tstamps "/")) (tstamps "{uid}"))',
        ])
    lines.append("  )\n  (libparts")
    for lib_id, pins in sorted(pins_by_id.items()):
        library, part = lib_id.split(":", 1)
        lines.append(f"    (libpart (lib {quote(library)}) (part {quote(part)}) (pins")
        for number, pin in sorted(pins.items()):
            lines.append(f'      (pin (num {quote(number)}) (name {quote(pin["name"])}) (type {quote(pin["type"])}))')
        lines.append("    ))")
    lines.append("  )\n  (libraries")
    for library in sorted(libraries):
        uri = ("${KIPRJMOD}/" + CUSTOM_FILE if library == CUSTOM_LIBRARY
               else (stock_dir / (library + ".kicad_sym")).as_posix())
        lines.append(f"    (library (logical {quote(library)}) (uri {quote(uri)}))")
    lines.append("  )\n  (nets")
    for code, net in enumerate(sorted(plan["nets"], key=lambda item: item["name"]), 1):
        lines.append(f'    (net (code {code}) (name {quote(net["name"])}) (class "Default")')
        for node in sorted(net["nodes"], key=lambda n: (n["ref"], n["pin"])):
            ref, number = node["ref"], node["pin"]
            pin = pins_by_id[refs[ref]][number]
            lines.append(f'      (node (ref {quote(ref)}) (pin {quote(number)}) '
                         f'(pinfunction {quote(pin["name"])}) (pintype {quote(pin["type"])}))')
        lines.append("    )")
    lines.append("  )\n)\n")

    output_dir.mkdir(parents=True, exist_ok=True)
    if custom:
        table = output_dir / "sym-lib-table"
        if table.exists() and table.read_text(encoding="utf-8") != SYMBOL_TABLE:
            raise ValueError(f"Different symbol library table exists in {output_dir}")
        symbols = [
            _symbol(custom[name], prefixes.get(f"{CUSTOM_LIBRARY}:{name}", "U"))
            for name in sorted(custom)
        ]
        contents = '(kicad_symbol_lib (version 20241209) (generator "kicad_agent")\n'
        (output_dir / CUSTOM_FILE).write_text(contents + "\n".join(symbols) + "\n)\n", encoding="utf-8")
        table.write_text(SYMBOL_TABLE, encoding="utf-8")
    result = output_dir / "design.net"
    result.write_text("\n".join(lines), encoding="utf-8")
    return result
