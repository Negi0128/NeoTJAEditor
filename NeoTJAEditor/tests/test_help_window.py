"""ヘルプ: 本文の記号と字下げが消えないこと、載せた見本が動くこと。"""
import json
import re
import unittest

from gui_support import real_qt_test
from neotja.dialogs import help_window as h


class HelpBodyTest(unittest.TestCase):
    @real_qt_test
    def test_symbols_and_indent_survive(self):
        from PySide6.QtGui import QTextDocument
        d = QTextDocument()
        d.setHtml(h.body_html("a <名前>.tja\n  b\n<pre>def f():\n    x &lt; 1 < 2</pre>\nc"))
        text = d.toPlainText().replace("\u00a0", " ")
        self.assertEqual(text, "a <名前>.tja\n  b\ndef f():\n    x &lt; 1 < 2\nc")

    def test_pre_is_closed(self):
        for k, body in h.CHAPTERS.items():
            self.assertEqual(body.count("<pre>"), body.count("</pre>"), k)

    def test_plugin_samples_work(self):
        from neotja import plugins
        pre = re.findall(r"<pre>(.*?)</pre>", h.CHAPTERS["プラグインを作る"], re.S)
        info = json.loads(next(p for p in pre if p.startswith("{")))
        self.assertEqual(info["api"], plugins.API_VERSION)
        said, cmds, events = [], {}, {}

        class Neo:
            get_selection = staticmethod(lambda: None)
            get_text = staticmethod(lambda: "1020,\n3000,")
            message = staticmethod(said.append)
            status = staticmethod(said.append)
            add_command = staticmethod(cmds.__setitem__)
            on = staticmethod(events.__setitem__)
        samples = [p for p in pre if p.startswith("def setup")]
        self.assertEqual(len(samples), 2)
        for code in samples:
            ns = {}
            exec(code, ns)
            ns["setup"](Neo)
        cmds["音符を数える"]()
        events["after_save"]("x.tja")
        self.assertEqual(said, ["音符は 3 個くらい", "保存しました"])
        # 載せた名前が、いまの API に全部ある。
        api = plugins.PluginAPI
        for name in set(re.findall(r"neo\.(\w+)\(", h.CHAPTERS["プラグインを作る"])):
            self.assertTrue(hasattr(api, name), name)


if __name__ == "__main__":
    unittest.main()
