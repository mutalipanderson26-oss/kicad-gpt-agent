"""Offline KiCad round-trip, repair and admission tests."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

BACKEND = Path(__file__).resolve().parents[1] / "kicad_gpt_circuit" / "backend"
sys.path.insert(0, str(BACKEND))
from gpt_netlist import run_gpt_netlist
from kicad_display import convert_saved_design, find_kicad_tool
import schematic_export


def network(name, *endpoints):
    nodes = []
    for endpoint in endpoints:
        ref, pin = endpoint.split(".")
        nodes.append({"ref": ref, "pin": pin})
    return {"name": name, "nodes": nodes}


# Authored independently from the proposal: D1 A on input, K on the load.
GOLDEN = {"nets": [network("GND", "C1.2", "R1.2"), network("SRC", "D1.2"),
                   network("OUT", "C1.1", "R1.1", "D1.1")]}
POLARITY = ("D1", "SRC", "OUT")


def detector():
    return {
        "custom_parts": [],
        "components": [{"ref": "R1", "value": "10k", "lib_id": "Device:R"},
                       {"ref": "C1", "value": "1n", "lib_id": "Device:C"},
                       {"ref": "D1", "value": "Schottky", "lib_id": "Device:D_Schottky"}],
        "nets": [network("SRC", "D1.2"), network("OUT", "D1.1", "R1.1", "C1.1"),
                 network("GND", "R1.2", "C1.2")],
    }


class Replay:
    def __init__(self, *proposals):
        self.responses = itertools.chain(proposals, itertools.repeat(proposals[-1]))
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(next(self.responses))


def recovered_membership(cli, sch, output):
    subprocess.run([str(cli), "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(output), str(sch)], check=True, capture_output=True)
    return {n.attrib["name"]: {p.attrib["ref"] + "." + p.attrib["pin"] for p in n.findall("node")}
            for n in ET.parse(output).findall("./nets/net")}


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = find_kicad_tool("kicad-cli")
        if not cls.cli:
            raise unittest.SkipTest("KiCad CLI is required for native netlist readback")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "result"

    def run_plan(self, replay, **kwargs):
        return run_gpt_netlist("Test Device:D_Schottky Device:C Device:R", self.output,
                               llm=replay, max_attempts=2, **kwargs)

    def test_split_merge_and_reversal_never_publish(self):
        for defect in ("SPLIT_NET", "MERGED_NET", "ENVELOPE_POLARITY"):
            with self.subTest(defect=defect):
                plan = detector()
                src, out, gnd = plan["nets"]
                contract = {"golden": GOLDEN, "topology_only": True}
                if defect == "SPLIT_NET":
                    out["nodes"].pop()
                    plan["nets"].append(network("CUT", "C1.1"))
                elif defect == "MERGED_NET":
                    out["nodes"].extend(gnd["nodes"])
                    plan["nets"].remove(gnd)
                else:
                    src["nodes"][0]["pin"], out["nodes"][0]["pin"] = "1", "2"
                    contract = {"positive_envelope": POLARITY}
                replay = Replay(plan)
                result = self.run_plan(replay, **contract)
                self.assertFalse(result["success"], result)
                self.assertEqual(len(replay.prompts), 2)
                self.assertIn(defect, replay.prompts[-1])
                self.assertFalse(self.output.exists())

    def test_repaired_plan_publishes_and_matches_independent_pins_in_kicad(self):
        wrong = detector()
        wrong["nets"][0]["nodes"][0]["pin"], wrong["nets"][1]["nodes"][0]["pin"] = "1", "2"
        result = self.run_plan(Replay(wrong, detector()), golden=GOLDEN, positive_envelope=POLARITY)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["attempts"], 2)
        pins = recovered_membership(self.cli, result["schematic_path"], self.root / "native.xml")
        self.assertEqual(pins, {"SRC": {"D1.2"}, "OUT": {"D1.1", "R1.1", "C1.1"}, "GND": {"R1.2", "C1.2"}})

    def test_named_readback_still_rejects_damaged_drawing_in_topology_only_mode(self):
        real_export = schematic_export.export_schematic

        def broken(*args, **kwargs):
            f = real_export(*args, **kwargs)
            text = f.read_text(encoding="utf-8")
            self.assertIn('(global_label "SRC"', text)
            f.write_text(text.replace('(global_label "SRC"', '(global_label "BROKEN"'), encoding="utf-8")
            return f

        with patch.object(schematic_export, "export_schematic", broken):
            result = self.run_plan(Replay(detector()), golden=GOLDEN, topology_only=True)
        self.assertFalse(result["success"], result)
        self.assertFalse(self.output.exists())

    def test_custom_import_keeps_physical_pin_numbers(self):
        plan = detector()
        plan["custom_parts"] = [{"name": "SchottkyDiode", "pins": [
            {"number": "1", "name": "ANODE", "type": "passive"},
            {"number": "2", "name": "CATHODE", "type": "passive"}]}]
        plan["components"][-1]["lib_id"] = "ProjectCustom:SchottkyDiode"
        plan["nets"][0]["nodes"][0]["pin"], plan["nets"][1]["nodes"][0]["pin"] = "1", "2"
        source = self.root / "import.json"
        source.write_text(json.dumps(plan), encoding="utf-8")
        first = convert_saved_design(source, self.output)
        second = convert_saved_design(Path(first["design.net"]), self.root / "from_net")
        pins = recovered_membership(self.cli, second["design.kicad_sch"], self.root / "native.xml")
        self.assertEqual(pins["SRC"], {"D1.1"})
        self.assertIn("D1.2", pins["OUT"])
        rendered = json.loads(Path(second["netlist_plan.json"]).read_text(encoding="utf-8"))
        self.assertEqual(next(c["lib_id"] for c in rendered["components"] if c["ref"] == "D1"),
                         "ProjectCustom:SchottkyDiode")

    def test_warning_only_in_generated_and_imported_design(self):
        plan = {"components": [{"ref": "U1", "lib_id": "74xx:74HC193", "value": "74HC193"}],
                "nets": [network("VCC", "U1.16"), network("GND", "U1.8"), network("A", "U1.15")]}
        result = run_gpt_netlist("Test 74xx:74HC193", self.output, llm=Replay(plan))
        self.assertTrue(result["success"], result)
        self.assertEqual(len(result["warnings"]), 5)
        imported = []
        paths = convert_saved_design(Path(result["netlist_path"]), self.root / "import", warnings=imported)
        self.assertEqual(imported, result["warnings"])
        self.assertTrue(Path(paths["design.kicad_sch"]).is_file())

    def test_no_implicit_positive_detector_rule(self):
        plan = detector()
        plan["nets"][0]["nodes"][0]["pin"], plan["nets"][1]["nodes"][0]["pin"] = "1", "2"
        result = self.run_plan(Replay(plan))
        self.assertTrue(result["success"], result)

    def test_xml_reference_unused_pad_must_stay_unwired(self):
        # Independent KiCad XML reference; unused pads are emitted explicitly in XML.
        reference = self.root / "gold.xml"
        reference.write_text(
            '<export><nets><net name="VCC"><node ref="U1" pin="16" pintype="power_in"/></net>'
            '<net name="GND"><node ref="U1" pin="8" pintype="power_in"/></net>'
            '<net name="unconnected-(U1-A-Pad15)"><node ref="U1" pin="15" '
            'pinfunction="A" pintype="input"/></net></nets></export>', encoding="utf-8")
        plan = {"components": [{"ref": "U1", "lib_id": "74xx:74HC193", "value": "74HC193"}],
                "nets": [network("VCC", "U1.16"), network("GND", "U1.8")]}
        source = self.root / "plan.json"
        source.write_text(json.dumps(plan), encoding="utf-8")
        paths = convert_saved_design(source, self.output, golden=reference)
        self.assertTrue(Path(paths["design.kicad_sch"]).is_file())
        for wired in ("VCC", "EXTRA"):
            plan["nets"] = [network("GND", "U1.8"), network("VCC", "U1.16", "U1.15")] if wired == "VCC" else [
                network("GND", "U1.8"), network("VCC", "U1.16"), network("EXTRA", "U1.15")]
            source.write_text(json.dumps(plan), encoding="utf-8")
            rejected = self.root / ("rejected-" + wired)
            with self.subTest(wired=wired), self.assertRaises(ValueError):
                convert_saved_design(source, rejected, golden=reference, topology_only=True)
            self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
