"""演奏画面の最初の1枚を、出す前に分けて支度する(ゆぅさんの案がもと)。

最初の1枚には、ネームプレートの文字・得点の数字・曲名などの固定部分の
焼き込みと、GPU への最初の転送が重なり、黒が明けるところで 45ms ほど
止まっていた。曲名を出しているあいだと、黒にしているあいだに1つずつ
済ませる。**間に合わなければ何もしない** — 残りはふつうに描くときに作る。

判定・時計・音・画面の中身には触らない。"""
import logging

from PySide6.QtCore import QTimer
from PySide6.QtGui import QOpenGLContext, QPainter
from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLPaintDevice
from shiboken6 import isValid

#: 曲名表示が落ち着いてから始めるまでと、1つごとの間(ms)。
INTRO_WAIT, INTRO_STEP = 1150, 160
#: 黒にしているあいだの間(ms)。
BLACK_STEP = 8
#: 下ごしらえに使う、見えない GPU の面の一辺。
TINY = 64

INTRO = ("size", "score", "plate", "light", "lane")
BLACK = ("static", "plate", "light", "lane", "upload")


class PlayWarm:
    def __init__(self, host):
        self.host = host
        #: 済んだもの {名前: そのときの倍率}
        self.done = {}
        self._timer = QTimer(host)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._next)
        self._steps, self._gap, self._ok = [], 0, None

    def intro(self):
        """曲名表示に入った。"""
        h = self.host
        seq = h._seq
        self.done.clear()
        self._begin(INTRO, INTRO_WAIT, INTRO_STEP,
                    lambda: seq is not None and h._seq is seq)

    def entering(self):
        """譜面が読めて、黒へ向かう。"""
        h = self.host
        ctx = h._play_ctx
        self._begin(BLACK, 0, BLACK_STEP, lambda: ctx is not None and h._play_ctx == ctx)

    def stop(self):
        self._timer.stop()
        self._steps = []

    # ------------------------------------------------------------------
    def _begin(self, steps, wait, gap, ok):
        self._steps, self._gap, self._ok = list(steps), gap, ok
        self._timer.start(wait)

    def _next(self):
        h = self.host
        if (not self._steps or not isValid(h) or h._shutting_down or h._core is None
                or h._dan is not None or h._calib is not None or not self._ok()):
            self._steps = []
            return
        name = self._steps.pop(0)
        try:
            self._step(name)
        except Exception:  # noqa: BLE001 — 支度なので、だめなら普通に描くだけ。
            logging.getLogger(__name__).debug("play_warm %s", name, exc_info=True)
            self._steps = []
            return
        if self._steps:
            self._timer.start(self._gap)

    def _step(self, name):
        h = self.host
        screen = h._core.dock.game_screen
        if screen.isVisible() or getattr(screen, "native_screen_window", False):
            self._steps = []                # もう出ている
            return
        if name == "size":
            h.body.presize(h.play_page)     # 出すときの大きさ(=絵の倍率)を先に決める
            return
        cp = screen.chart_preview
        if not (screen._skin_ready and cp._skin_ready):
            return
        scale = screen.devicePixelRatioF() * screen._render_scale
        if name == "static":
            if not screen._bg_passthrough:
                screen._static_layer = screen._build_static_layer(scale)
                screen._static_layer_dpr = scale
            return
        if name != "upload" and abs(self.done.get(name, 0.0) - scale) < 1e-4:
            return
        if name in ("score", "plate"):
            _bake(screen, scale, name)
        else:
            _touch(screen, scale, name)
        self.done[name] = scale


def _bake(screen, scale, name):
    """字と数字を、出すときの倍率で作っておく。"""
    before = screen._dpr
    screen._dpr = scale
    try:
        if name == "plate":
            screen._nameplate_baked()
        else:
            from neotja.game_screen import SCORE_SCALE
            sheet = screen._skin.get("score_digits")
            if sheet is not None:
                screen._digit_glyphs(sheet, 10, 3, 0, SCORE_SCALE, SCORE_SCALE, 1.0)
    finally:
        screen._dpr = before


def _touch(screen, scale, name):
    """見えない小さな面へ1回描いて、GPU への転送と描き方の準備を済ませる。"""
    if not hasattr(screen, "makeCurrent") or screen.paintingActive():
        return
    from neotja import chart_preview_widget as cw
    ctx, prev = screen.context(), QOpenGLContext.currentContext()
    surface = prev.surface() if prev is not None else None
    if ctx is None or not screen.isValid() or (prev is not None and surface is None):
        return
    screen.makeCurrent()
    try:
        fbo = QOpenGLFramebufferObject(
            TINY, TINY, QOpenGLFramebufferObject.CombinedDepthStencil)
        if not fbo.isValid() or not fbo.bind():
            return
        device = QOpenGLPaintDevice(TINY, TINY)
        p = QPainter(device)
        try:
            p.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
            p.scale(scale, scale)
            p.setClipRect(1, 1, 12, 12)
            if name == "light":
                light = screen._bg_light_pm()[0]
                if light is not None:
                    p.setCompositionMode(QPainter.CompositionMode_Plus)
                    p.setOpacity(0.5)
                    p.drawPixmap(0, 0, cw.sprite_for_dpr(light, scale))
            elif name == "lane":
                cp = screen.chart_preview
                p.fillRect(cp.rect(), cp._color("bg"))
                if cp._skin_lane_main is not None:
                    cw.blit_fitted(p, 0, 0, cp.LANE_WIDTH, cp.LANE_HEIGHT,
                                   cp._skin_lane_main, scale, (0.0, 0.0))
            elif name == "upload" and screen._static_layer is not None:
                p.drawPixmap(0, 0, screen._static_layer)
        finally:
            p.end()
            fbo.release()
            del p, device, fbo              # GPU の物は、面が current のうちに放す
    finally:
        if prev is None:
            screen.doneCurrent()
        elif prev is not ctx and prev != ctx:
            prev.makeCurrent(surface)
