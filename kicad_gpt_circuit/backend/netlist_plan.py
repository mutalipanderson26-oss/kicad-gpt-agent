"""Validate connectivity plans against local KiCad symbols, without simulation models."""
from __future__ import annotations

from copy import deepcopy
import difflib
import os
import re
from functools import lru_cache
from pathlib import Path

from circuit_validation.netlist.sexpr_parser import parse_sexpr


PIN_TYPES = {
    "input", "output", "bidirectional", "tri_state", "passive", "free",
    "unspecified", "power_in", "power_out", "open_collector", "open_emitter", "no_connect",
}
# Outside quoted strings and comments only parentheses affect S-expression depth.
_STRUCTURE = re.compile(r'["](?:\\.|[^"\\])*["]|;[^\r\n]*|[()]')
_SYMBOL_HEAD = re.compile(r'\(\s*symbol\s+"((?:\\.|[^"\\])*)"')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_BAD_LIBRARY_NAME = re.compile(r'[<>:"/\\|?*]')
_REFERENCE = re.compile(r'#?[A-Za-z][A-Za-z0-9_.+\-]*[0-9]')


def find_symbol_dir(explicit=None) -> Path:
    if explicit is not None:
        candidates = [Path(explicit)]
    else:
        candidates = [Path(value) for key, value in sorted(os.environ.items(), reverse=True)
                      if value and re.fullmatch(r"KICAD(?:\d+)?_SYMBOL_DIR", key)]
        if os.environ.get("KICAD_INSTALL_DIR"):
            candidates.insert(0, Path(os.environ["KICAD_INSTALL_DIR"]) / "share/kicad/symbols")
        program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "KiCad"
        candidates.extend(sorted(program_files.glob("*/share/kicad/symbols"), reverse=True))
        candidates.extend([Path.home() / "Desktop/KiCad/share/kicad/symbols",
                           Path("/usr/share/kicad/symbols"), Path("/usr/local/share/kicad/symbols"),
                           Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")])
    for candidate in candidates:
        if candidate.is_dir() and next(candidate.glob("*.kicad_sym"), None):
            return candidate.resolve()
    raise ValueError("找不到 KiCad 符号库目录，请指定实际包含 .kicad_sym 文件的目录。")


def _text(value, field, *, allow_empty=False):
    if not isinstance(value, str) or _CONTROL.search(value) or value != value.strip():
        raise ValueError(f"{field} 必须是无控制字符、无首尾空格的字符串。")
    if not value and not allow_empty:
        raise ValueError(f"{field} 不能为空。")
    return value


def _symbol_name(value, field):
    value = _text(value, field)
    if _BAD_LIBRARY_NAME.search(value) or value in {".", ".."} or value.endswith("."):
        raise ValueError(f"{field} {value!r} 无效。请使用符号名或库名，不要传入路径。")
    return value


def _split_id(lib_id):
    if not isinstance(lib_id, str) or lib_id.count(":") != 1:
        raise ValueError(f"lib_id {lib_id!r} 应采用 Library:Symbol 格式。")
    lib, part = lib_id.split(":")
    return _symbol_name(lib, "库名"), _symbol_name(part, "符号名")


def _library_path(root, lib):
    root = Path(root).resolve()
    path = (root / (lib + ".kicad_sym")).resolve()
    if path.parent != root:
        raise ValueError(f"符号库 {lib!r} 解析到符号根目录以外。")
    if not path.is_file():
        similar = difflib.get_close_matches(lib, sorted(p.stem for p in root.glob("*.kicad_sym")), n=10, cutoff=.3)
        raise ValueError(f"本机不存在 KiCad 库 {lib!r}。相似库名：{', '.join(similar) or '无'}。")
    return path


@lru_cache(maxsize=6)
def _index_library(path, mtime):
    # Some libraries are over 15 MB. Parse pin details only for requested symbols.
    data = path.read_text(encoding="utf-8-sig")
    depth = 0
    active = None
    spans = {}
    for token in _STRUCTURE.finditer(data):
        char = data[token.start()]
        if char == "(":
            if depth == 1:
                head = _SYMBOL_HEAD.match(data, token.start())
                if head:
                    active = (head.group(1), token.start())
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 1 and active:
                name, start = active
                spans[name] = (start, token.end())
                active = None
    if depth != 0:
        raise ValueError(f"KiCad 符号库括号不完整：{path.name}")
    return data, spans


def symbol_candidates(symbol_dir, query, limit=12):
    """Suggest installed IDs. Supply a Library:query to limit the search to one library."""
    query = _text(query, "符号查询")
    if limit < 1:
        return []
    root = Path(symbol_dir).resolve()
    if ":" in query:
        lib, query = query.split(":", 1)
        paths = [_library_path(root, _symbol_name(lib, "库名"))]
    else:
        paths = sorted(root.glob("*.kicad_sym"))
    needle = query.casefold()
    matches = []
    for path in paths:
        if path.resolve().parent != root:
            continue
        if needle and needle.encode() not in path.read_bytes().lower() and needle.isascii():
            continue
        _, spans = _index_library(path, path.stat().st_mtime_ns)
        for name in spans:
            if needle in name.casefold():
                rank = (name.casefold() != needle, not name.casefold().startswith(needle), len(name))
                matches.append((rank, f"{path.stem}:{name}"))
    return [identifier for _, identifier in sorted(matches)[:limit]]


def _children(node, tag):
    return [item for item in node if isinstance(item, list) and item and item[0] == tag]


def library_pins(symbol_dir, lib_id):
    """Return physical pin numbers mapped to {name, type}, across units and inherited symbols."""
    lib, name = _split_id(lib_id)
    path = _library_path(symbol_dir, lib)
    data, spans = _index_library(path, path.stat().st_mtime_ns)
    pins = {}
    ancestry = []
    while name:
        if name in ancestry:
            raise ValueError(f"{lib_id} 含循环继承关系。")
        if name not in spans:
            closest = difflib.get_close_matches(name, spans, n=12, cutoff=.25)
            raise ValueError(f"{lib} 中找不到符号 {name!r}。相似符号：{', '.join(closest) or '无'}。")
        ancestry.append(name)
        start, end = spans[name]
        symbol = parse_sexpr(data[start:end])
        for unit in [symbol] + _children(symbol, "symbol"):
            for pin in _children(unit, "pin"):
                number = _children(pin, "number")
                label = _children(pin, "name")
                if number and label:
                    pins.setdefault(number[0][1], {"name": label[0][1], "type": pin[1]})
        extends = _children(symbol, "extends")
        name = extends[0][1] if extends else None
    return pins


def _records(record, key, where, optional=False):
    value = record.get(key, [] if optional else None)
    if not isinstance(value, list) or (not optional and not value):
        raise ValueError(f"{where}.{key} 应是{'可空' if optional else '非空'}数组。")
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"{where}.{key}[{i}] 应是对象。")
    return value


# Only generic part names are eligible. A two-pin count or an R/D/J reference alone
# does not establish that a component is a resistor, diode or coaxial connector.
_GENERIC_SYMBOLS = {
    "Device:R": {"r", "resistor", "resistance", "电阻", "电阻器"},
    "Device:C": {"c", "capacitor", "nonpolarcapacitor", "ceramiccapacitor", "电容", "电容器", "瓷片电容"},
    "Device:L": {"l", "inductor", "电感", "电感器"},
    "Device:D": {"d", "diode", "二极管"},
    "Device:D_Schottky": {"schottky", "schottkydiode", "dschottky", "肖特基", "肖特基二极管"},
    "Device:D_Zener": {"zener", "zenerdiode", "dzener", "稳压二极管", "齐纳二极管"},
    "Device:LED": {"led", "lightemittingdiode", "发光二极管"},
    "Connector:Conn_Coaxial": {"rfconnector", "coax", "coaxial", "coaxconnector",
                               "coaxialconnector", "conncoaxial", "smaconnector", "同轴连接器", "射频连接器"},
}


def _role(text):
    return re.sub(r"[\s_-]", "", text.casefold())


def _standard_pin_map(lib_id, original, stock):
    if len(original) != 2 or len(stock) != 2:
        return None
    if lib_id in {"Device:R", "Device:C", "Device:L"}:
        if set(original) != set(stock) or any(p["type"] != "passive" for p in original.values()):
            return None
        # Avoid treating a polarized capacitor or a specialty part as nonpolar.
        for n, p in original.items():
            if _role(p["name"]) not in {n.casefold(), "pin" + n.casefold(), "~", "p" + n.casefold()}:
                return None
        return {n: n for n in original}
    if lib_id == "Connector:Conn_Coaxial":
        groups = ({"in", "center", "centre", "centerconductor", "inner", "signal", "芯线", "中心"},
                  {"ext", "shield", "shell", "outer", "外壳", "屏蔽"})
    else:
        groups = ({"a", "anode", "阳极"}, {"k", "c", "cathode", "阴极"})
    mapping = {}
    for aliases in groups:
        old = [n for n, p in original.items() if _role(p["name"]) in aliases]
        new = [n for n, p in stock.items() if _role(p["name"]) in aliases]
        if len(old) != 1 or len(new) != 1:
            return None
        mapping[old[0]] = new[0]
    return mapping


def _prefer_stock_symbols(plan, symbol_dir, custom):
    if not symbol_dir or not custom:
        return plan
    stock_maps, replacements = {}, {}
    for comp in plan["components"]:
        lib, part = comp["lib_id"].split(":")
        if lib != "ProjectCustom":
            continue
        generic = _role(part)
        target = next((k for k, names in _GENERIC_SYMBOLS.items() if generic in names), None)
        if target is None:
            continue
        # A generic body is not a substitute for a more specialized device.
        value = comp["value"].casefold()
        if target == "Device:D" and re.search(r"schottky|肖特基", value):
            target = "Device:D_Schottky"
        elif target == "Device:D" and re.search(r"zener|稳压|齐纳", value):
            target = "Device:D_Zener"
        elif target == "Device:D" and re.search(r"\bled\b|发光", value):
            target = "Device:LED"
        elif target == "Device:D" and re.search(r"\btvs\b|photo.?diode|varactor|varicap|transil|光敏|变容|瞬态抑制", value):
            continue
        if target == "Device:C" and re.search(r"polari[sz]ed|tantalum|electrolytic|有极性|电解|钽", value):
            continue
        if target == "Device:R" and re.search(r"thermistor|photoresistor|potentiometer|\b(?:ntc|ptc|ldr)\b|热敏|光敏|电位器", value):
            continue
        if target not in stock_maps:
            try:
                stock_maps[target] = library_pins(symbol_dir, target)
            except ValueError:
                stock_maps[target] = {}
        mapping = _standard_pin_map(target, custom[part], stock_maps[target])
        fixed_pads = comp.get("footprint") or comp.get("preserve_pin_numbers")
        if not mapping or (fixed_pads and any(old != new for old, new in mapping.items())):
            continue
        replacements[comp["ref"]] = (target, mapping)
    if not replacements:
        return plan
    updated = deepcopy(plan)
    replaced_defs = set()
    for comp in updated["components"]:
        if comp["ref"] in replacements:
            replaced_defs.add(comp["lib_id"])
            comp["lib_id"] = replacements[comp["ref"]][0]
    for net in updated["nets"]:
        for node in net["nodes"]:
            if node["ref"] in replacements:
                node["pin"] = replacements[node["ref"]][1][node["pin"]]
    unused = replaced_defs - {c["lib_id"] for c in updated["components"]}
    updated["custom_parts"] = [p for p in updated["custom_parts"] if "ProjectCustom:" + p["name"] not in unused]
    return updated


def validate_plan(plan: dict, symbol_dir: Path | None, *, prefer_stock=True) -> dict:
    if not isinstance(plan, dict):
        raise ValueError("电路方案应为含 components 和 nets 的 JSON 对象。")
    custom = {}
    for part in _records(plan, "custom_parts", "plan", optional=True):
        name = _symbol_name(part.get("name"), "自定义器件名")
        if name in custom:
            raise ValueError(f"自定义器件 {name} 重复。")
        pin_map = {}
        for pin in _records(part, "pins", f"ProjectCustom:{name}"):
            number = _text(pin.get("number"), f"{name} 引脚编号")
            pin_name = _text(pin.get("name"), f"{name}.{number} 引脚名")
            kind = _text(pin.get("type"), f"{name}.{number} 电气类型")
            if number in pin_map:
                raise ValueError(f"{name} 存在重复物理引脚 {number}。")
            if kind not in PIN_TYPES:
                raise ValueError(f"{name}.{number} 的电气类型 {kind!r} 无效。可用值：{', '.join(sorted(PIN_TYPES))}。")
            pin_map[number] = {"name": pin_name, "type": kind}
        custom[name] = pin_map

    refs, inventory = {}, {}
    for component in _records(plan, "components", "plan"):
        ref = _text(component.get("ref"), "元件位号")
        if not _REFERENCE.fullmatch(ref):
            raise ValueError(f"位号 {ref!r} 无效。请使用以字母开头并已编号的位号，例如 U1、R2。")
        if ref.casefold() in refs:
            raise ValueError(f"元件位号 {ref} 重复。")
        lib_id = component.get("lib_id")
        lib, name = _split_id(lib_id)
        _text(component.get("value"), f"{ref}.value")
        _text(component.get("footprint", ""), f"{ref}.footprint", allow_empty=True)
        if lib_id not in inventory:
            if lib == "ProjectCustom":
                if name not in custom:
                    raise ValueError(f"{ref} 引用了未在 custom_parts 定义的 {lib_id}。")
                inventory[lib_id] = custom[name]
            else:
                inventory[lib_id] = library_pins(symbol_dir, lib_id)
        refs[ref.casefold()] = ref, lib_id

    nets, connected = set(), {}
    for net in _records(plan, "nets", "plan"):
        name = _text(net.get("name"), "网络名")
        if name in nets:
            raise ValueError(f"网络 {name!r} 重复，请合并节点列表。")
        nets.add(name)
        for node in _records(net, "nodes", f"网络 {name!r}"):
            ref = _text(node.get("ref"), f"{name} 节点位号")
            number = _text(node.get("pin"), f"{name}/{ref} 物理引脚编号")
            if ref.casefold() not in refs or refs[ref.casefold()][0] != ref:
                raise ValueError(f"网络 {name!r} 引用了不存在的位号 {ref!r}。已定义：{', '.join(r for r, _ in refs.values())}。")
            _, lib_id = refs[ref.casefold()]
            pins = inventory[lib_id]
            if number not in pins:
                choices = ', '.join(f'{key}={p["name"]}' for key, p in list(pins.items())[:60])
                suffix = f"（显示前 60 个，共 {len(pins)} 个）" if len(pins) > 60 else ""
                raise ValueError(f"{ref} ({lib_id}) 没有物理引脚 {number!r}。可用编号=引脚名{suffix}：{choices}。")
            if pins[number]["type"] == "no_connect":
                raise ValueError(f"{ref}.{number} ({lib_id}) 的电气类型为 no_connect，不能连接网络 {name!r}。")
            pair = ref, number
            if pair in connected:
                previous = connected[pair]
                if previous == name:
                    raise ValueError(f"网络 {name!r} 重复列出节点 {ref}.{number}。")
                raise ValueError(f"物理引脚 {ref}.{number} 同时连接 {previous!r} 与 {name!r}。")
            connected[pair] = name
    return _prefer_stock_symbols(plan, symbol_dir, custom) if prefer_stock else plan
