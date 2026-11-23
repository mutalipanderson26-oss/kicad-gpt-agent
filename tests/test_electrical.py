import unittest
from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kicad_gpt_circuit" / "backend"))
from electrical_netcheck import compare_partition, electrical_issues, positive_envelope_issues

def plan(parts, **nets):
    return {"components": [{"ref": ref, "lib_id": lib} for ref, lib in parts],
            "nets": [{"name": name, "nodes": [
                dict(zip(("ref", "pin"), pin.rsplit(".", 1))) for pin in pins.split()
            ]} for name, pins in nets.items()]}

def detector():
    return plan([("D1","Device:D_Schottky")], IN="J1.1 C1.1", AFTER="C1.2 D1.2",
                DET="D1.1 C2.1 R1.1 J2.1", GND="J1.2 J2.2 R1.2 C2.2")

def reverse(g):
    x = deepcopy(g)
    x["nets"][1]["nodes"][-1]["pin"] = "1"
    x["nets"][2]["nodes"][0]["pin"] = "2"
    return x

def codes(issues):
    return {c for c, _ in issues}

class TestElectricalNetcheck(unittest.TestCase):
    def test_same(self):
        p = detector()
        self.assertEqual(compare_partition(p, p), [])

    def test_order_independent(self):
        p = detector()
        a = deepcopy(p)
        a["nets"].reverse()
        for n in a["nets"]:
            n["nodes"].reverse()
        self.assertEqual(compare_partition(p, a), [])

    def test_names_optional_only_for_fixture(self):
        p = detector()
        a = deepcopy(p)
        for n in a["nets"]:
            n["name"] = "other_" + n["name"]
        self.assertEqual(compare_partition(p, a, require_names=False), [])
        self.assertEqual(codes(compare_partition(p, a)), {"PIN_NET_CHANGED"})

    def test_diodes_reversed_never_equivalent(self):
        p = detector()
        self.assertEqual(codes(compare_partition(p, reverse(p), require_names=False)),
                         {"SPLIT_NET", "MERGED_NET"})

    def test_split_only(self):
        p = plan([], A="U1.1 U1.2", B="U2.1 U2.2")
        a = plan([], A="U1.1", CUT="U1.2", B="U2.1 U2.2")
        self.assertEqual(codes(compare_partition(p, a, require_names=False)), {"SPLIT_NET"})

    def test_merged_only(self):
        p = plan([], A="U1.1 U1.2", B="U2.1 U2.2")
        a = plan([], AB="U1.1 U1.2 U2.1 U2.2")
        self.assertEqual(codes(compare_partition(p, a, require_names=False)), {"MERGED_NET"})

    def test_missing_or_unexpected_singleton(self):
        p = plan([], A="U1.1")
        a = plan([], B="U1.2")
        self.assertEqual(codes(compare_partition(p, a, require_names=False)),
                         {"MISSING_PIN", "UNEXPECTED_PIN"})

    def test_explicit_xml_singleton_exception(self):
        p = detector()
        a = deepcopy(p)
        a["nets"].append({"name":"/unconnected-(U1-A-Pad15)", "nodes":[{"ref":"U1", "pin":"15"}]})
        self.assertEqual(codes(compare_partition(p, a)), {"UNEXPECTED_PIN"})
        self.assertEqual(compare_partition(p, a, allow_kicad_unconnected=True), [])
        a["nets"][-1]["nodes"].append({"ref":"U5", "pin":"NC"})
        self.assertEqual(codes(compare_partition(p, a, allow_kicad_unconnected=True)), {"UNEXPECTED_PIN"})

    def test_duplicate_refpin_rejected(self):
        p = detector()
        a = deepcopy(p)
        a["nets"][1]["nodes"].append({"ref":"D1","pin":"1"})
        with self.assertRaisesRegex(ValueError, r"D1\.1"):
            compare_partition(p, a)

    def test_expected_polarity(self):
        p = detector()
        params = dict(diode="D1", in_net="AFTER", out_net="DET")
        self.assertEqual(positive_envelope_issues(p, **params), [])
        self.assertEqual(codes(positive_envelope_issues(reverse(p), **params)), {"ENVELOPE_POLARITY"})
        self.assertEqual(codes(positive_envelope_issues(p, **dict(params, diode="D9"))),
                         {"DIODE_PROFILE_NOT_APPLICABLE"})

    def test_hc193_input_termination(self):
        parts = [("U1","74xx:74HC193")]
        good = plan(parts, VCC="U1.11 U1.16", GND="U1.8 U1.1 U1.9 U1.10 U1.15")
        bad = plan(parts, VCC="U1.16", GND="U1.8")
        self.assertEqual(electrical_issues(good), [])
        self.assertEqual(len(electrical_issues(bad)), 5)

if __name__ == "__main__":
    unittest.main()
