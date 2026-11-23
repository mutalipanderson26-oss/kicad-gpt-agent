from pathlib import Path

import pcbnew


class GptCircuitAction(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "GPT 电路生成器"
        self.category = "电路设计"
        self.description = "输入电路需求，生成原理图并在 KiCad 中打开"
        self.show_toolbar_button = True
        self.icon_file_name = str(Path(__file__).with_name("icon.png").resolve())
        self._dialog = None

    def Run(self):
        import wx
        from .dialog import CircuitDialog

        if not self._dialog:
            parent = wx.FindWindowByName("PcbFrame") or wx.GetApp().GetTopWindow()
            self._dialog = CircuitDialog(parent)
        self._dialog.Show()
        self._dialog.Raise()
        self._dialog.focus_input()
