from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class NetNodeIR:
    """
    网络中的一个器件引脚节点。
    """

    ref: str
    pin: str
    pintype: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class NetIR:
    """
    一条电气网络。
    """

    code: int | str
    name: str
    net_class: str = ""
    nodes: list[NetNodeIR] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "class": self.net_class,
            "nodes": [
                node.to_dict()
                for node in self.nodes
            ],
        }


@dataclass(slots=True)
class ComponentIR:
    """
    一个网表元件。
    """

    ref: str
    value: str = ""
    description: str = ""
    footprint: str = ""
    library: str = ""
    part: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "value": self.value,
            "description": self.description,
            "footprint": self.footprint,
            "library": self.library,
            "part": self.part,
            "fields": dict(self.fields),
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class CircuitIR:
    """
    从KiCad/SKiDL网表中提取的统一电路中间表示。

    注意：
    components和nets使用列表，而不是用ref或name作为字典键。
    这样能够保留重复位号、重复网络名等异常，交由后续静态检查器发现。
    """

    format_version: str = ""
    source: str = ""
    date: str = ""
    tool: str = ""
    components: list[ComponentIR] = field(default_factory=list)
    nets: list[NetIR] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metadata": {
                "format_version": self.format_version,
                "source": self.source,
                "date": self.date,
                "tool": self.tool,
            },
            "components": [
                component.to_dict()
                for component in self.components
            ],
            "nets": [
                net.to_dict()
                for net in self.nets
            ],
        }

    def summary(self) -> dict[str, Any]:
        return {
            "format_version": self.format_version,
            "source": self.source,
            "tool": self.tool,
            "component_count": len(self.components),
            "net_count": len(self.nets),
            "node_count": sum(
                len(net.nodes)
                for net in self.nets
            ),
        }

    def find_components(self, ref: str) -> list[ComponentIR]:
        """
        返回所有具有指定位号的元件。

        返回列表是为了保留重复位号的可能性。
        """
        return [
            component
            for component in self.components
            if component.ref == ref
        ]

    def find_nets(self, name: str) -> list[NetIR]:
        """
        返回所有具有指定网络名的网络。
        """
        return [
            net
            for net in self.nets
            if net.name == name
        ]