"""F1 で開く設定の板(曲の一覧・TJAを開く画面・成績・プレイリストの照会画面)。

中身は難易度選択・入口の設定と同じ SettingsPanel。画面の上に重ねた透明な面の
右から出す。面が下の画面へのキーとクリックを止めるので、開いているあいだに
下の曲が動かない。外を押す・Esc・「戻る」・もう一度 F1 で閉じる。
"""
from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRect, Qt, Signal
from PySide6.QtWidgets import QApplication, QWidget

from neotja.player.difficulty import DifficultyPage, SettingsPanel


class SettingsDrawer(QWidget):
    sound_requested = Signal(str)
    closed = Signal()

    def __init__(self, cfg, parent):
        super().__init__(parent)
        self.cfg = cfg
        self.panel = SettingsPanel(self)
        self.panel.with_art = False         # 曲ごとの項目
        self.panel.btn_art.hide()
        self.panel.sound_requested.connect(self.sound_requested)
        self.panel.changed.connect(lambda *_: self.sound_requested.emit("don"))
        self.panel.calibrate_requested.connect(lambda: self.sound_requested.emit("don"))
        self.panel.closed.connect(self.close_panel)
        self._anim = QPropertyAnimation(self.panel, b"pos", self)
        self._anim.setDuration(100)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_done)
        self._closing = False
        self._back_to = None
        self._s = 0.0
        self.hide()

    def is_open(self):
        return self.isVisible() and not self._closing

    def open_panel(self):
        if self.is_open():
            return
        self._back_to = QApplication.focusWidget()
        self._closing = False
        self.panel.set_values(self.cfg)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._place()
        self._slide(QPoint(self.width(), 0), self._rect().topLeft())
        self.sound_requested.emit("don")
        self.panel.focus_first()

    def close_panel(self, sound=True):
        if not self.is_open():
            return
        self._closing = True
        if sound:
            self.sound_requested.emit("back")
        self._slide(self.panel.pos(), QPoint(self.width(), 0))

    def drop(self):
        """すぐに片付ける(画面が替わるとき)。"""
        self._anim.stop()
        self._closing = False
        self._back_to = None
        self.hide()

    def _slide(self, a, b):
        self._anim.stop()
        self._anim.setStartValue(a)
        self._anim.setEndValue(b)
        self._anim.start()

    def _on_done(self):
        if not self._closing:
            return
        back = self._back_to
        self.drop()
        try:
            if back is not None and back.isVisible():
                back.setFocus(Qt.OtherFocusReason)
        except RuntimeError:            # 開いているあいだに消えた部品
            pass
        self.closed.emit()

    def _rect(self):
        w = int(min(self.width() * 0.4, 480 * self._s))
        return QRect(self.width() - w, 0, w, self.height())

    def _place(self):
        """板の大きさ(難易度選択と同じ 1600x900 の数で作ってある)。"""
        s = max(0.55, min(self.width() / 1600.0, self.height() / 830.0))
        if abs(s - self._s) > 0.001:
            self._s = s
            self.setStyleSheet(DifficultyPage._qss(s))
            self.panel.apply_scale(s)
        self.panel.setGeometry(self._rect())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.isVisible():
            self._place()

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.close_panel()
        ev.accept()

    def mousePressEvent(self, ev):
        self.close_panel()
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()
