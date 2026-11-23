# KiCad GPT 电路生成器

在 KiCad 9 的 PCB 编辑器中输入中文电路需求，插件会生成网表和可编辑的原理图，再用原理图编辑器打开。手头已有连接方案时，也可以完全离线出图。仓库附有一个已用 KiCad 回读验收的 AM 同步检波实例。

![AM 同步检波原理图预览](examples/am-sync/preview.png)

## 打开示例

用 KiCad 打开 [示例工程](examples/am-sync/design.kicad_pro)，再打开同目录的 `design.kicad_sch`。工程旁的项目符号库和 `sym-lib-table` 用于编辑两片 AD633。沿图从左到右可读出调制、同步混频、Sallen–Key 低通和音频输出，本振由单独的端口接入。全页图可在 [SVG](examples/am-sync/design.svg) 中放大查看。

KiCad 9.0.7 回读的 11 个具名网络、52 个指定物理引脚均与独立参考连接一致。ERC 保留两项电源驱动错误。正、负 15 V 从无源连接器 J5 外接，图中没有电源输出型引脚。这次验收覆盖原理图与接线，实物性能尚未验证。[示例与验收资料](examples/am-sync/)

数字电路示例使用 74HC161 构成同步模 7 计数器，包含可编辑原理图、独立引脚参照以及保持、回卷和非法状态恢复的检查脚本。[同步模 7 参考工程](examples/mod7/)

## 从电路需求生成

1. 在 Windows 安装 KiCad 9 及标准符号库，准备独立的 Python 3.10 或更高版本。在仓库根目录运行 `python -m pip install -r requirements.txt`。
2. 在 Windows **用户环境变量**中设置 `OPENAI_API_KEY`，值填自己的 OpenAI 密钥。可用 `OPENAI_MODEL` 指定模型，默认值是 `gpt-5-mini`。有多套 Python 时，将 `CIRCUIT_PYTHON` 设为上一步所用 `python.exe` 的完整路径。
3. 双击 `install.cmd` 安装插件。打开或重新启动 **PCB 编辑器**，从工具栏点击绿色 **AI** 按钮，也可以在「工具 → 外部插件」中选择「GPT 电路生成器」。
4. 输入电路需求，点击「生成并在 KiCad 中打开」。如已打开 PCB，结果保存在该文件旁的 `GPT原理图` 目录。空白 PCB 的结果保存在用户文档目录的 `KiCad-GPT/runs` 下。

在线生成会将输入的电路需求发送给 OpenAI。密钥由运行插件的用户在本机配置。

## 从连接方案离线生成

在仓库根目录运行以下命令。使用标准符号库，安装目录中的 `kicad-cli` 可用于原生回读；没有 API 密钥也能运行此例。

```powershell
python -X utf8 kicad_gpt_circuit/backend/run_gpt_netlist.py --from-plan examples/am-sync/netlist_plan.json --golden examples/am-sync/golden.json --no-open --output-dir runs/am-sync
```

输出目录包含 `design.kicad_sch`、`design.net` 及项目自定义符号。将 `--no-open` 换成 `--open` 即可在生成后启动原理图编辑器。已有 KiCad 网表也可作为输入，参数为 `--from-netlist 文件.net`。
