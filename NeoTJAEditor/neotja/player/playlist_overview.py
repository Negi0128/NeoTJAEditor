"""連続再生の最初に出すプレイリストの照会画面(利用者の指定 2026-11-19)。

左にプレイリストのジャケット(無ければ1曲目のジャケット、それも無ければ
No Image)・題・説明と、「再生する」「やめる」、右に選んだ範囲の曲と曲数。
自動の連続再生でもここは自分で進まない。Enter / Space = 再生する、Esc = やめる。

全曲終わったあとも同じ画面を「もう一度再生」で出す(set_finished)。
"""

import os

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor

from neotja.player import look
from neotja.player.canvas import Canvas, SongColumn, paint_jacket
from neotja.player.difficulty import FlatButton
from neotja.player.pad_nav import PadNav


def entries_of(items, first=1):
    """プレイリストの項目から set_playlist に渡す行を作る(番号は first から)。"""
    from neotja.player import playlists, song_lists
    out = []
    for n, item in enumerate(items, start=first):
        path = item.get("path") or ""
        if not os.path.isfile(path):
            out.append((n, os.path.splitext(os.path.basename(path))[0], None, None, True))
            continue
        info = song_lists.song_info(path)
        courses = info.get("courses") or []
        levels = dict(courses)
        course = item.get("course")
        if course not in levels:
            course = playlists.default_course(courses)
        out.append((n, info.get("title") or os.path.basename(path), course,
                    levels.get(course), not levels))
    return out


class PlaylistOverviewPage(Canvas):
    """プレイリストの照会画面。"""

    play_requested = Signal()
    quit_requested = Signal()
    sound_requested = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(cfg, parent)
        self.desc = ""
        self.count = 0
        self.scroll = SongColumn(self)
        self.btn_play = FlatButton("再生する", parent=self)
        self.btn_quit = FlatButton("やめる", True, self)
        for b in (self.btn_play, self.btn_quit):
            b.setFocusPolicy(Qt.TabFocus)
        self.btn_play.clicked.connect(self.request_play)
        self.btn_quit.clicked.connect(self.request_quit)
        self.pad = PadNav(lambda: [self.btn_play, self.btn_quit], self.sound_requested.emit,
                          first=lambda: self.btn_play)

    @property
    def rows(self):
        return self.scroll.rows

    # ------------------------------------------------------------------
    def set_playlist(self, pl, entries, jacket_pixmap=None):
        """pl: プレイリスト。entries: [(番号, 曲名, コース, レベル, 見つからないか)]。"""
        self.title = pl.get("title", "")
        self.desc = pl.get("description", "") or ""
        self._jacket = jacket_pixmap
        self.count = sum(1 for e in entries if not e[4])
        self.scroll.set_entries(entries)
        self.scroll.verticalScrollBar().setValue(0)
        self.touch()

    def set_finished(self, on):
        """全曲終わったあとの出し方(「もう一度再生」)にする / 戻す。"""
        self.btn_play.setText("もう一度再生" if on else "再生する")

    def request_play(self):
        self.sound_requested.emit("don")
        self.play_requested.emit()

    def request_quit(self):
        self.sound_requested.emit("back")
        self.quit_requested.emit()

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self.btn_play.setFocus(Qt.OtherFocusReason)     # 開いたらすぐ叩ける

    def keyPressEvent(self, ev):
        if self.pad.key(ev):
            ev.accept()
            return
        if not ev.isAutoRepeat():
            k = ev.key()
            if k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                (self.pad.current() or self.btn_play).click()
            elif k == Qt.Key_Escape:
                self.request_quit()
        ev.accept()

    # ------------------------------------------------------------------
    def layout_parts(self):
        self.put(self.btn_play, 90, 920, 600, 92)
        self.put(self.btn_quit, 710, 920, 310, 92)
        self.scroll.set_scale(self.place()[0])
        self.scroll.setGeometry(self.map_rect(1130, 152, 740, 888).toRect())

    def paint_still(self, p, over):
        full = self.full()
        p.fillRect(QRectF(1090, full.y(), full.right() - 1090, full.height()), QColor(38, 38, 39))
        ink = QColor(240, 240, 241)
        look.text_at(p, 1130, 76, "%d曲" % self.count, 46, ink)
        p.fillRect(QRectF(1130, 124, 740, 2), QColor(90, 90, 91))
        paint_jacket(p, self._jacket, QRectF(90, 110, 520, 520), 54)
        px, lines = look.fit_text(self.title, look.song_font, 92, 930, 130 if self.desc else 220)
        y = look.draw_lines(p, 90, 668, lines, px, look.song_font, ink)
        if self.desc:
            px, lines = look.fit_text(self.desc, look.ui_font, 28, 930, 900 - y - 14, keep=1.0)
            look.draw_lines(p, 90, y + 14, lines, px, look.ui_font, QColor(185, 185, 186))
