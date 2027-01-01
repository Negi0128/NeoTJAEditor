"""画面の切り替えのフェード。PlayerHost の画面の重ね(QStackedWidget)の代わりに使う。

- cross … いまの画面を1枚の絵に撮って上に重ね、新しい画面へ切り替えてから
  その絵を薄くしていく(クロスフェード)。
- black … いまの画面の上で黒を濃くし、真っ黒になったところで切り替え、
  黒を薄くしていく。GL の窓(native)の上にはふつうのウィジェットを重ねても
  OS の窓の下に沈んで見えないので、画面自身が黒を描ける相手
  (supports_fade_dim / set_fade_dim を持つ再生画面)には、上に重ねる代わりに
  その黒の濃さを動かす(入るときも出るときも)。描けない native の画面は
  今までどおり真っ黒からそのまま切り替える。

あとで結果画面などの切り替えにもそのまま使う。
"""

import shiboken6
from PySide6.QtCore import QEasingCurve, QEvent, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget


#: 横へ滑らせる切り替えの動く幅(画面の幅に対して)と長さ(ms)。
SLIDE_RATIO = 0.09
SLIDE_MS = 150


class _FadeOverlay(QWidget):
    """フェードの絵。cross のときは新しい画面も1枚の絵(under)にして下に敷き、
    自分だけで塗りきる(不透明)。こうしないと1コマごとに下の画面
    (曲名表示・Player の地の光)まで描き直しになり、1コマ 15ms 前後 GUI を
    ふさいで、そのあいだ流れている試聴の音声コールバックが GIL を待たされた。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.pixmap = None
        #: 新しい画面の絵(cross のときだけ)。撮るまでは None。
        self.under = None
        #: under を撮る口(1回目に要ったときに呼ぶ)。
        self.under_fn = None
        self.opacity = 0.0
        #: cross のとき新しい画面が入ってくる向き(+1 右から / -1 左から / 0 その場)。
        self.step = 0
        self.hide()

    def set_opaque(self, on):
        self.setAttribute(Qt.WA_OpaquePaintEvent, bool(on))

    def paintEvent(self, ev):
        p = QPainter(self)
        op = max(0.0, min(1.0, self.opacity))
        if self.pixmap is not None and self.under_fn is not None:
            # cross: 下に新しい画面、上に前の画面を op の濃さで。
            # 最初のコマ(op=1)は前の画面だけで塗りきれるので、新しい画面を
            # 撮るのは薄くなり始めてから(撮る重さを1コマに重ねない)。
            if op < 1.0:
                if self.under is None:
                    fn = self.under_fn
                    self.under = fn() if fn is not None else None
                if self.under is not None and self.step:
                    # 前の画面はその場に置いたまま、新しい画面を濃くしながら
                    # 横から滑らせて定位置へ(端に隙間が出ない)。
                    p.drawPixmap(self.rect(), self.pixmap)
                    p.setOpacity(1.0 - op)
                    dx = int(round(self.step * SLIDE_RATIO * self.width() * op * op))
                    p.drawPixmap(self.rect().translated(dx, 0), self.under)
                    p.end()
                    return
                if self.under is not None:
                    p.drawPixmap(self.rect(), self.under)
                else:
                    p.fillRect(self.rect(), QColor(0, 0, 0))
            p.setOpacity(op)
            p.drawPixmap(self.rect(), self.pixmap)
            p.end()
            return
        p.setOpacity(op)
        if self.pixmap is not None:
            p.drawPixmap(self.rect(), self.pixmap)
        else:
            p.fillRect(self.rect(), QColor(0, 0, 0))
        p.end()

    # 切り替えのあいだは押せない(重ねた絵の下の画面へ届かせない)。
    def mousePressEvent(self, ev):
        ev.accept()


class _SlideOver(_FadeOverlay):
    """1回きりの切り替え(slide_over)。終わったら自分で片付く。"""

    def __init__(self, parent, old, new, step, ms):
        super().__init__(parent)
        self.setGeometry(parent.rect())
        self.pixmap, self.under, self.step = old, new, step
        self.under_fn = _no_grab         # under はもう撮ってある
        self.opacity = 1.0
        self.set_opaque(True)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(ms)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._tick)
        self._anim.finished.connect(self._finish)
        self.show()
        self.raise_()
        self._anim.start()

    def _tick(self, v):
        self.opacity = float(v)
        self.update()

    def _stop(self):
        global _slide
        self._anim.stop()
        self.hide()
        self.pixmap = self.under = self.under_fn = None
        if _slide is self:
            _slide = None

    def _finish(self):
        """動き終わった。アニメの合図の中なので、捨てるのは後で。"""
        self._stop()
        self.deleteLater()


#: いま動いている slide_over。いつも1つだけ。
_slide = None


def _no_grab():
    return None


def cancel_slide():
    """動いている slide_over を今すぐ片付ける。

    後で捨てる(deleteLater)形だと、窓を閉じてそのまま終わるときに捨てる番が
    回って来ず、終了の片付けの順で落ちることがあった。ここで消しきる。"""
    ov = _slide
    if ov is not None:
        ov._stop()
        if shiboken6.isValid(ov):
            shiboken6.delete(ov)


def snap(widget):
    """いま見えている絵。重ねた画面(QStackedWidget)は、出している1枚だけを撮る
    (全体を撮ると、隠れている画面の部品まで支度が走って 0.5 秒かかった)。"""
    if not widget.isVisible():
        return None
    cur = widget.currentWidget() if isinstance(widget, QStackedWidget) else None
    return (cur if cur is not None and cur.size() == widget.size() else widget).grab()


def slide_over(parent, old, step, ms=SLIDE_MS):
    """parent の上で、前の絵 old から今の中身へ滑らせる(1回きり)。

    ランチャー ⇔ Player のように、ふつうの QStackedWidget を替えたあとに使う。"""
    global _slide
    cancel_slide()
    if old is None or old.isNull() or not parent.isVisible():
        return
    _slide = _SlideOver(parent, old, snap(parent), step, ms)


class FadeStack(QStackedWidget):
    """フェードで切り替えられる QStackedWidget。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._overlay = _FadeOverlay(self)
        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_value)
        self._anim.finished.connect(self._on_finished)
        self._phase = None
        self._target = None
        self._done_cb = None
        self._ms = 350
        #: 黒を自分で描いてもらっている画面(フェードの間だけ)。
        self._dim_widget = None
        #: 絵を重ねる相手。上の帯も一緒に切り替えるなら、帯を含む親を渡す。
        self._canvas = self
        #: 画面を替える直前に1回だけ呼ぶもの(上の帯の出し入れ)。
        self._switch_cb = None

    def set_canvas(self, widget):
        self._canvas = widget
        self._overlay.setParent(widget)
        self._overlay.hide()

    def fit_canvas(self):
        """重ねる相手の大きさが変わった(相手の resizeEvent から呼ぶ)。

        イベントフィルタで見張らない — アプリを終えるときの片付けの最中にも
        呼ばれて、落ちることがあった。"""
        self._overlay.setGeometry(self._canvas.rect())

    def _switch(self, widget):
        cb, self._switch_cb = self._switch_cb, None
        if cb is not None:
            cb()
        self.setCurrentWidget(widget)

    def is_fading(self):
        return self._phase is not None

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._overlay.setGeometry(self._canvas.rect())

    # ------------------------------------------------------------------
    # 出す前に大きさを決める。QStackedWidget は**いま出ている画面だけ**に
    # 大きさを渡すので、初めて出す画面は前の(既定の)大きさのまま1コマ
    # 塗られ、resizeEvent で置く部品(結果画面のボタンなど)が一瞬ずれて
    # 見えていた。切り替える前・絵に撮る前に、ここで大きさと中の配置を
    # 済ませておく。
    def presize(self, widget):
        if widget is None:
            return
        r = self.contentsRect()
        if r.width() <= 0 or r.height() <= 0:
            return
        if widget.geometry() != r:
            widget.setGeometry(r)
        if widget.testAttribute(Qt.WA_PendingResizeEvent):
            # 隠れている部品の resizeEvent は「出す直前」まで待たされる。
            # 配置をここで確定させるため、今すぐ届ける。
            QApplication.sendEvent(widget, _resize_event(widget))
            widget.setAttribute(Qt.WA_PendingResizeEvent, False)
        QApplication.sendPostedEvents(widget, QEvent.LayoutRequest)
        lay = widget.layout()
        if lay is not None:
            lay.activate()

    def setCurrentWidget(self, widget):
        self.presize(widget)
        super().setCurrentWidget(widget)

    def setCurrentIndex(self, index):
        self.presize(self.widget(index))
        super().setCurrentIndex(index)

    def fade_to(self, widget, mode="cross", ms=350, done=None, step=0,
                on_switch=None):
        """widget へフェードで切り替える。done は終わったときに呼ぶ。
        step は cross のとき新しい画面が入ってくる向き(進む +1 / 戻る -1)。
        on_switch は画面が替わる直前に呼ぶ。"""
        self._finish_now()
        self._target = widget
        self._done_cb = done
        self._switch_cb = on_switch
        self._ms = max(1, int(ms))
        ov = self._overlay
        ov.setGeometry(self._canvas.rect())
        ov.step = 0
        self.presize(widget)
        ov.under = None
        ov.under_fn = None
        ov.set_opaque(False)
        if mode == "cross":
            cur = self.currentWidget()
            whole = self._canvas is not self
            ov.pixmap = ((self._canvas if whole else cur).grab()
                         if cur is not None else None)
            self._switch(widget)
            if ov.pixmap is not None:
                # 帯ごと撮るときは、重ねた絵が写らないように出す前に撮る。
                ov.under = self._canvas.grab() if whole else None
                ov.under_fn = widget.grab
                ov.step = step
                ov.set_opaque(True)
            # 押したらすぐ動き出す(ゆっくり始めると遅れて感じる)。
            self._start("out", 1.0, 0.0, self._ms, QEasingCurve.OutCubic)
        else:
            ov.pixmap = None
            cur = self.currentWidget()
            if cur is not None and cur is not widget and _dim_capable(cur):
                # 再生画面から出る: 画面自身に黒を濃くしてもらう。
                self._dim_widget = cur
                _set_dim(cur, 0.0)
                self._start("in", 0.0, 1.0, self._ms // 2)
                return
            self._start("in", 0.0, 1.0, self._ms // 2)
        ov.opacity = self._anim.startValue()
        ov.show()
        ov.raise_()

    def _start(self, phase, a, b, ms, curve=QEasingCurve.InOutQuad):
        self._phase = phase
        self._anim.stop()
        # 値を入れ替えるだけで前の位置の値が流れてくる(終わった位置で
        # 終点を替えると、その値が出る)。始める前の分は受けない。
        self._anim.blockSignals(True)
        self._anim.setDuration(max(1, ms))
        self._anim.setStartValue(float(a))
        self._anim.setEndValue(float(b))
        self._anim.setEasingCurve(curve)
        self._anim.blockSignals(False)
        self._anim.start()

    def _on_value(self, v):
        w = self._dim_widget
        if w is not None:
            _set_dim(w, float(v))
            return
        self._overlay.opacity = float(v)
        self._overlay.update()

    def _on_finished(self):
        if self._phase == "in":
            # 真っ黒。ここで切り替えて、黒を薄くする。
            prev, self._dim_widget = self._dim_widget, None
            target = self._target
            ms = self._ms - self._ms // 2
            if _dim_capable(target):
                # 先に真っ黒にしてから出す(1コマも素の絵を見せない)。
                _set_dim(target, 1.0)
                self._switch(target)
                self._overlay.hide()
                if prev is not None and prev is not target:
                    _set_dim(prev, 0.0)
                self._dim_widget = target
                self._start("out", 1.0, 0.0, ms)
                return
            self._switch(target)
            if prev is not None:
                _set_dim(prev, 0.0)
            if getattr(target, "native_gl", False):
                self._end()         # GL の窓の上には重ねられない
                return
            self._overlay.under = None
            self._overlay.under_fn = None
            self._overlay.set_opaque(False)
            self._overlay.opacity = 1.0
            self._overlay.show()
            self._overlay.raise_()
            self._overlay.update()
            self._start("out", 1.0, 0.0, ms)
            return
        self._end()

    def _clear_dim(self):
        w, self._dim_widget = self._dim_widget, None
        if w is not None:
            _set_dim(w, 0.0)

    def _release_overlay(self):
        ov = self._overlay
        ov.hide()
        ov.pixmap = None
        ov.under = None
        ov.under_fn = None
        ov.set_opaque(False)

    def _end(self):
        self._phase = None
        self._clear_dim()
        self._release_overlay()
        cb, self._done_cb = self._done_cb, None
        if cb is not None:
            cb()

    def _finish_now(self):
        """途中のフェードを打ち切る(次のフェードや画面の直接切り替えの前)。"""
        if self._phase is None:
            return
        self._anim.stop()
        if self._target is not None:
            self._switch(self._target)
        self._phase = None
        self._clear_dim()
        self._release_overlay()
        self._done_cb = None

    def cancel(self):
        self._finish_now()


def _dim_capable(widget):
    """画面自身が黒を描けるか(再生画面)。"""
    fn = getattr(widget, "supports_fade_dim", None)
    try:
        return bool(fn()) if fn is not None else False
    except Exception:  # noqa: BLE001
        return False


def _set_dim(widget, v):
    fn = getattr(widget, "set_fade_dim", None)
    if fn is not None:
        try:
            fn(v)
        except Exception:  # noqa: BLE001
            pass


def _resize_event(widget):
    from PySide6.QtGui import QResizeEvent
    return QResizeEvent(widget.size(), widget.size())
