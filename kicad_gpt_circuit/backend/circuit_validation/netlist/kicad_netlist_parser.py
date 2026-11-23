from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

from circuit_validation.netlist.circuit_ir import (
    CircuitIR,
    ComponentIR,
    NetIR,
    NetNodeIR,
)
from circuit_validation.netlist.sexpr_parser import (
    SExpression,
    parse_sexpr,
)


SExprList: TypeAlias = list[SExpression]


class NetlistFormatError(ValueError):
    """网表结构不符合预期格式。"""


def _is_form(value: SExpression, head: str) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= 1
        and value[0] == head
    )


def _child_forms(
    parent: SExprList,
    head: str,
) -> list[SExprList]:
    result: list[SExprList] = []

    for child in parent[1:]:
        if _is_form(child, head):
            result.append(child)

    return result


def _first_child_form(
    parent: SExprList,
    head: str,
) -> SExprList | None:
    forms = _child_forms(parent, head)
    return forms[0] if forms else None


def _first_atom(
    parent: SExprList,
    head: str,
    default: str = "",
) -> str:
    """
    提取类似以下结构中的第一个值：

        (ref "U1")
        (value "74HC193")
        (code 1)
    """
    child = _first_child_form(parent, head)

    if child is None or len(child) < 2:
        return default

    value = child[1]

    if isinstance(value, list):
        return default

    return value


def _parse_integer_or_string(value: str) -> int | str:
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _parse_fields(comp_form: SExprList) -> dict[str, str]:
    fields: dict[str, str] = {}

    fields_form = _first_child_form(comp_form, "fields")

    if fields_form is None:
        return fields

    for field_form in _child_forms(fields_form, "field"):
        name = _first_atom(field_form, "name")

        # field结构通常为：
        # (field (name "Description") "...")
        direct_atoms = [
            item
            for item in field_form[1:]
            if isinstance(item, str)
        ]

        value = direct_atoms[-1] if direct_atoms else ""

        if name:
            fields[name] = value

    return fields


def _parse_component(comp_form: SExprList) -> ComponentIR:
    libsource = _first_child_form(comp_form, "libsource")

    library = ""
    part = ""

    if libsource is not None:
        library = _first_atom(libsource, "lib")
        part = _first_atom(libsource, "part")

    return ComponentIR(
        ref=_first_atom(comp_form, "ref"),
        value=_first_atom(comp_form, "value"),
        description=_first_atom(comp_form, "description"),
        footprint=_first_atom(comp_form, "footprint"),
        library=library,
        part=part,
        fields=_parse_fields(comp_form),
        timestamp=_first_atom(comp_form, "tstamps"),
    )


def _parse_net_node(node_form: SExprList) -> NetNodeIR:
    return NetNodeIR(
        ref=_first_atom(node_form, "ref"),
        pin=_first_atom(node_form, "pin"),
        pintype=_first_atom(node_form, "pintype").upper(),
    )


def _parse_net(net_form: SExprList) -> NetIR:
    code_text = _first_atom(net_form, "code")

    nodes = [
        _parse_net_node(node_form)
        for node_form in _child_forms(net_form, "node")
    ]

    return NetIR(
        code=_parse_integer_or_string(code_text),
        name=_first_atom(net_form, "name"),
        net_class=_first_atom(net_form, "class"),
        nodes=nodes,
    )


def parse_kicad_netlist_text(text: str) -> CircuitIR:
    """
    解析SKiDL/KiCad导出的S-expression网表文本。
    """
    root = parse_sexpr(text)

    if not isinstance(root, list):
        raise NetlistFormatError(
            "网表顶层必须是一个S-expression列表"
        )

    if not root or root[0] != "export":
        raise NetlistFormatError(
            "不支持的网表格式：顶层表达式不是(export ...)"
        )

    version = _first_atom(root, "version")

    design_form = _first_child_form(root, "design")
    components_form = _first_child_form(root, "components")
    nets_form = _first_child_form(root, "nets")

    if components_form is None:
        raise NetlistFormatError(
            "网表中缺少(components ...)区域"
        )

    if nets_form is None:
        raise NetlistFormatError(
            "网表中缺少(nets ...)区域"
        )

    source = ""
    date = ""
    tool = ""

    if design_form is not None:
        source = _first_atom(design_form, "source")
        date = _first_atom(design_form, "date")
        tool = _first_atom(design_form, "tool")

    components = [
        _parse_component(comp_form)
        for comp_form in _child_forms(
            components_form,
            "comp",
        )
    ]

    nets = [
        _parse_net(net_form)
        for net_form in _child_forms(
            nets_form,
            "net",
        )
    ]

    return CircuitIR(
        format_version=version,
        source=source,
        date=date,
        tool=tool,
        components=components,
        nets=nets,
    )


def parse_kicad_netlist_file(
    netlist_path: str | Path,
) -> CircuitIR:
    path = Path(netlist_path).resolve()

    if not path.exists():
        raise FileNotFoundError(
            f"找不到网表文件：{path}"
        )

    if not path.is_file():
        raise ValueError(
            f"目标路径不是文件：{path}"
        )

    text = path.read_text(
        encoding="utf-8",
        errors="strict",
    )

    return parse_kicad_netlist_text(text)