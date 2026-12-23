"""プレビュー(再生画面)を別の窓へ切り離す(利用者の希望 2026-12-20)。

使い道は2つ。
  * プレビューだけで操作する … 再生画面・作譜ペイン・シークバーをまるごと移す
  * 録画・配信               … F11 で操作するものを消して、ゲーム画面だけにする

作り直すのではなく、右ペインに居る GamePreviewWindow を**そのまま**この窓の
子へ移す。再生・音・譜面の状態は動かさないので、鳴らしたまま出し入れできる。
描く枚数も増えない。窓を閉じると元の場所へ戻る。"""
from PySide6.QtCore import QByteArray, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import QWidget

#: QWidget の「大きさの上限なし」。
_NO_MAX = 16777215


def popout_icon(popped, color):
    """「別の窓へ出す」「元へ戻す」の絵。角の開いた枠と、外/内へ向く矢印。"""
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(QColor(color), 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline([QPointF(*a) for a in
                    ((30, 12), (10, 12), (10, 54), (52, 54), (52, 34))])
    p.drawLine(QPointF(28, 36), QPointF(54, 10))
    head = (((28, 18), (28, 36), (46, 36)) if popped
            else ((38, 10), (54, 10), (54, 26)))
    p.drawPolyline([QPointF(*a) for a in head])
    p.end()
    return QIcon(pm)


class PreviewPopout(QWidget):
    #: 中身の原寸。出したときの窓の大きさはいつもこれ。
    BASE_W, BASE_H = 1280, 720
    MIN_SIZE = (640, 400)
    #: 窓を伸ばしたときに広げる上限。
    MAX_SCALE = 3.0

    def __init__(self, main):
        # 親は付けない。付けると本体を最小化したとき一緒に消える。
        super().__init__(None, Qt.Window)
        self._main = main
        self._active = False
        self._picture = False
        self._fitting = False
        #: 絵だけにする前の (モード, 窓の大きさ, 最大化していたか)。
        self._before_picture = None
        self._saved_splitter = None
        self.setWindowTitle("NeoTJAEditor プレビュー")
        self.setWindowIcon(main.windowIcon())
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("PreviewPopout { background: #000000; }")
        # 引きずっているあいだ毎回合わせ直すと重いので、少しまとめる。
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(30)
        self._fit_timer.timeout.connect(self._fit)
        sc = QShortcut(QKeySequence(Qt.Key_F11), self)
        sc.activated.connect(self.toggle_picture_only)
        self._sc_esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._sc_esc.activated.connect(lambda: self.set_picture_only(False))
        self._sc_esc.setEnabled(False)      # 作譜の Esc を横取りしない

    # ------------------------------------------------------------------
    @property
    def _dock(self):
        return self._main.preview_dock

    @property
    def _gpw(self):
        return self._main.preview_dock.game_preview_window

    def is_active(self):
        """いま切り離しているか。"""
        return self._active

    def is_picture_only(self):
        return self._picture

    # ------------------------------------------------------------------
    def pop_out(self):
        if self._active:
            self.showNormal() if self.isMinimized() else self.show()
            self.raise_()
            self.activateWindow()
            return
        main, gpw = self._main, self._gpw
        self._active = True
        # 並びの向き・比率ごと覚えておき、戻すときに書き戻す。
        self._saved_splitter = main.splitter.saveState()
        gpw.set_embed_resized_cb(self._on_gpw_refit)
        gpw.setParent(self)
        self._dock.set_bar_inside(True)
        main.enter_popout_layout()
        self._place()
        gpw.show()
        self.show()
        self._dock.sync_popout_button(True)
        self._fit()
        self.activateWindow()
        self._focus_content()

    def pop_in(self):
        """元の場所へ戻す。"""
        if not self._active:
            return
        self.set_picture_only(False)
        main, gpw = self._main, self._gpw
        # 本体が最小化のままだと、戻った先が見えず消えたように見える。
        main.unminimize()
        self._fit_timer.stop()
        main.config_data["popout_geometry"] = bytes(
            self.saveGeometry().toBase64()).decode("ascii")
        self._active = False
        gpw.set_embed_resized_cb(None)
        gpw.setParent(main.player_host)
        self._dock.set_bar_inside(False)
        main.leave_popout_layout(self._saved_splitter)
        gpw.show()
        self.hide()
        self._dock.sync_popout_button(False)
        self._focus_content()

    def _focus_content(self):
        dock = self._dock
        if dock.MODE_EDIT is not None and dock.bottom_stack.currentIndex() == dock.MODE_EDIT:
            dock.chart_edit.setFocus(Qt.OtherFocusReason)
        else:
            dock.game_screen.setFocus(Qt.OtherFocusReason)

    def closeEvent(self, event):
        self.pop_in()
        event.accept()

    # ------------------------------------------------------------------
    # 絵だけ(録画・配信用)
    # ------------------------------------------------------------------
    def toggle_picture_only(self):
        self.set_picture_only(not self._picture)

    def set_picture_only(self, on):
        """操作するものを全部消して、ゲーム画面だけを原寸(1280x720)で出す。

        下にページを置くモード(作譜・音声波形など)は画面が半分の高さ
        なので、そのあいだだけ通常再生へ切り替える。"""
        on = bool(on)
        if on == self._picture or not self._active:
            return
        dock, gpw = self._dock, self._gpw
        if on:
            self._before_picture = (dock.bottom_stack.currentIndex(),
                                    self.size(), self.isMaximized())
            if self.isMaximized():
                self.showNormal()
            self._picture = True
            if dock._bottom_page_shown:
                dock.set_bottom_mode(dock.MODE_TITLE)
            dock.set_mode_locked(True)
            gpw.set_view_only(True)
        else:
            mode, size, maximized = self._before_picture
            self._picture = False
            dock.set_mode_locked(False)
            gpw.set_view_only(False)
            if dock.bottom_stack.currentIndex() != mode:
                dock.set_bottom_mode(mode)
            self.setMaximumSize(_NO_MAX, _NO_MAX)
            self.setMinimumSize(*self.MIN_SIZE)
            self.resize(size)
            if maximized:
                self.showMaximized()
        self._sc_esc.setEnabled(on)
        self._fit()
        self._focus_content()

    # ------------------------------------------------------------------
    # 大きさ
    # ------------------------------------------------------------------
    def _place(self):
        """前に閉じた場所へ、決まった大きさで置く(利用者の希望 2026-12-24)。

        覚えておくのは場所だけ。伸ばしたり最大化したりして閉じても、次は
        いつもの大きさで出る。"""
        geo = self._main.config_data.get("popout_geometry", "")
        placed = bool(geo) and self.restoreGeometry(
            QByteArray.fromBase64(geo.encode("ascii")))
        self.setWindowState(Qt.WindowNoState)
        scr = (self.screen() if placed else None) or self._main.screen()
        size = self._natural_size(scr)
        self.resize(size)
        if placed and scr is not None:
            # 小さくして閉じた場所のままだと、右や下へはみ出すことがある。
            a = scr.availableGeometry()
            g = self.geometry()
            self.move(self.x() - max(0, g.right() - a.right()),
                      self.y() - max(0, g.bottom() - a.bottom()))

    def _natural_size(self, scr):
        """出したときの窓の大きさ(1280x720)。モニタに入らなければ縮める。"""
        s = 1.0
        if scr is not None:
            a = scr.availableGeometry()
            s = min(1.0, a.width() / float(self.BASE_W),
                    (a.height() - 40) / float(self.BASE_H))
        return QSize(int(self.BASE_W * s), int(self.BASE_H * s + 0.5))

    def _on_gpw_refit(self):
        # モード切替などで中身の高さが変わった。呼ばれたのは寸法を決めて
        # いる最中なので、落ち着いてから合わせる。
        if not self._fitting:
            self._fit_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._active and not self._picture:
            self._fit_timer.start()

    def _fit(self):
        """窓に収まるいちばん大きい倍率にして、真ん中へ置く。"""
        if not self._active or self._fitting:
            return
        self._fitting = True
        try:
            dock, gpw = self._dock, self._gpw
            if self._picture:
                if gpw.scaled_host.scale() != 1.0:
                    dock.apply_preview_scale(1.0)
                gpw.refit()
                gpw.move(0, 0)
                self.setFixedSize(gpw.size())
                return
            self.setMinimumSize(*self.MIN_SIZE)
            # 下の段には縮まない部品があり、高さは倍率どおりに変わらない。
            # 当ててから測り直して詰める。
            for _ in range(4):
                s0 = gpw.scaled_host.scale() or 1.0
                s = min(self.width() / float(self.BASE_W),
                        self.height() / (gpw.height() / s0))
                s = max(0.25, min(self.MAX_SCALE, s))
                if abs(s - 1.0) < 0.005:
                    s = 1.0     # ほぼ原寸なら、いちばん軽い等倍の道を通す
                if abs(s - s0) < 0.005:
                    break
                dock.apply_preview_scale(s)
                gpw.refit()
            gpw.move(max(0, (self.width() - gpw.width()) // 2),
                     max(0, (self.height() - gpw.height()) // 2))
        finally:
            self._fitting = False
