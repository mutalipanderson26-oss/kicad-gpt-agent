"""Install this action plugin into the current user's KiCad 9 directory."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
from shutil import copy2
import sys
from tempfile import NamedTemporaryFile


# Shipped versions that can be updated without overwriting user edits.
PREVIOUS = {
    "backend/gpt_netlist.py": {"21d96ee90f02c3538a79363f323e3298384232e84d925faf78f2fd8055338175",
                               "1d0e976947238b0f24933e41abbc33d521082eca35ed52188e698c350bb5bf15"},
    "backend/netlist_plan.py": {"0e3f3232a230c7903a80321334d6147a70e041a1763ccda13580e3da49f7e515",
                                "2aadfc40081ac888918d1b5e1b6e98f71cc923e6b55c3f0e549090bca720bb98"},
    "backend/schematic_export.py": {"1e8cf67d63a89d476a0fd93bbaa608ca70867a9bf76c7dd165c2e89bfce3d859"},
    "backend/kicad_display.py": {"6b0b0e967a6d2a4a82b9c6e4f299c0cd193553f5a3f4aebd1dfb2d9859eac46d",
                                 "55bfa727b8c70132d261179d08c04602c5494f1e36c41b70248b2a299e37828b"},
    "backend/run_gpt_netlist.py": {"b1df9484c32dabd0b2bf671b0bd759e717e839c7b4b9287a522bb9ba63b54f80"},
    "dialog.py": {"165dc328bdaedea61121bfb81b5ec40cf8f4903b89c8120a7465ae204f9896fb"},
    "launcher.py": {"df1c9982311508fbe658d1dbe0e6fccc09c0968eb7e3de40f0278a2b52b3dec7"},
}

# Last distributed KiCad 9 plugin. Earlier known releases are listed above.
for filename, digest in {
    "backend/gpt_netlist.py": "ac4eedec0f3665b9839ec303bf8389a0ddf0a53d51c95a21f1ab8adef246a3bc",
    "backend/kicad_display.py": "70a1e8f99afbc4d713db41424a10aacbf6e40e924f977eced92b556e64f16c34",
    "backend/netlist_export.py": "35c35d5ed5d1f841032caf1ff019e554d64708c71e13dd2092eb110c6f995728",
    "backend/netlist_plan.py": "0d65ced1afc3da36457a5cc662cfbe604603ec24bd9533ee4e0072d1848d13eb",
    "backend/run_gpt_netlist.py": "66478607cd19a20bba0e30b75b2c3a0061b551ebd8486f999d6453e581573c0b",
    "backend/schematic_export.py": "89283abb4f213d83698767d2e9ae015591db9a2ccd57914d6f0a410577ffe245",
    "launcher.py": "0c48c1ccda386ce0ea99ff3222c8abfe4fa67a6b7012301bb2babf204921dca4",
}.items():
    PREVIOUS.setdefault(filename, set()).add(digest)

PACKAGE_FILES = (
    "__init__.py", "dialog.py", "icon.png", "kicad_gpt_circuit_action.py", "launcher.json", "launcher.py",
    "backend/am_sync_layout.py", "backend/electrical_netcheck.py", "backend/envelope_layout.py",
    "backend/gpt_netlist.py", "backend/kicad_display.py", "backend/netlist_export.py",
    "backend/netlist_plan.py", "backend/passive_layout.py", "backend/run_gpt_netlist.py",
    "backend/schematic_export.py", "backend/schematic_symbols.py", "backend/circuit_validation/__init__.py",
    "backend/circuit_validation/netlist/__init__.py", "backend/circuit_validation/netlist/circuit_ir.py",
    "backend/circuit_validation/netlist/kicad_netlist_parser.py",
    "backend/circuit_validation/netlist/sexpr_parser.py", "backend/util/openai_settings.py",
)


def default_plugins_dir():
    if os.name != "nt":
        raise ValueError("请用 --plugins-dir 指定 KiCad 9 的 scripting/plugins 用户目录。")
    documents = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, documents):
        raise OSError("无法找到 Windows 文档目录。")
    return Path(documents.value) / "KiCad/9.0/scripting/plugins"


def install(plugins_dir=None):
    source = Path(__file__).resolve().parent / "kicad_gpt_circuit"
    target = (Path(plugins_dir).expanduser() if plugins_dir is not None else default_plugins_dir()) / source.name
    sources = [source / name for name in PACKAGE_FILES]
    entry = source / "__init__.py"
    if not all(file.is_file() for file in sources):
        raise ValueError("请解压完整的插件目录后重新运行安装程序。")
    # Enable the plugin only after the rest of the files are present. An interrupted
    # installation can be resumed without replacing user modifications.
    todo = []
    for file in sources:
        dest = target / file.relative_to(source)
        if dest.exists():
            old_data = dest.read_bytes() if dest.is_file() else None
            if old_data is not None and file.name == "launcher.json":
                continue  # Keep the user's interpreter and backend selection during an update.
            new_data = file.read_bytes()
            old_normal = old_data.replace(b"\r\n", b"\n") if old_data is not None and file.suffix == ".py" else old_data
            new_normal = new_data.replace(b"\r\n", b"\n") if file.suffix == ".py" else new_data
            if old_normal == new_normal:
                continue
            previous = PREVIOUS.get(file.relative_to(source).as_posix(), ())
            if old_data is None or not any(hashlib.sha256(data).hexdigest() in previous for data in (old_data, old_normal)):
                raise FileExistsError(f"目标中已有不同版本的文件，请先备份已有插件：{dest}")
        todo.append((file, dest))
    for file, dest in sorted(todo, key=lambda pair: (pair[0] == entry, pair[1].exists())):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=dest.parent, delete=False) as staged:
            temp_path = Path(staged.name)
        try:
            copy2(file, temp_path)
            os.replace(temp_path, dest)
        finally:
            temp_path.unlink(missing_ok=True)
    print("插件已就绪：" + str(target))
    print("打开 KiCad 的 PCB 编辑器，在「工具 → 外部插件」中选择「GPT 电路生成器」。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="安装当前用户的 KiCad 9 PCB 编辑器动作插件")
    parser.add_argument("--plugins-dir", type=Path, help="自定义 KiCad scripting/plugins 目录")
    try:
        install(parser.parse_args().plugins_dir)
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
