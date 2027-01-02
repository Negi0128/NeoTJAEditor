"""成績の画面の「出てくる動き」の部品。演奏の成績と段位の成績で使う。

どれも u(0〜1)だけで絵が決まる。u = 1 の絵は、止まっているときの絵と同じ
(動き終わった瞬間に字の大きさや場所が変わらない)。
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient

#: 押す動きの、押し終わる所(u)。残りは光が消えるまで。
HIT = 0.32


def out(u):
    """はじめ速く、終わりはゆっくり。"""
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


def pop(p, cx, cy, u, draw, big=0.75):
    """大きく出て、少し縮みすぎてから定位置へ。(cx, cy) が真ん中。"""
    if u >= 1.0:
        draw()
        return
    if u < 0.6:
        k = 1.0 + big * (1.0 - u / 0.6) ** 2
    else:
        k = 1.0 - 0.07 * math.sin((u - 0.6) / 0.4 * math.pi)
    p.save()
    p.setOpacity(p.opacity() * min(1.0, u / 0.3))
    p.translate(cx, cy)
    p.scale(k, k)
    p.translate(-cx, -cy)
    draw()
    p.restore()


def stamp(p, cx, cy, u, draw):
    """上から落ちてきて押される。光(burst)は別に描く。"""
    if u >= 1.0:
        draw()
        return
    if u < HIT:
        v = u / HIT
        k, a = 1.0 + 1.9 * (1.0 - v * v), min(1.0, v * 1.6)
    else:
        v = (u - HIT) / (1.0 - HIT)
        k, a = 1.0 - 0.09 * math.sin(min(1.0, v * 2.6) * math.pi), 1.0
    p.save()
    p.setOpacity(p.opacity() * a)
    p.translate(cx, cy)
    p.scale(k, k)
    p.translate(-cx, -cy)
    draw()
    p.restore()


def rolling(text, u, tick):
    """数字が回って、下の桁から止まっていく。桁の数は初めから終わりと同じ。"""
    n = sum(c.isdigit() for c in text)
    if u >= 1.0 or not n:
        return text
    fixed, i, got = int(max(0.0, u) * (n + 1)), n, []
    for c in text:
        if c.isdigit():
            i -= 1
            if i >= fixed:
                c = str((tick * 7 + i * 3 + tick * i) % 10)
        got.append(c)
    return "".join(got)


def whiten(pm):
    """同じ形の真っ白な絵(光った瞬間に重ねる)。"""
    im = QPixmap(pm.size())
    im.setDevicePixelRatio(pm.devicePixelRatio())
    im.fill(Qt.transparent)
    q = QPainter(im)
    q.drawPixmap(0, 0, pm)
    q.setCompositionMode(QPainter.CompositionMode_SourceIn)
    q.fillRect(QRectF(0, 0, pm.width(), pm.height()), QColor(255, 255, 255))
    q.end()
    return im


def burst(p, cx, cy, r, u, color, sparks=0):
    """押した瞬間の光と輪、飛び散る粒。u は押し終わってからの 0〜1。"""
    if not 0.0 < u < 1.0:
        return
    c = QColor(color)
    p.save()
    p.setPen(Qt.NoPen)
    if u < 0.5:
        a = (1.0 - u / 0.5) ** 2
        g = QRadialGradient(QPointF(cx, cy), r * 1.5)
        g.setColorAt(0, QColor(255, 255, 255, int(190 * a)))
        g.setColorAt(0.45, QColor(c.red(), c.green(), c.blue(), int(120 * a)))
        g.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0))
        p.setBrush(g)
        p.drawEllipse(QPointF(cx, cy), r * 1.5, r * 1.5)
    v = out(u)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), int(230 * (1 - u) ** 1.5)),
                  r * 0.16 * (1 - u) + 0.5))
    p.drawEllipse(QPointF(cx, cy), r * (0.6 + 1.1 * v), r * (0.6 + 1.1 * v))
    p.setPen(Qt.NoPen)
    for i in range(sparks):
        ang = (i + 0.37 * (i % 3)) * 2 * math.pi / sparks
        far = r * (0.5 + (1.15 + 0.5 * ((i * 7) % 5) / 4) * v)
        x, y = cx + math.cos(ang) * far, cy + math.sin(ang) * far + r * 0.7 * u * u
        d = r * (0.075 + 0.045 * (i % 3)) * (1 - u) ** 0.7
        k = QColor(255, 255, 255) if i % 3 == 0 else c
        p.setBrush(QColor(k.red(), k.green(), k.blue(), int(255 * (1 - u) ** 0.6)))
        p.drawPolygon(QPolygonF([QPointF(x, y - d * 1.5), QPointF(x + d, y),
                                 QPointF(x, y + d * 1.5), QPointF(x - d, y)]))
    p.restore()
