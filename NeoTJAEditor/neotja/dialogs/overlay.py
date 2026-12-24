"""ダイアログを、別の窓ではなく指定した窓の**中**に重ねて出す。

プレビューを切り出して配信しているとき、変換の窓が別の窓だと配信に映らない
(配信ソフトは窓を1つずつ取り込むため。利用者の要望 2026-12-24)。
出しているあいだは、ふつうのモーダルな窓と同じく後ろを触れない。
"""
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QScrollArea, QToolButton,
    QVBoxLayout, QWidget,
)

from neotja import theme as theme_mod

_INPUT = {QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
          QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.ContextMenu,
          QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride,
          QEvent.Shortcut, QEvent.InputMethod, QEvent.TouchBegin,
          QEvent.TabletPress, QEvent.DragEnter, QEvent.Drop}


class _TitleBar(QWidget):
    """つかむと動かせる見出し。"""

    def __init__(self, card, text, close):
        super().__init__(card)
        self._card = card
        self._grab = None
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 4, 0)
        self.setFixedHeight(32)
        lab = QLabel(text)
        lab.setStyleSheet("background: transparent; border: none;")
        row.addWidget(lab, 1)
        btn = QToolButton()
        btn.setText("✕")
        btn.setAutoRaise(True)
        btn.setStyleSheet("QToolButton { background: transparent; border: none;"
                          " padding: 4px 8px; }")
        btn.setFocusPolicy(Qt.NoFocus)
        btn.clicked.connect(close)
        row.addWidget(btn)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._grab = ev.globalPosition().toPoint() - self._card.pos()

    def mouseMoveEvent(self, ev):
        if self._grab is not None and ev.buttons() & Qt.LeftButton:
            self._card.moved = True
            self._card.parentWidget().put(ev.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, _ev):
        self._grab = None


class _Card(QFrame):
    moved = False


class _Overlay(QWidget):
    """host をうすく覆い、その上にダイアログの札を置く。"""

    def __init__(self, dlg, host):
        super().__init__(host)
        self._dlg, self._host = dlg, host
        c = theme_mod.COLORS
        card = self.card = _Card(self)
        card.setObjectName("overlayCard")
        card.setStyleSheet("#overlayCard { background: %s; border: 1px solid %s; }"
                           % (c["bg"], c["border"]))
        col = QVBoxLayout(card)
        col.setContentsMargins(1, 1, 1, 1)
        col.setSpacing(0)
        self.bar = _TitleBar(card, dlg.windowTitle(), dlg.reject)
        self.bar.setObjectName("overlayTitle")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        self.bar.setStyleSheet("#overlayTitle { background: %s; }" % c["bg3"])
        col.addWidget(self.bar)
        # 窓より背が高いとき(譜面データを開いたときなど)は中で送る。
        self.area = QScrollArea()
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setFocusPolicy(Qt.NoFocus)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        dlg.setWindowFlags(Qt.Widget)
        # QDialog は出るときに自分で場所を決め直す。それを止める。
        dlg.setAttribute(Qt.WA_Moved, True)
        self.area.setWidget(dlg)
        col.addWidget(self.area)
        host.installEventFilter(self)
        dlg.installEventFilter(self)
        QApplication.instance().installEventFilter(self)
        self.setGeometry(host.rect())
        self.fit()

    def done(self):
        QApplication.instance().removeEventFilter(self)
        self._host.removeEventFilter(self)
        self._dlg.removeEventFilter(self)
        self.area.takeWidget()
        self._dlg.setParent(None)
        self.hide()
        self.deleteLater()

    def fit(self):
        """札の大きさをダイアログに合わせ、動かしていなければ真ん中へ。"""
        bar = self.bar.height()
        h = min(self._dlg.height(), self.height() - bar - 10)
        w = self._dlg.width()
        if h < self._dlg.height():
            w += self.area.verticalScrollBar().sizeHint().width()
        w = min(w, self.width() - 10)
        self.area.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if h < self._dlg.height()
            else Qt.ScrollBarAlwaysOff)
        self.card.resize(max(1, w) + 2, max(1, h) + bar + 2)
        self.put(self.card.pos() if self.card.moved else QPoint(
            (self.width() - self.card.width()) // 2,
            (self.height() - self.card.height()) // 2))

    def put(self, pos):
        """窓の外へ出ない所へ置く。"""
        self.card.move(
            max(0, min(pos.x(), self.width() - self.card.width())),
            max(0, min(pos.y(), self.height() - self.card.height())))

    def _inside(self, obj):
        """この札の中の部品か(コンボの一覧のような、そこから出た窓も含む)。"""
        while obj is not None:
            if obj is self:
                return True
            obj = obj.parentWidget() if isinstance(obj, QWidget) else None
        return False

    def eventFilter(self, obj, ev):
        t = ev.type()
        if obj is self._dlg and t == QEvent.Resize:
            self.fit()
        elif obj is self._host and t == QEvent.Resize:
            self.setGeometry(self._host.rect())
            self.fit()
        elif t == QEvent.Close and isinstance(obj, QWidget) and obj in (
                self._host, self._main()):
            # 後ろの窓は閉じさせない。先にこの札を閉じる。
            ev.ignore()
            self._dlg.reject()
            return True
        elif t in _INPUT and isinstance(obj, QWidget) \
                and QApplication.activeModalWidget() in (None, self._dlg) \
                and QApplication.activePopupWidget() is None:
            if not self._inside(obj):
                return True             # 後ろは触れない
            if t == QEvent.ShortcutOverride:
                # 再生などのショートカットに、打っている字を取られない。
                ev.accept()
                return True
        return False

    def _main(self):
        return getattr(self._host, "_main", None)

    # 余白を押しても、余ったキーが来ても、後ろへは渡さない。
    def mousePressEvent(self, ev):
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()

    def keyPressEvent(self, ev):
        ev.accept()

    def keyReleaseEvent(self, ev):
        ev.accept()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))
        p.end()


def exec_inside(dlg, host):
    """dlg を host の中に重ねて出し、閉じるまで待つ。戻りは exec() と同じ。"""
    over = _Overlay(dlg, host)
    over.show()
    over.raise_()
    try:
        return dlg.exec()
    finally:
        over.done()
