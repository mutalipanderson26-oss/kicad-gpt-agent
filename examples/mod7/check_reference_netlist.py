#!/usr/bin/env python3
"""Strict fixture check for KiCad 'kicadxml' exports; no third-party dependencies."""
import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def port_id(ref, pin):
    if not ref or not pin:
        raise ValueError("Netlist node missing ref or pin")
    return f"{ref}.{pin}"


def extract(path):
    root = ET.parse(path).getroot()
    if root.tag != "export" or root.find("nets") is None:
        raise ValueError("Expected KiCad XML <export><nets>...")
    parts = {}
    for c in root.findall("./components/comp"):
        ref = c.get("ref")
        if not ref or ref in parts:
            raise ValueError(f"Missing or duplicate component ref: {ref!r}")
        src = c.find("libsource")
        parts[ref] = {"value": c.findtext("value", ""), "symbol": (
            f"{src.get('lib')}:{src.get('part')}" if src is not None else "")}
    nets, owners, pin_roles = {}, {}, {}
    for n in root.findall("./nets/net"):
        name = n.get("name")
        if not name or name in nets:
            raise ValueError(f"Missing or duplicate net name: {name!r}")
        pins = []
        for x in n.findall("node"):
            pin = port_id(x.get("ref"), x.get("pin"))
            if pin in owners:
                raise ValueError(f"{pin} listed more than once ({owners[pin]}, {name})")
            owners[pin] = name
            pin_roles[pin] = (x.get("pinfunction", ""), x.get("pintype", "").split("+"))
            pins.append(pin)
        if not pins:
            raise ValueError(f"Empty exported net: {name}")
        nets[name] = frozenset(pins)
    return parts, nets, owners, pin_roles


def compare(spec, parts, nets, owners, pin_roles):
    errors, used = [], set()
    target_parts = spec.get("parts", {})
    for ref, rules in target_parts.items():
        if ref not in parts:
            errors.append(f"Missing component: {ref}")
            continue
        for k in ("symbol", "value"):
            if k in rules and parts[ref][k] != rules[k]:
                errors.append(f"{ref} {k}: expected {rules[k]!r}, got {parts[ref][k]!r}")
    if spec.get("strict_parts", True):
        errors += [f"Unexpected component: {x}" for x in sorted(parts.keys()-target_parts.keys())]
    for logical, rule in spec["nets"].items():
        aliases = rule.get("aliases", [logical, "/" + logical])
        expected = frozenset(rule["pins"])
        if not expected or len(expected) != len(rule["pins"]):
            raise ValueError(f"Fixture expectation {logical!r} malformed")
        matched = [name for name in aliases if name in nets]
        if len(matched) != 1:
            actual = ", ".join(f"{p}={owners.get(p,'<missing>')}" for p in sorted(expected))
            errors.append(f"{logical}: expected one of {aliases}; found {matched}; {actual}")
            continue
        name = matched[0]
        if name in used:
            raise ValueError(f"Fixture reuses net {name!r}")
        used.add(name)
        missing, extra = sorted(expected - nets[name]), sorted(nets[name] - expected)
        if missing or extra:
            errors.append(f"{logical}: missing {missing}; unexpected {extra}")
    nc = spec.get("nc", [])
    expected_roles = spec.get("nc_roles", {})
    if set(expected_roles) - set(nc):
        raise ValueError("An nc_roles entry does not correspond to an expected NC pin")
    for pin in nc:
        net = owners.get(pin)
        # Exported KiCad NCs can appear as separate singleton pseudo-nets.
        # A missing NC is not evidence of an explicit no-connect marker.
        if not net or not net.lstrip("/").startswith("unconnected-(") or nets[net] != {pin}:
            errors.append(f"{pin}: expected KiCad singleton NC pseudo-net, got {net!r}")
        else:
            used.add(net)
            function, types = pin_roles[pin]
            # A dangling output also becomes an unconnected-* singleton. KiCad
            # adds +no_connect to the electrical pin type for an explicit cross.
            if "no_connect" not in types:
                errors.append(f"{pin}: missing explicit no-connect marker (KiCad pintype={'+'.join(types)!r})")
            role = expected_roles.get(pin, {})
            if "function" in role and function != role["function"]:
                errors.append(f"{pin}: expected NC function {role['function']!r}, got {function!r}")
            if "electrical_type" in role and role["electrical_type"] not in types:
                errors.append(f"{pin}: expected NC electrical type {role['electrical_type']!r}, got {types!r}")
    if spec.get("strict_nets", True):
        errors += [f"Unexpected net: {name} {sorted(nets[name])}" for name in sorted(nets.keys()-used)]
    return errors


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("xml", type=Path)
    p.add_argument("spec", type=Path, nargs="?", default=Path(__file__).with_name("mod7-expected.json"))
    a = p.parse_args()
    try:
        parts, nets, owners, pin_roles = extract(a.xml)
        spec = json.loads(a.spec.read_text(encoding="utf-8"))
        errors = compare(spec, parts, nets, owners, pin_roles)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as e:
        print(f"Invalid input: {e}", file=sys.stderr)
        return 2
    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1
    print(f"PASS: {a.spec.stem}: {len(parts)} components, {len(nets)} nets, {len(owners)} pin connections")
    return 0


if __name__ == "__main__":
    sys.exit(main())
