"""「曲を再読み込み」の結果。前に読んだときから変わった TJA を調べて、一覧で見せる。

比べる相手は Player を開いたとき(2回目からは前の再読み込み)の、ファイルの
更新日時と大きさ。登録フォルダの中と、履歴・保存済み・プレイリストの曲を見る。
"""
import os

from PySide6.QtCore import QObject, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from neotja.player import look, song_lists
from neotja.player.pad_nav import DECIDE, MOVE

#: 並べる件数。これより多いぶんは「ほか N件」。
SHOW = 10
ADDED, CHANGED, REMOVED = "追加", "変更", "削除"
_ORDER = (ADDED, CHANGED, REMOVED)


class _Scan(QThread):
    """登録フォルダの中と1曲ずつの TJA の {道の鍵: (道, 更新日時, 大きさ)}。"""

    done = Signal(object, object, object)     # (worker, {フォルダ: {…}}, {…})

    def __init__(self, roots, singles, parent=None):
        super().__init__(parent)
        self._roots, self._singles = list(roots), list(singles)
        self._stop = False

    def cancel(self):
        self._stop = True

    def _walk(self, root):
        out, left = {}, [root]
        while left and not self._stop:
            try:
                with os.scandir(left.pop()) as it:
                    for e in it:
                        if e.name[-4:].lower() == ".tja":
                            st = e.stat()
                            out[song_lists.path_key(e.path)] = (e.path, st.st_mtime_ns, st.st_size)
                        elif e.is_dir(follow_symlinks=False):
                            left.append(e.path)
            except OSError:
                continue
        return out

    def run(self):
        # つながっていないフォルダは読まない(中身が全部消えたことにしない)。
        roots = {song_lists.path_key(r): self._walk(r) for r in self._roots if os.path.isdir(r)}
        singles = {}
        for p in self._singles:
            try:
                st = os.stat(p)
                singles[song_lists.path_key(p)] = (p, st.st_mtime_ns, st.st_size)
            except OSError:
                singles[song_lists.path_key(p)] = (p, None, None)      # 見つからない
        if not self._stop:
            self.done.emit(self, roots, singles)


def compare(old, new):
    """前と今の (フォルダ, 1曲ずつ) から [(種類, 道)]。

    前に見ていないフォルダ・曲は、足したばかりなので変更に数えない。"""
    found = {}
    for root in set(old[0]) & set(new[0]):
        a, b = old[0][root], new[0][root]
        for k in set(a) | set(b):
            if k not in a:
                found[k] = (ADDED, b[k][0])
            elif k not in b:
                found[k] = (REMOVED, a[k][0])
            elif a[k][1:] != b[k][1:]:
                found[k] = (CHANGED, b[k][0])
    for k in set(old[1]) & set(new[1]):     # 一覧から外しただけの曲は、消えたと言わない
        was, now = old[1][k], new[1][k]
        if k not in found and now[1:] != was[1:]:
            kind = REMOVED if now[1] is None else ADDED if was[1] is None else CHANGED
            found[k] = (kind, now[0])
    return sorted(found.values(), key=lambda f: (
        _ORDER.index(f[0]), song_lists.natural_key(os.path.basename(f[1]))))


class ChangeTracker(QObject):
    """前に読んだときの様子を覚えて、変わった TJA を返す。"""

    found = Signal(object)          # [(種類, 道)]

    def __init__(self, roots, singles, parent=None):
        super().__init__(parent)
        self._get_roots, self._get_singles = roots, singles
        self._seen = None
        self._worker = None
        self._report = False

    def busy(self):
        return self._worker is not None

    def remember(self):
        """いまの様子を覚える。もう覚えているフォルダは、そのまま比べる相手に残す。"""
        if self._worker is None:
            self._start(False)

    def check(self):
        """いまの様子を前と比べる。結果は found。"""
        self._report = True         # 覚えている途中なら、それが終わってから
        if self._worker is None:
            self._start(True)

    def _start(self, report):
        w = _Scan(self._get_roots(), self._get_singles(), self)
        w.report = report
        w.done.connect(self._on_done)
        w.finished.connect(self._on_finished)
        self._worker = w
        w.start()

    def _on_done(self, w, roots, singles):
        if w is not self._worker:
            return
        now = (roots, singles)
        if self._seen is None:
            self._seen = ({}, {})
        if w.report:
            self._report = False
            got = compare(self._seen, now)
            self._seen = (dict(self._seen[0], **roots), singles)
            self.found.emit(got)
        else:
            self._seen = (dict(roots, **self._seen[0]), dict(singles, **self._seen[1]))

    def _on_finished(self):
        w, self._worker = self._worker, None
        if w is not None:
            w.deleteLater()
        if self._report:
            self._start(True)

    def shutdown(self):
        from neotja.player.library_view import detach_worker
        w, self._worker = self._worker, None
        if w is not None:
            w.done.disconnect()
            w.finished.disconnect()
            detach_worker(w)


class ReloadNotice(QWidget):
    """画面の真ん中に出す結果の板。F・J・Enter・Esc・クリックで閉じる。"""

    sound_requested = Signal(str)

    INK = {ADDED: QColor("#6fb6f2"), CHANGED: QColor("#f2c94c"), REMOVED: QColor("#e0705c")}

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.items, self.more = [], 0
        self._back_to = None
        self.hide()

    def open_notice(self, found):
        """found は [(種類, 道)]。"""
        from PySide6.QtWidgets import QApplication
        self.items = []
        for kind, path in found[:SHOW]:
            name = (os.path.splitext(os.path.basename(path))[0] if kind == REMOVED
                    else song_lists.song_info(path)["title"])
            self.items.append((kind, name))
        self.more = max(0, len(found) - SHOW)
        if not self.isVisible():
            self._back_to = QApplication.focusWidget()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self.update()

    def close_notice(self):
        if not self.isVisible():
            return
        self.sound_requested.emit("don")
        back, self._back_to = self._back_to, None
        try:
            if back is not None and back.isVisible():
                back.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass
        self.hide()

    def drop(self):
        self._back_to = None
        self.hide()

    def keyPressEvent(self, ev):
        if not ev.isAutoRepeat() and ev.key() not in MOVE and (
                ev.key() in DECIDE or ev.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape)):
            self.close_notice()
        ev.accept()

    def mousePressEvent(self, ev):
        self.close_notice()
        ev.accept()

    def wheelEvent(self, ev):
        ev.accept()

    def lines(self):
        """見出しの下に並べる字 [(種類, 字)]。種類が空なら、ふつうの字。"""
        if not self.items:
            return [("", "変更はありませんでした")]
        return self.items + ([("", "ほか %d件" % self.more)] if self.more else [])

    def paintEvent(self, ev):
        s = max(0.3, min(self.width() / 1920.0, self.height() / 988.0))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 150))
        rows = self.lines()
        rh = 54 * s
        w, h = 1000 * s, (116 + 24 + 112) * s + rh * len(rows)
        r = QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        p.fillRect(r, QColor(31, 31, 31))
        p.setPen(QPen(QColor(161, 161, 161, 150), 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)
        white = QColor(245, 245, 245)
        look.text_mid(p, r.center().x(), r.top() + 58 * s, "曲の再読み込みを行いました", 36 * s, white)
        left, right = r.left() + 56 * s, r.right() - 56 * s
        p.setPen(QPen(QColor(161, 161, 161, 110), 1))
        y = r.top() + 108 * s
        p.drawLine(int(left), int(y), int(right), int(y))
        cy = y + 20 * s + rh / 2
        for kind, text in rows:
            if kind:
                look.text_at(p, left, cy, kind, 24 * s, self.INK[kind])
                x = left + 84 * s
                px, got = look.fit_text(text, look.song_font, 30 * s, right - x, rh * .96)
                look.draw_lines(p, x, cy - len(got) * px * look.LINE / 2, got, px,
                                look.song_font, white)
            else:
                look.text_mid(p, r.center().x(), cy, text, 27 * s, QColor(205, 205, 205))
            cy += rh
        b = QRectF(r.center().x() - 150 * s, r.bottom() - 88 * s, 300 * s, 60 * s)
        p.fillRect(b, look.SELECT)
        look.text_mid(p, b.center().x(), b.center().y(), "OK", 28 * s, look.TEXT_ON)
        p.end()
