"""Generate a KiCad schematic and netlist, or convert an existing design offline."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import sys

from util.openai_settings import refresh_user_setting


def validation_options(golden="", topology_only=False, positive_envelope=()):
    """Normalize explicitly selected checks before a generation request or offline conversion."""
    options = {}
    if golden:
        path = Path(str(golden).strip().strip('"')).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"找不到参考设计文件：{path}")
        options["golden"] = path
    if topology_only:
        if "golden" not in options:
            raise ValueError("仅比较连接关系时，请先选择独立参考设计。")
        options["topology_only"] = True
    pins = tuple(str(value).strip() for value in (positive_envelope or ()))
    if any(pins):
        if len(pins) != 3 or not all(pins):
            raise ValueError("正包络校验需要同时填写二极管位号、阳极网络和阴极网络。")
        if pins[1] == pins[2]:
            raise ValueError("阳极网络和阴极网络必须不同。")
        options["positive_envelope"] = pins
    return options


def warning_lines(warnings):
    return ["设计警告：" + " ".join(str(message).splitlines()) for message in dict.fromkeys(warnings or ())]


def main():
    parser = argparse.ArgumentParser(description="生成可编辑的 KiCad 原理图，也可从已有网表或方案离线转换")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--task", help="电路设计需求")
    source.add_argument("--task-file", type=Path, help="包含电路设计需求的 UTF-8 文本文件")
    source.add_argument("--from-netlist", type=Path, metavar="FILE.net", help="离线转换 KiCad 原生 S-expression 网表")
    source.add_argument("--from-plan", type=Path, metavar="FILE.json", help="离线转换连接方案 JSON")
    parser.add_argument("source_file", nargs="?", type=Path, help="已有 .net 或方案 .json，也可拖放到 CMD 启动器")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--open", dest="show", action="store_true", help="成功后打开 KiCad 原理图编辑器")
    display.add_argument("--no-open", dest="show", action="store_false", help="仅保存文件，适合批处理")
    parser.set_defaults(show=os.environ.get("KICAD_NETLIST_OPEN_DEFAULT") == "1")
    parser.add_argument("--symbols", type=Path, help="KiCad 符号库目录")
    parser.add_argument("--model", help="OpenAI 模型 ID，默认读取 OPENAI_MODEL 或使用 gpt-5-mini")
    parser.add_argument("--output-dir", type=Path, help="新输出位置；离线转换默认在输入文件旁另建目录")
    parser.add_argument("--golden", type=Path, metavar="FILE", help="与指定的独立参考设计比较（JSON、XML 或 NET）")
    parser.add_argument("--topology-only", action="store_true", help="比较参考设计时忽略网络名称，仅匹配引脚连接")
    parser.add_argument("--positive-envelope", nargs=3, metavar=("DREF", "ANODE_NET", "CATHODE_NET"),
                        help="检查指定二极管的阳极与阴极分别位于所给网络")
    argv = sys.argv[1:]
    # argparse classifies rail names such as "-VCC" as option tokens even after
    # an option with fixed arity. Preserve them until validation strips padding.
    for index, word in enumerate(argv):
        if word == "--positive-envelope":
            for pos in range(index + 1, min(index + 4, len(argv))):
                if argv[pos].startswith("-") and not argv[pos].startswith("--") and argv[pos] != "-h":
                    argv[pos] = " " + argv[pos]
    args = parser.parse_args(argv)
    if args.source_file and any(x is not None for x in (args.from_plan, args.from_netlist, args.task_file, args.task)):
        parser.error("拖放的文件路径与 --from-netlist、--from-plan、--task 和 --task-file 只能选一项。")
    if args.from_netlist and args.from_netlist.suffix.lower() != ".net":
        parser.error("--from-netlist 需要 .net 文件。")
    if args.from_plan and args.from_plan.suffix.lower() != ".json":
        parser.error("--from-plan 需要 .json 文件。")
    saved = args.source_file or args.from_plan or args.from_netlist
    warnings = []
    try:
        checks = validation_options(args.golden, args.topology_only, args.positive_envelope)
        if saved:
            from kicad_display import convert_saved_design

            out = args.output_dir or saved.parent / (saved.stem + "_schematic")
            paths = convert_saved_design(saved, out, args.symbols, warnings=warnings, **checks)
        else:
            from gpt_netlist import run_gpt_netlist

            for name in ("OPENAI_API_KEY", "OPENAI_MODEL"):
                refresh_user_setting(name)
            os.environ["OPENAI_MODEL"] = args.model or os.environ.get("OPENAI_MODEL") or "gpt-5-mini"
            if not os.environ.get("OPENAI_API_KEY", "").strip():
                parser.exit(2, "请在启动 KiCad 或命令行之前设置 OPENAI_API_KEY 环境变量。\n")
            if args.task_file:
                task = args.task_file.read_text(encoding="utf-8-sig")
            elif args.task is not None:
                task = args.task
            else:
                task = input("请输入电路需求：\n")
            if not task.strip():
                raise ValueError("电路需求不能为空。")
            out = args.output_dir or Path(__file__).resolve().parent / "runs" / datetime.now().strftime("netlist_%Y%m%d_%H%M%S_%f")
            print(f"OpenAI {os.environ['OPENAI_MODEL']}  |  {out.resolve()}", flush=True)
            result = run_gpt_netlist(task.strip(), out.resolve(), args.symbols, **checks)
            warnings = result.get("warnings", [])
            if not result["success"]:
                errors = result.get("errors") or ["生成器未返回可导出的设计。"]
                detail = result.get("needs_input") or "\n".join(str(error) for error in errors)
                print(f"生成失败：{detail}", file=sys.stderr)
                return 1
            print(f"模型调用次数：{result['model_calls']}")
            paths = result["paths"]
        print(f"网表已保存：{paths['design.net']}")
        print(f"原理图已保存：{paths['design.kicad_sch']}", flush=True)
        if args.show:
            from kicad_display import open_schematic

            open_schematic(Path(paths["design.kicad_sch"]))
    except (OSError, ValueError, RuntimeError, ImportError, EOFError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        for line in warning_lines(warnings):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
