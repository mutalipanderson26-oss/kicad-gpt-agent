"""Launch the external generator, leaving its model dependencies outside KiCad's interpreter."""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4


PLUGIN_DIR = Path(__file__).resolve().parent


def _path(value, base):
    return (base / Path(os.path.expandvars(value)).expanduser()).resolve()


def _interpreter(setting, program_dir, plugin_dir):
    if setting:
        path = _path(setting, plugin_dir)
        if not path.is_file() and len(Path(setting).parts) == 1:
            found = shutil.which(setting)
            if found:
                path = Path(found)
        candidates = [path]
    else:
        windows = os.name == "nt"
        prefixes = [program_dir / ".venv" / ("Scripts" if windows else "bin")]
        if windows:
            prefixes.extend([Path.home() / "anaconda3/envs/circuitron", Path.home() / "miniconda3/envs/circuitron"])
        for entry in os.get_exec_path():
            folder = Path(entry)
            if entry and folder.name.casefold() != "windowsapps" and not (folder / "pcbnew.exe").is_file():
                prefixes.append(folder)
        names = ("pythonw.exe", "python.exe") if windows else ("python3", "python")
        candidates = [prefix / executable for prefix in prefixes for executable in names]
    for candidate in candidates:
        if candidate.is_file():
            windowed = candidate.with_name("pythonw.exe")
            if candidate.name.lower() == "python.exe" and windowed.is_file():
                return windowed.resolve()
            return candidate.resolve()
    raise ValueError("找不到独立 Python 环境。请设置 CIRCUIT_PYTHON，或在插件 launcher.json 中指定 python。")


def resolve_backend(plugin_dir=PLUGIN_DIR):
    plugin_dir = Path(plugin_dir).resolve()
    config_file = plugin_dir / "launcher.json"
    config = json.loads(config_file.read_text(encoding="utf-8-sig")) if config_file.exists() else {}
    if not isinstance(config, dict):
        raise ValueError("插件 launcher.json 应为包含 program_dir 和可选 python 路径的 JSON 对象。")
    location = os.environ.get("KICAD_GPT_HOME") or config.get("program_dir", "backend")
    python = os.environ.get("CIRCUIT_PYTHON") or config.get("python")
    if not isinstance(location, str) or not location.strip() or (python is not None and not isinstance(python, str)):
        raise ValueError("插件的 program_dir 和 python 应为文件路径字符串。")
    program_dir = _path(location, plugin_dir)
    script = program_dir / "run_gpt_netlist.py"
    if not script.is_file():
        raise FileNotFoundError(f"找不到电路生成程序 {script}。请检查插件 launcher.json 中的 program_dir。")
    return _interpreter(python, program_dir, plugin_dir), script


def output_directory(board_file):
    override = os.environ.get("KICAD_GPT_OUTPUT_DIR")
    if override:
        base = Path(os.path.expandvars(override)).expanduser().resolve()
    elif board_file and Path(board_file).is_file():
        base = Path(board_file).resolve().parent / "GPT原理图"
    else:
        base = Path.home() / "Documents" / "KiCad-GPT" / "runs"
    return base / (datetime.now().strftime("netlist_%Y%m%d_%H%M%S") + "_" + uuid4().hex[:10])


def _child_environment(python):
    env = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(name, None)
    prefix = python.parent
    if prefix.name.casefold() == "scripts" and (prefix.parent / "pyvenv.cfg").exists():
        prefix = prefix.parent
    directories = [python.parent, prefix / "Library/bin", prefix / "DLLs", prefix / "Scripts"]
    env["PATH"] = os.pathsep.join([*(str(p) for p in directories if p.is_dir()), env.get("PATH", "")])
    env["PYTHONIOENCODING"] = "utf-8"
    # Portable installations can often be located through the running PCB Editor.
    kicad_root = Path(sys.executable).resolve().parent.parent
    if (kicad_root / "bin" / ("kicad-cli.exe" if os.name == "nt" else "kicad-cli")).is_file():
        env.setdefault("KICAD_INSTALL_DIR", str(kicad_root))
    return env


def generate_from_prompt(task, output_dir, *, golden=None, topology_only=False, positive_envelope=None):
    """Return a status and display text; the worker has no GUI dependencies."""
    python, script = resolve_backend()
    with TemporaryDirectory(prefix="kicad_gpt_") as temp:
        task_file = Path(temp) / "request.txt"
        task_file.write_text(task, encoding="utf-8")
        command = [str(python), "-X", "utf8", str(script), "--task-file", str(task_file),
                   "--output-dir", str(output_dir), "--open"]
        if golden:
            command.extend(["--golden", str(golden)])
        if topology_only:
            command.append("--topology-only")
        if positive_envelope:
            command.extend(["--positive-envelope", *positive_envelope])
        completed = subprocess.run(command, cwd=script.parent, env=_child_environment(python),
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = completed.stdout.splitlines()
    notes = "".join("\n" + line for line in lines if line.startswith("设计警告："))
    saved = next((line.removeprefix("原理图已保存：").strip() for line in reversed(lines)
                  if line.startswith("原理图已保存：")), None)
    if completed.returncode:
        detail = (completed.stderr.strip() or completed.stdout.strip() or f"退出码 {completed.returncode}")[-2500:]
        if saved:
            return "error", f"原理图已保存，打开 KiCad 时遇到问题。\n{saved}\n{detail}{notes}"
        return "error", detail + notes
    path = Path(saved) if saved else Path(output_dir) / "design.kicad_sch"
    if not path.is_file():
        return "error", f"生成程序已退出，未找到预期原理图。\n{path}"
    if notes:
        return "warning", f"原理图已保存并交给 KiCad 打开。{notes}\n{path}"
    return "done", f"已生成原理图并交给 KiCad 打开。\n{path}"
