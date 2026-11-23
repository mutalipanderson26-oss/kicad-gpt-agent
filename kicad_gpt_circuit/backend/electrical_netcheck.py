"""Independent endpoint contracts and narrow, advisory schematic checks."""
from collections import defaultdict
import json
from pathlib import Path
import xml.etree.ElementTree as ET


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a non-empty string without surrounding whitespace.")
    return value


def _records(obj, field):
    rows = obj.get(field) if isinstance(obj, dict) else None
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{field} must be a non-empty list of objects.")
    return rows


def _component_ids(plan):
    rows = plan.get("components") if isinstance(plan, dict) else None
    if not isinstance(rows, list):
        raise ValueError("components must be a list.")
    ids = {}
    for comp in rows:
        if not isinstance(comp, dict):
            raise ValueError("components must contain objects.")
        ref = _text(comp.get("ref"), "component.ref")
        if ref in ids:
            raise ValueError(f"Duplicate component reference: {ref}")
        ids[ref] = _text(comp.get("lib_id"), f"{ref}.lib_id")
    return ids


def index(plan):
    """Return net membership and endpoint ownership; reject invalid partitions."""
    by_net, by_pin = {}, {}
    for net in _records(plan, "nets"):
        name = _text(net.get("name"), "net.name")
        if name in by_net:
            raise ValueError(f"Duplicate net name: {name!r}")
        pins = set()
        for node in _records(net, "nodes"):
            ref = _text(node.get("ref"), f"net {name!r} node.ref")
            number = node.get("pin")
            if type(number) is int:
                number = str(number)
            pin = ref, _text(number, f"{ref} pin number")
            if pin in by_pin:
                raise ValueError(f"Pin {pin[0]}.{pin[1]} appears on {by_pin[pin]!r} and {name!r}")
            pins.add(pin)
            by_pin[pin] = name
        by_net[name] = pins
    return by_net, by_pin


def _xml_unconnected(plan):
    """Recognize KiCad's generated singleton name for the *same* reference and pad."""
    result = {}
    for net in plan["nets"]:
        if len(net["nodes"]) != 1:
            continue
        node = net["nodes"][0]
        ref, pad = node["ref"], str(node["pin"])
        name = net["name"].removeprefix("/")
        prefix, suffix = f"unconnected-({ref}-", f"Pad{pad})"
        if not (name.startswith(prefix) and name.endswith(suffix)):
            continue
        if "pinfunction" in node:  # Preserve the metadata when reading actual KiCad XML.
            role = node["pinfunction"]
            expected = prefix + (role + "-" if role and role != "~" else "") + suffix
            if name != expected:
                continue
        else:
            middle = name[len(prefix): -len(suffix)]
            if middle and not middle.endswith("-"):
                continue
        result[ref, pad] = net["name"]
    return result


def compare_partition(expected, actual, *, require_names=True, allow_kicad_unconnected=False,
                      allow_golden_unconnected=False):
    """Compare exact endpoint sets; make the KiCad XML singleton exception explicit."""
    _, ep = index(expected)
    actual_nets, ap = index(actual)
    issues = []
    if allow_golden_unconnected:
        for pin, name in _xml_unconnected(expected).items():
            if pin not in ap:
                del ep[pin]
            elif ap[pin].removeprefix("/") != name.removeprefix("/") or len(actual_nets[ap[pin]]) != 1:
                issues.append(("GOLDEN_UNCONNECTED_WIRED", f"{pin[0]}.{pin[1]} 应悬空，实际在网络 {ap[pin]!r} 上。"))
    if allow_kicad_unconnected:
        for pin in _xml_unconnected(actual):
            if pin not in ep:
                del ap[pin]
    split, merge = defaultdict(set), defaultdict(set)
    common = sorted(ep.keys() & ap.keys())
    for pin in common:
        split[ep[pin]].add(ap[pin])
        merge[ap[pin]].add(ep[pin])
    for code, delta in [("MISSING_PIN", ep.keys() - ap.keys()), ("UNEXPECTED_PIN", ap.keys() - ep.keys())]:
        issues.extend((code, f"{ref}.{pin}") for ref, pin in sorted(delta))
    for name, fragments in sorted(split.items()):
        if len(fragments) > 1:
            issues.append(("SPLIT_NET", f"{name!r} -> {sorted(fragments)!r}"))
    for name, parents in sorted(merge.items()):
        if len(parents) > 1:
            issues.append(("MERGED_NET", f"{sorted(parents)!r} -> {name!r}"))
    if require_names:
        for ref, pin in common:
            exp, got = ep[ref, pin], ap[ref, pin]
            if exp != got:
                issues.append(("PIN_NET_CHANGED", f"{ref}.{pin}: {exp!r} -> {got!r}"))
    return issues


def electrical_issues(plan):
    """Warn about HC193 inputs with no other schematic endpoint, not all driver issues."""
    nets, pins = index(plan)
    issues = []
    for ref, lib_id in _component_ids(plan).items():
        if lib_id in ("74xx:74HC193", "74xx:74LS193", "74xx:74HCT193", "74xx_IEEE:74LS193"):
            for pin, role in [("11", "低有效 LOAD"), ("15", "A"), ("1", "B"), ("10", "C"), ("9", "D")]:
                name = pins.get((ref, pin))
                # Two loads shorted together are not evidence of drive; this limited
                # check only diagnoses the unambiguous empty/singleton case.
                if len(nets.get(name, ())) < 2:
                    issues.append(("193_INPUT_WITHOUT_OTHER_ENDPOINT",
                                   f"{ref}.{pin}（{role}）未连接或所在网络仅有该引脚。请核对外部驱动或固定电平。"))
    return issues


def positive_envelope_issues(plan, *, diode, in_net, out_net, symbol_dir=None):
    """Opt-in profile for Device:D_Schottky positive-peak detection only."""
    _, pins = index(plan)
    parts = _component_ids(plan)
    if parts.get(diode) != "Device:D_Schottky":
        return [("DIODE_PROFILE_NOT_APPLICABLE", f"{diode} 未找到或符号不是该检查支持的 Device:D_Schottky。")]
    anode, cathode = "2", "1"  # standard KiCad Device:D_Schottky physical pins
    if symbol_dir is not None:
        from netlist_plan import library_pins
        actual = library_pins(symbol_dir, parts[diode])
        by_role = {k: [n for n, v in actual.items() if v["name"].upper() == k] for k in ("A", "K")}
        if len(actual) != 2 or len(by_role["A"]) != 1 or len(by_role["K"]) != 1:
            return [("DIODE_PROFILE_NOT_APPLICABLE", f"{diode} 安装的符号未给出唯一的一对 A/K 引脚。")]
        anode, cathode = by_role["A"][0], by_role["K"][0]
    if in_net == out_net or pins.get((diode, anode)) != in_net or pins.get((diode, cathode)) != out_net:
        return [("ENVELOPE_POLARITY", f"{diode} 阳极 {anode} 应接 {in_net}（当前 {pins.get((diode, anode), '未连接')}），"
                                      f"阴极 {cathode} 应接 {out_net}（当前 {pins.get((diode, cathode), '未连接')}）。")]
    return []


def load_topology(path):
    path = Path(path)
    if path.suffix.lower() == ".json":
        return json.loads(path.read_text(encoding="utf-8-sig"))
    if path.suffix.lower() == ".net":
        from circuit_validation.netlist import parse_kicad_netlist_file
        data = parse_kicad_netlist_file(path)
        return {"nets": [{"name": n.name, "nodes": [{"ref": node.ref, "pin": node.pin} for node in n.nodes]}
                         for n in data.nets]}
    if path.suffix.lower() == ".xml":
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise ValueError(f"Invalid golden KiCad XML: {exc}") from exc
        if root.tag != "export" or len(root.findall("nets")) != 1:
            raise ValueError("Expected a KiCad <export> with one <nets> section.")
        return {"nets": [{"name": n.get("name"), "nodes": [dict(node.attrib) for node in n.findall("node")]}
                         for n in root.findall("./nets/net")]}
    raise ValueError("Golden connectivity must be a plan JSON, KiCad .net, or KiCad XML.")


class ElectricalContract:
    """A fixed caller-supplied reference, separate from all model responses and retries."""

    def __init__(self, golden=None, topology_only=False, positive_envelope=None):
        if topology_only and golden is None:
            raise ValueError("Comparing topology without net names requires an independent golden.")
        self.require_names = not topology_only
        self.golden_xml = isinstance(golden, (str, Path)) and Path(golden).suffix.lower() == ".xml"
        if golden is None or isinstance(golden, dict):
            self.golden = golden
        elif isinstance(golden, (str, Path)):
            self.golden = load_topology(golden)
        else:
            raise ValueError("Golden must be a plan object or a filename.")
        if self.golden is not None:
            index(self.golden)  # Reject malformed external data before any model call.
        self.polarity = None
        if positive_envelope is not None:
            if not isinstance(positive_envelope, (tuple, list)) or len(positive_envelope) != 3:
                raise ValueError("positive_envelope needs diode reference, anode net and cathode net.")
            diode, anode, cathode = (_text(x, field) for x, field in zip(positive_envelope, ("diode", "anode net", "cathode net")))
            if anode == cathode:
                raise ValueError("Anode and cathode nets in the positive-envelope contract must differ.")
            self.polarity = {"diode": diode, "in_net": anode, "out_net": cathode}

    def check(self, plan, symbol_dir=None):
        issues = []
        if self.golden is not None:
            issues.extend(compare_partition(self.golden, plan, require_names=self.require_names,
                                            allow_golden_unconnected=self.golden_xml))
        if self.polarity:
            issues.extend(positive_envelope_issues(plan, symbol_dir=symbol_dir, **self.polarity))
        if issues:
            details = "\n".join(f"{code}: {message}" for code, message in issues[:24])
            raise ValueError(f"电气连接契约不匹配（{len(issues)} 项）\n{details}")
        return [f"{code}: {message}" for code, message in electrical_issues(plan)]
