"""Player の操作音: System の音を読む・無ければドン・カッへ。結果は数字を1つずつ。"""
import os
import sys
import tempfile
import unittest
import wave
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gui_support import real_qt_test  # noqa: E402
from neotja import skin_cache  # noqa: E402
from neotja.mixer_engine import MixerCore  # noqa: E402
from neotja.player import ui_sound  # noqa: E402


class Eng:
    def __init__(self, sr=48000):
        self.device_sr, self.core, self.cmds = sr, MixerCore(sr), []
        post = self.core.post
        self.core.post = lambda c: (self.cmds.append(c), post(c))

    def played(self):
        return [c[1] for c in self.cmds if c[0] == "ui_now"]


def system(d, names):
    base = os.path.join(d, "TNDE-R", "Sounds")
    os.makedirs(base, exist_ok=True)
    for n in names:                          # 中身は wav(読む側は中身で見る)
        os.makedirs(os.path.dirname(os.path.join(base, n)), exist_ok=True)
        with wave.open(os.path.join(base, n), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(48000)
            f.writeframes((np.full(4800, 8000)).astype("<i2").tobytes())


class UiSoundTests(unittest.TestCase):
    def _sounds(self, eng, d):
        p = mock.patch.object(skin_cache, "find_system_dir", lambda cfg=None: (d, [], None))
        p.start()
        self.addCleanup(p.stop)
        return ui_sound.UiSounds(lambda: self.eng, {})

    def test_from_system_loaded_once_per_engine(self):
        self.eng = first = Eng()
        with tempfile.TemporaryDirectory() as d:
            system(d, ui_sound.FILES.values())
            s = self._sounds(self.eng, d)
            s.play("back")                   # まだ読めていない: 待たせずドン
            self.assertEqual(first.played(), ["don"])
            s.preload().join()
            s.preload().join()
            for k in ui_sound.FILES:
                s.play(k)
                s.play(k)
            self.assertEqual(first.played()[1:], ["ui_" + k for k in ui_sound.FILES for _ in "12"])
            self.assertEqual(sum(c[0] == "sfx" for c in first.cmds), len(ui_sound.FILES))
            self.assertGreater(float(np.abs(first.core.render(480)).max()), 0.1)
            self.eng = Eng(44100)            # 排他に入ると別のエンジンになる
            s.preload().join()
            self.assertEqual(sum(c[0] == "sfx" for c in self.eng.cmds), len(ui_sound.FILES))

    def test_without_system(self):
        self.eng = Eng()
        s = self._sounds(self.eng, None)
        for k in ("back", "jump", "swap", "menu", "error", "pom",
                  "crown_gold", "don", "ka"):
            s.play(k)
        self.assertEqual(self.eng.played(), ["don", "ka", "don", "don", "don", "ka"])


class RevealTests(unittest.TestCase):
    @real_qt_test
    def test_numbers_one_by_one_then_crown(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from neotja.player import results
        vals = {"cleared": True, "note_count": 5, "good": 5, "ok": 0, "bad": 0, "score": 1000000}
        page = results.ResultsPage({"master_volume": 0.0})
        now = [0.0]
        page._clock = lambda: now[0]
        got, out = [], []
        page.sound_requested.connect(got.append)
        page.retry_requested.connect(lambda: out.append(1))
        page.resize(960, 540)
        page.show()
        page.set_result("x.tja", "Oni", 10, vals)
        self.assertEqual(page._u("good"), 1.0)           # 頼まなければ全部出ている
        page.hide_values()
        self.assertEqual(page._u("good"), 0.0)
        page.start_reveal()
        for _ in range(200):
            if not page.revealing():
                break
            now[0] += .05
            page._reveal_tick()
            page.grab()
        self.assertEqual([k for k in got if k != "rank"], ["gauge"] + ["pom"] * 6 + ["crown_rainbow"])
        moved = page.grab().toImage()
        page.set_result("x.tja", "Oni", 10, vals)       # 動き終わった絵は、初めから止まった絵と同じ
        self.assertEqual(moved, page.grab().toImage())
        # 途中で叩いたら残りを出すだけ。次の1打で決まる。
        del got[:]
        page.set_result("x.tja", "Oni", 10, dict(vals, good=4, ok=1))
        page.hide_values()
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual((got, out, page.revealing()), (["crown_gold"], [], False))
        QTest.keyClick(page, Qt.Key_F)
        self.assertEqual((got, out), (["crown_gold", "don"], [1]))
        page.deleteLater()


class PauseHoverTests(unittest.TestCase):
    @real_qt_test
    def test_resting_mouse_does_not_pick(self):
        from PySide6.QtCore import QPoint
        from neotja.player import pause_menu as pm
        at = [QPoint(5, 5)]
        cursor = type("C", (), {"pos": staticmethod(lambda: QPoint(at[0]))})
        with mock.patch.object(pm, "QCursor", cursor):
            menu = pm.PauseMenu()
            menu.resize(1280, 720)
            menu.open()
            menu.items[2]._hover()
            self.assertEqual(menu.current, 0)
            at[0] = QPoint(6, 5)                 # 動かしたら選ぶ
            menu.items[2]._hover()
            self.assertEqual(menu.current, 2)
        menu.deleteLater()


if __name__ == "__main__":
    unittest.main()
