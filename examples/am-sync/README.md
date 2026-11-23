# AM 调制与同步检波

这个可编辑的 KiCad 9 原理图用两片 AD633JN 演示同步检波。U1 将带直流偏置的消息信号与载波相乘，U2 将 AM 信号与外部本振相乘。两只 3.3 kΩ 电阻、两只 10 nF 电容与 OP07 构成低通级，J3 引出音频输出。J5 的 1、2、3 脚分别接外部 +15 V、地、−15 V。

![AM 调制与同步检波原理图](preview.png)

在 KiCad 中打开 [项目](design.kicad_pro) 和[原理图](design.kicad_sch)。同级的 `ProjectCustom.kicad_sym` 和 `sym-lib-table` 提供 U1、U2 的符号。可放大的[全页 SVG](design.svg)保留了图框、网络名和引脚编号。

两份网表可直接查看或用于比较。[生成器网表](design.net)记录方案中的 11 网、52 脚。[KiCad 导出网表](design.xml)来自可编辑原理图，另含下表所列的 3 个单端未接记录。发布副本将 XML 中的图纸来源写作 `design.kicad_sch`，将库位置统一写作 `${KICAD9_SYMBOL_DIR}` 或 `${KIPRJMOD}` 下的相对位置。分别解析对照后，两份网表中其余字段、层级与全部引脚连接均与各自原件一致。

## 离线复核

需要 Python 3 和 KiCad CLI，参考版本为 KiCad 9.0.7。安装并启用该版本的标准符号库后，在本目录运行以下命令。如果 `kicad-cli` 未加入 PATH，可用 `--kicad-cli` 指定可执行文件。

```shell
python verify.py
```

脚本调用 KiCad，从当前原理图导出临时 XML 网表，再逐网核对[独立引脚对照](golden.json)，逐个核对[输入方案](netlist_plan.json)中的器件位号、库标识、数值和封装。它还运行全部严重级别的 ERC，用实际结果对照下表。

| 检查 | KiCad 9.0.7 的结果 |
| --- | --- |
| 元件和具名网络 | 18 个器件，11 个具名网络，52 个指定物理引脚，各网络的引脚集合逐一相符 |
| 未接记录 | U3.1、U3.8 是有明确未连接标记的调零输入，U3.5 是符号内定义的 NC。XML 合计 14 个网络、55 个引脚记录 |
| ERC | 2 个错误，0 个警告。VCC15 上的 U1.8 与 VEE15 上的 U1.5 均为 `power_pin_not_driven`。外部电源通过 J5 的无源针脚接入，图内缺少电源输出型引脚 |
| 图纸走线 | 定稿记录显示，从 MSG_BIASED 到 AUDIO_OUT 的 8 个信号网络各自可以沿实线追完全部指定端点 |

可查看保存的 [ERC 原始报告](erc.rpt) 和[逐网、布局及 ERC 记录](qa.json)。`verify.py` 复核电气连接、器件及已知 ERC 结果。走线与布局数据来自生成定稿时的检查。工程采用默认 ERC 规则，封装字段为空。本示例的验收范围是原理图和连通性。硬件打样、同步相位误差、输出幅度与失真等模拟性能尚未验证。

## 符号来源

原理图使用 KiCad Libraries 贡献者提供的 `Amplifier_Operational:OP07`、`Connector_Generic:Conn_01x02`、`Connector_Generic:Conn_01x03`、`Device:R` 和 `Device:C`。KiCad 库采用 CC BY-SA 4.0 并附电子设计例外条款。此处提供工程及其渲染图，独立的标准符号库可通过 KiCad 安装。[KiCad 9.0.7 符号库许可](https://gitlab.com/kicad/libraries/kicad-symbols/-/blob/9.0.7/LICENSE.md) · [KiCad 库许可说明](https://www.kicad.org/libraries/license/)

`ProjectCustom:AD633JN` 是随工程提供的自定义符号。器件管脚和乘法器的工作条件可参阅 Analog Devices 的产品资料。[AD633](https://www.analog.com/en/products/ad633.html) · [OP07](https://www.analog.com/en/products/op07.html)
