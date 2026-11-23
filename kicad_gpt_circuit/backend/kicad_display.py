"""Convert a saved connectivity plan or native .net to a schematic and open it in KiCad."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

from circuit_validation.netlist.kicad_netlist_parser import parse_kicad_netlist_text
from circuit_validation.netlist.sexpr_parser import parse_sexpr
from netlist_export import CUSTOM_FILE, CUSTOM_LIBRARY
from netlist_plan import find_symbol_dir, library_pins, validate_plan


def _children(record, name):
    return [entry for entry in record[1:] if isinstance(entry, list) and entry and entry[0] == name]


def _value(record, name):
    matches = _children(record, name)
    if matches and len(matches[0]) >= 2 and isinstance(matches[0][1], str):
        return matches[0][1]
    return ""


def _custom_definitions(text, source, names):
    if not names:
        return []
    root = parse_sexpr(text)
    embedded = {}
    for section in _children(root, "libparts"):
        for part in _children(section, "libpart"):
            name = _value(part, "part")
            if _value(part, "lib") != CUSTOM_LIBRARY or name not in names:
                continue
            if name in embedded:
                raise ValueError(f"网表含重复自定义符号定义：{CUSTOM_LIBRARY}:{name}")
            pin_sections = _children(part, "pins")
            if pin_sections:
                pins = [{"number": _value(p, "num"), "name": _value(p, "name"), "type": _value(p, "type")}
                        for p in _children(pin_sections[0], "pin")]
                if pins:
                    embedded[name] = pins
    result = []
    for name in sorted(names):
        pins = embedded.get(name)
        if pins is None:
            if not (source.parent / CUSTOM_FILE).is_file():
                raise ValueError(f"{CUSTOM_LIBRARY}:{name} 缺少完整引脚定义。请提供同目录的 {CUSTOM_FILE} 或连接方案 JSON。")
            catalogue = library_pins(source.parent, CUSTOM_LIBRARY + ":" + name)
            pins = [{"number": number, **details} for number, details in catalogue.items()]
        result.append({"name": name, "pins": pins})
    return result


def plan_from_netlist(source: Path) -> dict:
    source = Path(source).resolve()
    text = source.read_text(encoding="utf-8-sig")
    circuit = parse_kicad_netlist_text(text)
    components = []
    custom_names = set()
    for part in circuit.components:
        if not part.library or not part.part:
            raise ValueError(f"网表元件 {part.ref!r} 缺少 libsource 库和符号标识。请改用含元件库标识的 KiCad 网表或方案 JSON。")
        components.append({"ref": part.ref, "lib_id": part.library + ":" + part.part,
                           "value": part.value, "footprint": part.footprint})
        if part.library == CUSTOM_LIBRARY:
            custom_names.add(part.part)
    nets = [{"name": net.name, "nodes": [{"ref": node.ref, "pin": node.pin} for node in net.nodes]}
            for net in circuit.nets]
    return {"custom_parts": _custom_definitions(text, source, custom_names), "components": components, "nets": nets}


def convert_saved_design(source: Path, output_dir: Path, symbol_dir=None, *,
                         golden=None, topology_only=False, positive_envelope=None, warnings=None) -> dict[str, str]:
    """Build a separate editable bundle directly from the selected file, without a model call."""
    from gpt_netlist import export_design_bundle
    from electrical_netcheck import ElectricalContract

    source = Path(source).expanduser().resolve()
    if warnings is not None and not isinstance(warnings, list):
        raise ValueError("warnings 应提供可接收提示的列表。")
    if isinstance(golden, (str, Path)) and source.is_file() and Path(golden).is_file() and source.samefile(golden):
        raise ValueError("独立参考不能与待转换的输入文件是同一文件。")
    contract = ElectricalContract(golden, topology_only, positive_envelope)
    if source.suffix.lower() == ".json":
        plan = json.loads(source.read_text(encoding="utf-8-sig"))
    elif source.suffix.lower() == ".net":
        plan = plan_from_netlist(source)
    else:
        raise ValueError("请选择原生 KiCad S-expression 网表 .net 或电路连接方案 .json。")
    if not isinstance(plan, dict) or not isinstance(plan.get("components"), list):
        raise ValueError("输入不是含 components 数组的电路连接方案。")
    needs_stock = any(isinstance(c, dict) and isinstance(c.get("lib_id"), str) and
                      not c["lib_id"].startswith(CUSTOM_LIBRARY + ":") for c in plan["components"])
    try:
        root = find_symbol_dir(symbol_dir)
    except ValueError:
        if needs_stock or symbol_dir is not None:
            raise
        root = None  # Truly custom components are still usable without a stock library.
    # Imported pad assignments, component IDs and nets belong to the source design.
    plan = validate_plan(plan, root, prefer_stock=False)
    advisories = contract.check(plan, root)
    _, paths = export_design_bundle(plan, Path(output_dir), root)
    if warnings is not None:
        warnings.extend(advisories)
    return paths


def find_kicad_tool(name: str) -> Path | None:
    filename = name + ".exe" if os.name == "nt" else name
    matches = []
    if os.environ.get("KICAD_INSTALL_DIR"):
        matches.append(Path(os.environ["KICAD_INSTALL_DIR"]) / "bin" / filename)
    on_path = shutil.which(name)
    if on_path:
        matches.append(Path(on_path))
    if os.name == "nt":
        program_dir = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad"
        matches.extend(sorted(program_dir.glob("*/bin/" + filename), reverse=True))
        matches.append(Path.home() / "Desktop" / "KiCad" / "bin" / filename)
    for path in matches:
        if path.is_file():
            return path.resolve()
    return None


class SchematicVerificationError(RuntimeError):
    """KiCad rejected the drawing or recovered a different circuit from it."""


def verify_schematic(plan, schematic, scratch) -> bool:
    cli = find_kicad_tool("kicad-cli")
    if cli is None:
        return False
    recovered = Path(scratch) / "kicad-netlist.xml"
    try:
        execution = subprocess.run([str(cli), "sch", "export", "netlist", "--format", "kicadxml",
                                    "-o", str(recovered), str(schematic)], capture_output=True, timeout=180,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise SchematicVerificationError("KiCad 回读原理图超时，未发布设计。") from exc
    if execution.returncode or not recovered.is_file():
        info = execution.stderr.decode("utf-8", errors="replace").strip()
        raise SchematicVerificationError(f"KiCad 未能回读原理图（退出码 {execution.returncode}）。{info[-1000:]}")
    try:
        drawing = ET.parse(recovered)
    except ET.ParseError as exc:
        raise SchematicVerificationError(f"KiCad 导出的校验网表无法解析：{exc}") from exc

    expected = {part["ref"]: (part["lib_id"], part["value"], part.get("footprint", "")) for part in plan["components"]}
    observed = {}
    for part in drawing.findall("./components/comp"):
        ref = part.get("ref")
        source = part.find("libsource")
        if ref in observed or source is None:
            raise SchematicVerificationError(f"KiCad 回读的位号 {ref!r} 重复或缺少器件库标识。")
        observed[ref] = (source.get("lib", "") + ":" + source.get("part", ""),
                         part.findtext("value", ""), part.findtext("footprint", ""))
    if expected != observed:
        refs = sorted(k for k in expected.keys() | observed.keys() if expected.get(k) != observed.get(k))
        raise SchematicVerificationError(f"KiCad 回读的位号、器件、数值或封装有差异：{refs[:12]}")

    expected_nets = {n["name"]: {(node["ref"], node["pin"]) for node in n["nodes"]} for n in plan["nets"]}
    assigned = set().union(*expected_nets.values())
    seen_names, seen_pins = set(), set()
    for net in drawing.findall("./nets/net"):
        name = net.get("name", "")
        nodes = [(n.get("ref"), n.get("pin")) for n in net.findall("node")]
        pins = set(nodes)
        if name in seen_names or len(nodes) != len(pins) or pins & seen_pins:
            raise SchematicVerificationError(f"KiCad 回读网络或引脚重复：{name}")
        seen_names.add(name)
        seen_pins.update(pins)
        if name in expected_nets:
            if expected_nets[name] != pins:
                diff = sorted(expected_nets[name] ^ pins)
                raise SchematicVerificationError(f"KiCad 回读网络 {name!r} 与方案引脚不同：{diff[:12]}")
        elif not (name.startswith("unconnected-(") and name.endswith(")") and len(pins) == 1 and not pins & assigned):
            raise SchematicVerificationError(f"KiCad 回读到额外网络 {name!r}，端点为 {sorted(pins)[:12]}。")
    missing = expected_nets.keys() - seen_names
    if missing:
        raise SchematicVerificationError(f"KiCad 回读时丢失原网络名：{sorted(missing)[:12]}")
    return True


def open_schematic(schematic: Path):
    path = Path(schematic).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() != ".kicad_sch":
        raise ValueError(f"找不到待打开的 KiCad 原理图：{path}")
    editor = find_kicad_tool("eeschema")
    if editor is None:
        raise FileNotFoundError("找不到 KiCad 原理图编辑器 eeschema。请将 KiCad 的 bin 加入 PATH，或设置 KICAD_INSTALL_DIR。")
    return subprocess.Popen([str(editor), str(path)], cwd=path.parent, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
