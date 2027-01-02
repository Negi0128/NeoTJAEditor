"""配信リクエスト: 視聴者から届いた譜面を、届いた順に演奏する係。

受付を始めると、このPCの中だけの受け取り口(request_inbox)を開き、合作と同じ
トンネル(neotja/tunnel.py)で外からの入口を1つ作る。アプリを閉じると受付も終わる。
"""
import datetime
import os
import sqlite3
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from neotja import tunnel, user_dirs
from neotja.player.request_panel import RequestPanel

#: 届いた譜面を置くフォルダ(ユーザーデータの下)。
FOLDER = "配信リクエスト"
AUTO, BAND = "player_request_auto", "player_request_band"


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class Requests(QObject):
    #: 届いた(受け取り口の裏の流れから)。
    arrived = Signal()
    tunnel_factory = tunnel.Tunnel

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.box = self.tunnel = self._store = None
        self.link = ""
        self._since = 0.0
        #: いま演奏している(し終えた)リクエストの譜面と、その行。
        self._active = self._row = None
        self._band = None
        #: 起動してから演奏した曲の番号。薄くして、一覧に残しておく。
        self._ran = set()
        p = self.panel = RequestPanel(host)
        p.sound_requested.connect(host.sounds.play)
        p.start_requested.connect(self.start)
        p.stop_requested.connect(self.stop)
        p.copy_requested.connect(self.copy)
        p.option_changed.connect(self._set_option)
        p.row_action.connect(self._on_row)
        p.opening.connect(self.refresh)
        from neotja.player.request_badge import RequestBadge
        self.badge = RequestBadge(host)
        self.badge.clicked.connect(host.toggle_requests)
        #: 知らせ終わった曲の番号(これより大きいのが新しく届いた曲)。
        self._told, self._rang = 0, 0.0
        p.clean_requested.connect(self.clean)
        p.clean_asked.connect(self._ask_clean)
        self.arrived.connect(self.refresh, Qt.QueuedConnection)
        self.arrived.connect(self._tell_arrival, Qt.QueuedConnection)
        self.arrived.connect(self._fill_band, Qt.QueuedConnection)
        host.play_entering.connect(self._on_entering)
        host.body.currentChanged.connect(self._on_page)
        host.results.reply_sent.connect(self.reply)

    def store(self):
        if self._store is None:
            from neotja.player.request_inbox import Store
            self._store = Store(user_dirs.root() / FOLDER)
        return self._store

    def has_store(self):
        """受付を一度も使っていなければ、フォルダもファイルも作らない。"""
        return self._store is not None or (user_dirs.root() / FOLDER / "受付.sqlite3").is_file()

    def genre(self, path):
        """届いた譜面のジャンル名。ほかの譜面なら空(ふつうの決め方)。"""
        root = os.path.normcase(os.path.abspath(user_dirs.root() / FOLDER)) + os.sep
        return FOLDER if os.path.normcase(os.path.abspath(path)).startswith(root) else ""

    # --- 一覧 ------------------------------------------------------------
    def rows(self, history=False, keep=()):
        if not self.has_store():
            return []
        try:
            return self.store().rows(history, keep)
        except (OSError, sqlite3.Error):
            self.panel.tell("一覧を読めませんでした。ユーザーデータのフォルダを確認してください。")
            return []

    def refresh(self):
        from neotja.player import song_lists
        self.panel.set_state("open" if self.link else "wait" if self.box else "off",
                             time.monotonic() - self._since)
        self.panel.set_options(*(bool(self.host.cfg.get(k, True)) for k in (AUTO, BAND)))
        self.sync_badge()
        if not self.panel.isVisible():
            return
        lists = []
        for history in (False, True):
            rows = self.rows(history, () if history else self._ran)
            for r in rows:
                try:
                    r["courses"] = song_lists.song_info(str(self.store().path(r)))["courses"]
                except (ValueError, OSError):
                    r["courses"] = []
                if not os.path.isfile(r.get("saved") or ""):
                    r["saved"] = ""     # 消した・動かした写しは、もう一度保存できる
            lists.append(rows)
        self.panel.set_rows(*lists)

    # --- 受付中の札と、届いた知らせ ---------------------------------------
    def sync_badge(self, page=None):
        """受付中は、板を開ける画面にいつも出しておく。"""
        h = self.host
        page = page or h.body.currentWidget()
        on = self.box is not None and page in h.request_pages()
        h.results.title_room = 940 if on else 1800
        if on:
            self.badge.show_state("open" if self.link else "wait", len(self.rows()),
                                  page not in (h.opened, h.results))
            if self.panel.isVisible():
                self.badge.note.drop()
                self.panel.raise_()
        elif self.badge.isVisible():
            self.badge.drop()

    def _tell_arrival(self):
        if not self.badge.isVisible():  # 曲名表示・演奏中は、音も知らせも出さない
            try:
                self._told = max(self._told, self.store().newest())
            except (OSError, sqlite3.Error):
                pass
            return
        new = [r for r in self.rows() if r["no"] > self._told]
        if not new:
            return
        self._told = max(r["no"] for r in new)
        now = time.monotonic()
        if now - self._rang > 1.5:      # 続けて届いても、音は重ねない
            self._rang = now
            self.host.sounds.play("arrive")
        if not self.panel.isVisible():
            first = min(new, key=lambda r: r["no"])
            more = sum(r["folder"] == first["folder"] for r in new) - 1
            self.badge.note.tell(first["title"] + ("　ほか%d曲" % more if more else ""),
                                 first["sender"])

    # --- 履歴の片付け -----------------------------------------------------
    def _in_use(self):
        """いま鳴っている・演奏している譜面のフォルダ(消さない)。"""
        h = self.host
        paths = [self._active, h.current_song, (h._play_ctx or ("",))[0],
                 (h._result_ctx or ("",))[0]]
        return {os.path.basename(os.path.dirname(os.path.abspath(p))) for p in paths if p}

    def _ask_clean(self):
        try:
            self.panel.ask_clean(*self.store().cleanable(self._in_use()))
        except (OSError, sqlite3.Error):
            self.panel.tell("一覧を読めませんでした。ユーザーデータのフォルダを確認してください。")

    def clean(self):
        try:
            n = self.store().clean(self._in_use())
            self.panel.tell("%d曲を削除しました" % n, good=True)
        except (OSError, sqlite3.Error):
            self.panel.tell("削除できないファイルがありました。")
        self.refresh()

    def _set_option(self, name, on):
        self.host.cfg[{"auto": AUTO, "band": BAND}[name]] = bool(on)
        self.host._save_settings()

    # --- 受付 ------------------------------------------------------------
    def start(self):
        if self.box is not None:
            return
        from neotja.player.request_inbox import Receiver
        try:
            self.box = Receiver(self.store(), self.arrived.emit)
        except (OSError, sqlite3.Error):
            self.panel.tell("受付を始められませんでした。空き容量を確認してください。")
            return
        self._since = time.monotonic()
        self._told = max([r["no"] for r in self.rows()] or [0])
        t = self.tunnel = self.tunnel_factory(self)
        t.ready.connect(self._on_ready)
        t.failed.connect(self._on_failed)
        t.waiting.connect(lambda _url, _s: self.panel.set_state(
            "wait", time.monotonic() - self._since))
        t.start(self.box.port)
        self.refresh()

    def _on_ready(self, url):
        if self.box is None or self.sender() not in (None, self.tunnel):
            return
        try:
            self.link = self.box.expose(url)
        except ValueError:
            self._on_failed("")
            return
        self._since = time.monotonic()  # ここから受付中の時間
        self.refresh()

    def _on_failed(self, _why):
        if self.box is None:
            return
        self.stop()
        self.panel.tell("受付のリンクを作れませんでした。通信を確認して、もう一度始めてください。")

    def stop(self):
        box, self.box = self.box, None
        t, self.tunnel = self.tunnel, None
        self.link = ""
        if t is not None:
            t.stop()
            t.deleteLater()
        if box is not None:
            box.stop()
        self.refresh()

    def link_text(self):
        """貼った先で何のリンクか分かるように、名前と日付を添える。"""
        name = str(self.host.cfg.get("nameplate_name") or "").strip()
        if name in ("", "どんちゃん"):   # 名札を決めていない
            name = str(self.host.cfg.get("collab_name") or "").strip()
        head = "%s 配信リクエストURL 【NeoTJAPlayer】" % datetime.date.today().strftime("%m/%d")
        return (name + " " if name else "") + head + "\n" + self.link

    def copy(self):
        if self.link:
            QApplication.clipboard().setText(self.link_text())
            self.panel.tell("リンクをコピーしました", good=True)

    # --- 曲 --------------------------------------------------------------
    def _on_row(self, action, row):
        if action == "play":
            self.play(row)
            return
        if action == "save":
            self.save(row)
            return
        try:
            self.store().change(row["no"], action)
            if action in ("undo", "restore"):
                self._ran.discard(row["no"])
        except (OSError, sqlite3.Error):
            self.panel.tell("保存できませんでした。空き容量を確認してください。")
        self.refresh()

    def save(self, row):
        """手元に残す。履歴を削除しても消えない所へ写し、選曲の一覧にも出す。"""
        from neotja.player import song_lists
        if row.get("saved"):
            self.panel.tell("もう保存してあります")
            return
        h = self.host
        try:
            where = user_dirs.user_dir("request_songs")
            self.store().save(row, where)
        except (OSError, ValueError, sqlite3.Error):
            self.panel.tell("保存できませんでした。空き容量を確認してください。")
            return
        if song_lists.add_folder(h.cfg, str(where), FOLDER):
            h._save_settings()
        h.library.reload()
        h.changes.remember()
        self.refresh()
        self.panel.tell("保存しました。選曲の「%s」に入っています。" % os.path.basename(str(where)),
                        good=True)

    def _path(self, row):
        """演奏できる譜面の場所。できなければ None(わけは板に出す)。"""
        from neotja.player import difficulty, song_lists
        try:
            path = str(self.store().path(row))
            have = {c for c, _lv in song_lists.song_info(path)["courses"]}
        except (ValueError, OSError):
            self.panel.tell("譜面のファイルが見つかりません。")
            return None
        if not have & set(difficulty.SLOTS):
            self.panel.tell("演奏できる難易度がありません。")
            return None
        return path

    def play(self, row):
        """難易度選択を開く。演奏済みになるのは演奏が始まったとき。"""
        path = self._path(row)
        if path is None:
            return
        try:
            if not self.store().pick(row["no"]):
                self.panel.tell("このリクエストは取り消されました。")
                self.refresh()
                return
        except (OSError, sqlite3.Error):
            self.panel.tell("一覧を読めませんでした。もう一度選んでください。")
            return
        h = self.host
        self.panel.drop()
        h.home.close_settings()
        h.stop_preview()
        h.library.set_preview_playing(False)
        h._result_ctx = None
        h._opened_play(path)

    def _on_page(self, _i):
        """難易度選択から戻ったら、送った人がまた取り消せる。"""
        h = self.host
        if self._store is not None and h.body.currentWidget() in (
                h.home, h.library, h.opened, h.results, h.dan_page):
            self._store.pick(None)

    def _on_entering(self):
        """演奏が始まった。待っていた譜面なら、演奏済みにする。"""
        h, self._active, self._row = self.host, None, None
        self.show_band(False)
        if (not self.has_store() or h._play_ctx is None or h._dan is not None
                or h._calib is not None or h.playlist_session() is not None):
            return
        path = h._play_ctx[0]
        if not os.path.abspath(path).startswith(str(self.store().folders)):
            return
        self._active = path             # もう一度演奏したときも、終われば次へ
        try:
            r = self._row = self.store().find(path)
            if r is not None and not r["played"]:
                self.store().change(r["no"], "ran")
                self._ran.add(r["no"])
        except (OSError, sqlite3.Error):
            pass
        self.show_band(True)
        self.sync_badge()

    # --- 演奏中の帯 -------------------------------------------------------
    def _screen(self):
        return getattr(getattr(self.host._core, "dock", None), "game_screen", None)

    def show_band(self, on):
        """リクエストの曲を演奏しているあいだだけ出す。"""
        on = on and self._active is not None and bool(self.host.cfg.get(BAND, True))
        if not on and self._band is None:
            return
        self._band = None
        if on:
            self._fill_band(new=True)
        fn = getattr(self._screen(), "set_bottom_band", None)
        if fn is not None:
            fn(self._band)

    def _fill_band(self, new=False):
        """いまの曲と、次の曲を入れる。演奏中に届いた曲もここで足す。"""
        if self._active is None or not (new or self._band is not None):
            return
        now = self._row
        if now is None:
            return
        from neotja.player.request_band import NEXT, RequestBand
        try:
            rest = [r for r in self.store().waiting(NEXT + 1) if r["no"] != now["no"]]
        except (OSError, sqlite3.Error):
            return
        if new:
            self._band = RequestBand(now, rest)
        elif self._band.set_rows(now, rest):
            self._screen().update()

    # --- 成績と返事 -------------------------------------------------------
    def finished(self, path, course, level, values, auto):
        """演奏が終わった。リクエストの曲なら成績を送った人の画面へ出す。

        戻り値は成績画面の Comment の枠に出す物。リンクが閉じていれば届かないので
        None(いつもの順位を出す)。オートの成績は送らない。"""
        r = self._row
        if (r is None or self._active is None or not _same(path, self._active)
                or self.box is None or r["session"] != self.box.session):
            return None
        if not auto and values:
            from neotja.player.results import crown_kind
            keys = ("score", "good", "ok", "bad", "rolls", "max_combo")
            try:
                self.store().set_result(r["no"], dict(
                    {k: int(values.get(k) or 0) for k in keys},
                    course=course, level=level, crown=crown_kind(values) or ""))
            except (OSError, sqlite3.Error):
                return None
        return {k: r.get(k) or "" for k in ("sender", "comment", "reply")}

    def reply(self, text):
        """成績画面で書いた返事。"""
        if self._row is None:
            return
        try:
            self.store().set_reply(self._row["no"], text)
            self._row["reply"] = text
        except (OSError, sqlite3.Error):
            pass

    def advance(self, path):
        """成績を閉じた。自動で次の曲へ進むなら True。"""
        was, self._active = self._active, None
        if was is None or not _same(was, path) or not self.host.cfg.get(AUTO, True):
            return False
        for r in self.rows():
            if self._path(r) is not None:
                self.play(r)
                return True
        return False

    def shutdown(self):
        self.panel.drop()
        self.stop()
        self.badge.drop()
