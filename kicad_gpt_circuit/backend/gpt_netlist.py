"""Generate a KiCad connectivity plan with GPT, validate it locally and export it."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from electrical_netcheck import ElectricalContract
from netlist_export import export_netlist
from kicad_display import SchematicVerificationError, verify_schematic
from netlist_plan import PIN_TYPES, find_symbol_dir, library_pins, symbol_candidates, validate_plan
from util.openai_settings import refresh_user_setting


INSTRUCTIONS = """Design the requested circuit. Output a single JSON object, with no commentary.
Preserve the requested components, values, interface, net labels, pin assignments and polarities.
Select components using electrical requirements, without a SPICE model or example inventory limit.
Use installed KiCad symbols for ordinary devices. For example, resistors and unpolarized capacitors
use Device:R and Device:C, Schottky diodes use Device:D_Schottky, and a coaxial input/output uses
Connector:Conn_Coaxial. Check the physical pin roles in the actual library (including A/K and
center/shield) before assigning nets. Prefer the exact installed component when a model is specified.
Use this plan shape (the entries illustrate fields, not a circuit to copy):
{"custom_parts":[], "components":[{"ref":"R1","lib_id":"Device:R","value":"10k","footprint":""}],
"nets":[{"name":"SIGNAL","nodes":[{"ref":"R1","pin":"1"}]}]}
List all actual component instances. Give every net exactly one name and use physical pin numbers
as strings. A pad belongs to at most one net. Include all needed power, reference, control, return
and support connections. Omit deliberately unconnected pins from nets. Enter a footprint only
when known; otherwise leave it blank. Choose an installed symbol if it matches the requested part.
To look up physical pins before wiring, return {"lookup":["Library:Symbol", "part name to search"]}.
Use ProjectCustom:<name> only for a genuinely new module or part with no suitable stock symbol.
Define its actual pins as {"name":"...","pins":[{"number":"...","name":"...","type":"..."}]}
in custom_parts. If the user gives a fixed physical pin numbering, set preserve_pin_numbers:true
on the component and preserve the assignment. For a real manufactured component, never silently replace an unknown package
pinout with a fictitious numbering. If neither a matching installed symbol nor a user-provided
physical pinout is available after lookup, return {"needs_input":"Ask for the exact part and package pinout here."}.
For a new abstract module, define the logical interface the user wants.
Verify every stock connection against any supplied pin map, including power pins.
On a repair or pin-review turn return the entire corrected plan. Do not output Python or commands."""


def _response_json(response):
    content = getattr(response, "content", response)
    if isinstance(content, list):
        parts = (item.get("text") if isinstance(item, dict) else item for item in content)
        content = "".join(part for part in parts if isinstance(part, str))
    if not isinstance(content, str):
        raise ValueError("模型应返回一个 JSON 对象。")
    content = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.S | re.I)
    if fenced:
        content = fenced.group(1)
    plan = json.loads(content)
    if not isinstance(plan, dict):
        raise ValueError("模型返回的 JSON 顶层应为对象。")
    return plan


def _look_up(root, queries, catalogue, known):
    for query in dict.fromkeys(queries):
        if query in catalogue or query.startswith("ProjectCustom:"):
            continue
        if root is None:
            catalogue[query] = "本机没有可读取的 KiCad 符号库。"
        elif ":" not in query:
            catalogue[query] = {"matching_lib_ids": symbol_candidates(root, query)}
        else:
            try:
                catalogue[query] = {"physical_pins": library_pins(root, query)}
                known.add(query)
            except ValueError as exc:
                catalogue[query] = {"lookup_error": str(exc)}


def export_design_bundle(plan, requested_dir, symbol_dir):
    from schematic_export import export_schematic

    requested_dir = Path(requested_dir).resolve()
    # Publish the netlist together with the exact custom library that defines its pins.
    # A sibling staging directory keeps failed exports and partial files out of the result.
    requested_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=requested_dir.parent, prefix=".netlist-") as temp:
        bundle = Path(temp) / "bundle"
        netlist = export_netlist(plan, bundle, symbol_dir=symbol_dir)
        schematic = export_schematic(plan, bundle, symbol_dir=symbol_dir)
        verify_schematic(plan, schematic, temp)
        plan_file = bundle / "netlist_plan.json"
        plan_file.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        destination = requested_dir
        if destination.exists():
            destination = requested_dir / ("run_" + uuid4().hex)
        try:
            bundle.rename(destination)
        except OSError:
            # Concurrent successful runs can request the same previously unused directory.
            if destination != requested_dir or not requested_dir.is_dir():
                raise
            destination = requested_dir / ("run_" + uuid4().hex)
            bundle.rename(destination)
        return destination / netlist.name, {p.name: str(p) for p in sorted(destination.iterdir()) if p.is_file()}


def _api_error(exc):
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return f"OpenAI HTTP {status}，请检查 OPENAI_API_KEY 和模型权限。"
    text = str(exc)
    key = os.environ.get("OPENAI_API_KEY")
    if key:
        text = text.replace(key, "[redacted]")
    return re.sub(r"sk-[A-Za-z0-9_*.-]{8,}", "[redacted]", text)


def _openai_model():
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise ValueError("请在启动 KiCad 或命令行之前设置 OPENAI_API_KEY 环境变量。")
    from langchain_openai import ChatOpenAI
    model = os.environ.get("OPENAI_MODEL", "").strip() or "gpt-5-mini"
    return ChatOpenAI(model=model, api_key=key, base_url="https://api.openai.com/v1").bind(
        response_format={"type": "json_object"}
    )


def run_gpt_netlist(task, output_dir, symbol_dir=None, llm=None, max_attempts=3, *,
                    golden=None, topology_only=False, positive_envelope=None):
    """Generate a fresh export. Inject an invoke(str) client to replay model responses."""
    requested_dir = Path(output_dir).expanduser().resolve()
    result = {"success": False, "attempts": 0, "model_calls": 0, "errors": [], "warnings": [], "paths": {},
              "netlist_path": None, "schematic_path": None, "output_directory": None, "plan": None}
    try:
        contract = ElectricalContract(golden, topology_only, positive_envelope)
        if not isinstance(task, str) or not task.strip() or max_attempts < 1:
            raise ValueError("请输入电路需求，并将 max_attempts 设置为正整数。")
        if requested_dir.exists() and not requested_dir.is_dir():
            raise ValueError(f"输出位置已被文件占用：{requested_dir}")
        try:
            root = find_symbol_dir(symbol_dir)
        except ValueError:
            if symbol_dir is not None:
                raise
            root = None  # A plan consisting only of project-local symbols needs no installed libraries.
        catalogue, known = {}, set()
        if root is not None:
            # Show the installed contact names even if the user describes the circuit in prose.
            for lib_id in ("Device:R", "Device:C", "Device:D_Schottky", "Connector:Conn_Coaxial"):
                try:
                    catalogue[lib_id] = {"physical_pins": library_pins(root, lib_id)}
                    known.add(lib_id)
                except ValueError:
                    continue
        # Ground exact IDs already supplied by the user before asking for their connections.
        identifiers = re.findall(r"(?<![A-Za-z0-9_])([A-Za-z0-9_+-]+:[A-Za-z0-9_+~./-]+)", task)
        _look_up(root, [name.rstrip(".") for name in identifiers], catalogue, known)
        if llm is None:
            for name in ("OPENAI_MODEL", "OPENAI_API_KEY"):
                refresh_user_setting(name)
            llm = _openai_model()

        previous = None
        feedback = ""
        lookup_rounds = 0
        max_lookups = max_attempts + 1
        while result["attempts"] < max_attempts:
            context = {"task": task, "allowed_pin_types": sorted(PIN_TYPES),
                       "installed_symbol_information": catalogue, "previous_plan": previous, "feedback": feedback}
            if contract.polarity:
                context["required_positive_envelope"] = contract.polarity
            prompt = INSTRUCTIONS + "\n\n" + json.dumps(context, ensure_ascii=False)
            result["model_calls"] += 1
            try:
                response = llm.invoke(prompt)
            except Exception as exc:
                result["errors"].append(_api_error(exc))
                return result
            try:
                proposed = _response_json(response)
                if "needs_input" in proposed:
                    question = proposed["needs_input"]
                    if not isinstance(question, str) or not question.strip():
                        raise ValueError("needs_input 应说明还需要哪个器件的封装或引脚信息。")
                    result["needs_input"] = question
                    result["errors"].append(question)
                    return result
                if "lookup" in proposed:
                    queries = proposed["lookup"]
                    if not isinstance(queries, list) or not queries or not all(isinstance(q, str) and q.strip() for q in queries):
                        raise ValueError("lookup 应包含至少一个非空库标识或器件搜索词。")
                    if lookup_rounds >= max_lookups:
                        raise ValueError("已到达本次查询轮数上限，请根据现有引脚表提交完整方案。")
                    lookup_rounds += 1
                    _look_up(root, queries, catalogue, known)
                    feedback = "Read the catalogue results; return the complete circuit plan."
                    continue

                previous = proposed
                components = proposed.get("components")
                ids = []
                if isinstance(components, list):
                    for component in components:
                        if isinstance(component, dict) and isinstance(component.get("lib_id"), str):
                            ids.append(component["lib_id"])
                unseen = [name for name in ids if name not in known and not name.startswith("ProjectCustom:")]
                if unseen and root is None:
                    raise ValueError("方案引用了已安装库器件，但本机没有可读取的 KiCad 符号库。")
                _look_up(root, unseen, catalogue, known)
                plan = validate_plan(proposed, root)
                if unseen:
                    if lookup_rounds >= max_lookups:
                        raise ValueError("新引脚表已载入。请按物理引脚复核并再次提交完整方案。")
                    lookup_rounds += 1
                    feedback = "Review your proposed wiring against the newly supplied physical pin maps, correct it, and submit the full plan again."
                    continue
                warnings = contract.check(plan, root)
                netlist, paths = export_design_bundle(plan, requested_dir, root)
            except ValueError as exc:
                result["attempts"] += 1
                feedback = str(exc)
                result["errors"].append(feedback)
                continue
            result.update(success=True, attempts=result["attempts"] + 1, netlist_path=str(netlist),
                          schematic_path=paths["design.kicad_sch"], output_directory=str(netlist.parent),
                          paths=paths, plan=plan, warnings=warnings)
            return result
    except (ValueError, OSError, ImportError, SchematicVerificationError) as exc:
        result["errors"].append(_api_error(exc))
    return result
