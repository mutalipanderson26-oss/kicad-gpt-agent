from queue import Empty, SimpleQueue
from pathlib import Path
from threading import Thread

import pcbnew
import wx

from .launcher import generate_from_prompt, output_directory


def _generate(task, output, events, checks=None):
    try:
        outcome = generate_from_prompt(task, output, **(checks or {}))
    except Exception as exc:
        outcome = "error", f"生成中断。\n{exc}"
    events.put(outcome)


class VerificationDialog(wx.Dialog):
    def __init__(self, parent, initial):
        super().__init__(parent, title="校验设置", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.checks = initial.copy()
        body = wx.BoxSizer(wx.VERTICAL)
        body.Add(wx.StaticText(self, label="独立参考设计（可选）"), 0, wx.BOTTOM, self.FromDIP(4))
        self.golden = wx.FilePickerCtrl(self, path=str(initial.get("golden", "")), message="选择参考设计",
                                        wildcard="参考设计 (*.json;*.xml;*.net)|*.json;*.xml;*.net|所有文件|*.*",
                                        style=wx.FLP_OPEN | wx.FLP_FILE_MUST_EXIST | wx.FLP_USE_TEXTCTRL)
        body.Add(self.golden, 0, wx.EXPAND)
        self.topology = wx.CheckBox(self, label="仅比较引脚连接，忽略网络名称")
        self.topology.SetValue(initial.get("topology_only", False))
        body.Add(self.topology, 0, wx.TOP, self.FromDIP(4))
        body.Add(wx.StaticLine(self), 0, wx.EXPAND | wx.TOP | wx.BOTTOM, self.FromDIP(10))
        body.Add(wx.StaticText(self, label="正包络方向（可选，三项同时填写）"), 0, wx.BOTTOM, self.FromDIP(4))
        fields = wx.FlexGridSizer(cols=2, vgap=self.FromDIP(4), hgap=self.FromDIP(8))
        fields.AddGrowableCol(1)
        self.terminals = []
        for label, value in zip(("二极管位号", "阳极网络", "阴极网络"), initial.get("positive_envelope", ("", "", ""))):
            fields.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            field = wx.TextCtrl(self, value=value)
            fields.Add(field, 1, wx.EXPAND)
            self.terminals.append(field)
        body.Add(fields, 0, wx.EXPAND)
        body.Add(self.CreateSeparatedButtonSizer(wx.OK | wx.CANCEL), 0, wx.TOP | wx.EXPAND, self.FromDIP(12))
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(body, 1, wx.ALL | wx.EXPAND, self.FromDIP(14))
        self.SetSizerAndFit(outer)
        self.SetMinSize(self.FromDIP((460, 300)))
        self.SetSize((max(self.GetSize().width, self.GetMinSize().width),
                      max(self.GetSize().height, self.GetMinSize().height)))
        self.CentreOnParent()
        self.golden.GetTextCtrl().Bind(wx.EVT_TEXT, self._toggle_mode)
        self._toggle_mode()
        self.Bind(wx.EVT_BUTTON, self._accept, id=wx.ID_OK)

    def _toggle_mode(self, event=None):
        present = bool(self.golden.GetTextCtrl().GetValue().strip())
        self.topology.Enable(present)
        if not present:
            self.topology.SetValue(False)
        if event:
            event.Skip()

    def _accept(self, _event):
        checks = {}
        path = self.golden.GetTextCtrl().GetValue().strip().strip('"')
        if path:
            target = Path(path).expanduser()
            if not target.is_file():
                wx.MessageBox("找不到所选的参考设计文件。", "校验设置", wx.OK | wx.ICON_ERROR, self)
                return
            checks["golden"] = str(target.resolve())
            if self.topology.GetValue():
                checks["topology_only"] = True
        pins = tuple(field.GetValue().strip() for field in self.terminals)
        if any(pins):
            if not all(pins) or pins[1] == pins[2]:
                wx.MessageBox("请同时填写二极管位号、阳极网络和阴极网络，且两端网络必须不同。",
                              "校验设置", wx.OK | wx.ICON_ERROR, self)
                return
            checks["positive_envelope"] = pins
        self.checks = checks
        self.EndModal(wx.ID_OK)


class CircuitDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="GPT 电路生成器", name="KiCadGptCircuitDialog",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.events = SimpleQueue()
        self.timer = wx.Timer(self)
        self.busy = False
        self.checks = {}

        form = wx.BoxSizer(wx.VERTICAL)
        title = wx.StaticText(self, label="电路需求")
        title.SetFont(title.GetFont().Bold())
        form.Add(title, 0, wx.BOTTOM, self.FromDIP(3))
        form.Add(wx.StaticText(self, label="可写明供电电压、元件型号、引脚和连接要求。"),
                 0, wx.BOTTOM, self.FromDIP(8))
        self.prompt = wx.TextCtrl(self, style=wx.TE_MULTILINE)
        form.Add(self.prompt, 1, wx.EXPAND)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.settings = wx.Button(self, label="校验设置…")
        row.Add(self.settings, 0, wx.RIGHT, self.FromDIP(8))
        self.progress = wx.Gauge(self, range=100, size=self.FromDIP((125, 12)))
        row.Add(self.progress, 0, wx.ALIGN_CENTER_VERTICAL)
        self.progress.Hide()
        row.AddStretchSpacer()
        self.button = wx.Button(self, label="生成并在 KiCad 中打开")
        row.Add(self.button, 0)
        form.Add(row, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, self.FromDIP(10))
        self.feedback = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.BORDER_NONE,
                                    size=self.FromDIP((-1, 73)))
        self.feedback.SetBackgroundColour(self.GetBackgroundColour())
        form.Add(self.feedback, 0, wx.EXPAND)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(form, 1, wx.EXPAND | wx.ALL, self.FromDIP(16))
        self.SetSizer(outer)
        self.SetMinSize(self.FromDIP((440, 305)))
        self.SetSize(self.FromDIP((630, 400)))
        self.CentreOnParent()

        self.button.Bind(wx.EVT_BUTTON, self._submit)
        self.settings.Bind(wx.EVT_BUTTON, self._settings)
        self.prompt.Bind(wx.EVT_KEY_DOWN, self._key)
        self.Bind(wx.EVT_TIMER, self._poll, self.timer)
        self.Bind(wx.EVT_CLOSE, self._close)

    def focus_input(self):
        if not self.busy:
            self.prompt.SetFocus()

    def _settings(self, _event):
        with VerificationDialog(self, self.checks) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.checks = dialog.checks
                self.settings.SetLabel("校验设置（已启用）…" if self.checks else "校验设置…")
                self.Layout()

    def _key(self, event):
        if event.ControlDown() and event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._submit(event)
        else:
            event.Skip()

    def _submit(self, _event):
        if self.busy:
            return
        task = self.prompt.GetValue().strip()
        if not task:
            self.feedback.ChangeValue("请先输入想画的电路。")
            self.focus_input()
            return
        board = pcbnew.GetBoard()
        output = output_directory(board.GetFileName() if board else "")
        self.busy = True
        self.prompt.SetEditable(False)
        self.button.Disable()
        self.settings.Disable()
        self.progress.Show()
        self.progress.Pulse()
        self.Layout()
        self.feedback.ChangeValue("正在生成原理图并检查连接，完成后会打开 KiCad。")
        Thread(target=_generate, args=(task, output, self.events, self.checks.copy()), daemon=True, name="KiCad GPT").start()
        self.timer.Start(150)

    def _poll(self, _event):
        try:
            kind, message = self.events.get_nowait()
        except Empty:
            self.progress.Pulse()
            return
        self.timer.Stop()
        self.busy = False
        self.progress.Hide()
        self.prompt.SetEditable(True)
        self.button.Enable()
        self.settings.Enable()
        self.feedback.ChangeValue(("生成失败。\n" if kind == "error" else "") + message)
        self.Layout()
        if self.IsShown():
            self.focus_input()

    def _close(self, event):
        if self.busy and event.CanVeto():
            # Keep the pending request available when the user reopens this tool.
            self.Hide()
            event.Veto()
        else:
            self.Destroy()
