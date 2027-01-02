"""配信リクエストの曲を演奏しているあいだ、画面の下に出す帯。

左の端に「配信リクエスト」の区画、白い所がいまの曲(番号・曲名・送った人)、右へ次の4曲。コメントは出さない
(利用者の指定 2027-01-02)。
ゲーム画面は OS 側の窓で、部品を重ねられないので、画面自身に描いてもらう
(game_screen.set_bottom_band)。1マスずつ絵にして1枚にまとめ、毎コマは貼るだけ。
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap, QPolygonF

from neotja.player import look
from neotja.player.request_panel import BLUE, DIM, EDGE, RED, WHITE, RequestPanel

#: 帯の高さ・「配信リクエスト」の区画の右の端・いまの曲の左と右の端(下の辺)・
#: 次の曲の幅と間。1920x1080 の数。
H, TAG, CUR0, CUR, STEP, CELL = 150, 196, 212, 704, 304, 292
#: 上の細い線。
RIM = 5
NEXT = 4
TILT = look.SLANT * 2 * H


class RequestBand:
    #: ゲーム画面(1280x720)での高さ。
    height = (H + RIM) / 1.5

    def __init__(self, now, rows):
        self._pms, self._scale, self._flat = {}, None, None
        self.cells = []
        self.set_rows(now, rows)

    def set_rows(self, now, rows):
        keys = ("no", "ticket", "title", "sender")
        cells = [{k: r.get(k) for k in keys} for r in [now] + list(rows)[:NEXT]]
        if cells == self.cells:
            return False
        self.cells, self._flat = cells, None
        return True

    def paint(self, p, scale):
        """p は 1280x720 の数で描く状態。scale はその1が何画素か。"""
        if self._scale != scale:
            self._pms, self._scale, self._flat = {}, scale, None
        if self._flat is None:          # 中身が変わるまで、1枚にまとめた絵を貼るだけ
            used = {}
            for i in range(-1, len(self.cells)):
                key = (i,) + (tuple(self.cells[i].values()) if i >= 0 else ())
                used[key] = self._pms.get(key) or self._bake(i, scale)
            self._pms = used
            (_x, base), *rest = used.values()
            flat = base.copy()
            q = QPainter(flat)
            for x, pm in rest:
                q.drawPixmap(QPointF(x / 1.5, 0), pm)
            q.end()
            self._flat = flat
        p.drawPixmap(QPointF(0, 720 - self.height), self._flat)

    def _bake(self, i, scale):
        """(左の端, 絵)。i は -1 が地、0 がいまの曲、1〜 が次の曲。"""
        k = scale / 1.5
        x, w = ((0, 1920) if i < 0 else (CUR0, CUR - CUR0 + math.ceil(TILT)) if i == 0
                else (CUR + 12 + (i - 1) * STEP, CELL + math.ceil(TILT)))
        x = math.floor(x * k) / k       # 画素にそろえる
        pm = QPixmap(math.ceil(w * k) + 1, math.ceil((H + RIM) * k))
        pm.setDevicePixelRatio(scale)
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.scale(1 / 1.5, 1 / 1.5)
        if i < 0:
            q.fillRect(QRectF(0, 0, 1920, RIM), EDGE)
            q.fillRect(QRectF(0, RIM, 1921, H), look.BASE)
            q.translate(0, RIM)
            self._face(q, TAG, CUR0 - TAG, EDGE)
            self._face(q, -60, TAG + 60, RED)
            look.draw_icon(q, "requests", 100, 45, 27, WHITE)
            look.text_mid(q, 98, 93, "配信", 28, WHITE)
            look.text_mid(q, 98, 124, "リクエスト", 28, WHITE, 168)
        else:
            q.translate(0, RIM)
            (self._now if i == 0 else self._next)(q, self.cells[i])
        q.end()
        return x, pm

    @staticmethod
    def _face(q, x, w, color):
        q.setPen(Qt.NoPen)
        q.setBrush(color)
        q.drawPolygon(QPolygonF([QPointF(x + TILT, 0), QPointF(x + w + TILT, 0),
                                 QPointF(x + w, H), QPointF(x, H)]))

    def _now(self, q, r):
        self._face(q, 0, CUR - CUR0, look.SELECT)
        look.text_mid(q, 74, H / 2, str(r["ticket"] or r["no"]), 92, RED, 104)
        self._title(q, 136, 54, r["title"], 50, look.TEXT_ON, 358)
        RequestPanel._who(q, 138, 114, r["sender"], 30, look.TEXT_ON, 290)

    def _next(self, q, r):
        self._face(q, 0, CELL, look.CARD)
        look.text_mid(q, 62, H / 2, str(r["ticket"] or r["no"]), 58, BLUE, 80)
        size, lines = look.fit_text(r["title"], look.song_font, 32, 180, 76, keep=0.55)
        look.draw_lines(q, 112, 54 - len(lines) * size * look.LINE / 2, lines, size,
                        look.song_font, WHITE)
        RequestPanel._who(q, 108, 120, r["sender"], 23, DIM, 150)

    _title = staticmethod(RequestPanel._title)
