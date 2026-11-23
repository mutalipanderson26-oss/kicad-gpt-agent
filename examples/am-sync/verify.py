"""Re-export the AM reference with KiCad and compare physical pins and component identities."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
EXPECTED_OPEN = {
    ("U3", "1"): ("VOS", "input+no_connect"),
    ("U3", "5"): ("NC", "no_connect"),
    ("U3", "8"): ("VOS", "input+no_connect"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def check_xml(path, golden, plan):
    root = ET.parse(path).getroot()
    expected = {
        net["name"]: {(p["ref"], p["pin"]) for p in net["nodes"]}
        for net in golden["nets"]
    }
    actual = {}
    opens = {}
    seen = set()
    for net in root.findall("nets/net"):
        name = net.attrib["name"].lstrip("/")
        nodes = net.findall("node")
        pins = {(p.attrib["ref"], p.attrib["pin"]) for p in nodes}
        if len(nodes) != len(pins) or seen & pins or name in actual:
            raise ValueError(f"Duplicate net or pin at {name}")
        seen.update(pins)
        if name in expected:
            actual[name] = pins
        elif name.startswith("unconnected-") and len(nodes) == 1:
            p = nodes[0].attrib
            opens[(p["ref"], p["pin"])] = (p.get("pinfunction"), p.get("pintype"))
        else:
            raise ValueError(f"Unexpected network {name}: {sorted(pins)}")
    if actual != expected:
        differences = {
            name: {"expected": sorted(pins), "exported": sorted(actual.get(name, set()))}
            for name, pins in expected.items() if pins != actual.get(name)
        }
        raise ValueError(f"Net-to-pin mismatch: {differences}")
    if opens != EXPECTED_OPEN:
        raise ValueError(f"Unexpected open-pin state: {opens}")

    parts = {}
    for item in root.findall("components/comp"):
        ref = item.attrib["ref"]
        source = item.find("libsource").attrib
        if ref in parts:
            raise ValueError(f"Duplicate component {ref}")
        parts[ref] = (source["lib"] + ":" + source["part"], item.findtext("value"), item.findtext("footprint", ""))
    specified = {
        item["ref"]: (item["lib_id"], item["value"], item.get("footprint", ""))
        for item in plan["components"]
    }
    if parts != specified:
        raise ValueError("Exported component references, library IDs, values or footprints differ from the plan")
    return len(parts), len(actual), sum(len(pins) for pins in actual.values())


def check_erc(report):
    violations = [v for sheet in report["sheets"] for v in sheet["violations"]]
    observed = []
    for violation in violations:
        items = violation["items"]
        if violation["type"] != "power_pin_not_driven" or violation["severity"] != "error" or len(items) != 1:
            raise ValueError(f"Unexpected ERC finding: {violation}")
        words = items[0]["description"]
        if "U1" not in words.split() or not any(role in words for role in ("VS_PLUS", "VS_MINUS")):
            raise ValueError(f"Unexpected ERC pin: {words}")
        observed.append("VS_PLUS" if "VS_PLUS" in words else "VS_MINUS")
    if sorted(observed) != ["VS_MINUS", "VS_PLUS"]:
        raise ValueError(f"Expected one undriven-power error per supply: {observed}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", default="kicad-cli", help="Path to the native KiCad command")
    args = parser.parse_args()
    sch = str(HERE / "design.kicad_sch")
    with tempfile.TemporaryDirectory() as directory:
        xml = Path(directory) / "design.xml"
        erc = Path(directory) / "erc.json"
        version = subprocess.check_output([args.kicad_cli, "version"], text=True).strip()
        subprocess.run([args.kicad_cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", xml, sch], check=True)
        counts = check_xml(xml, read_json(HERE / "golden.json"), read_json(HERE / "netlist_plan.json"))
        result = subprocess.run([args.kicad_cli, "sch", "erc", "--severity-all", "--exit-code-violations",
                                 "--format", "json", "-o", erc, sch])
        if result.returncode != 5:
            raise ValueError(f"Expected ERC violation exit code 5, got {result.returncode}")
        check_erc(read_json(erc))
    print(f"KiCad {version}: {counts[0]} parts, {counts[1]} named networks, {counts[2]} specified pins, 3 documented opens.")
    print("ERC reproduced 2 known power-input errors (U1.8 and U1.5), 0 other findings.")


if __name__ == "__main__":
    main()
