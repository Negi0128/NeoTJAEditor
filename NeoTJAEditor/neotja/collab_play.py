"""合作: 視点追従している人と、再生中の位置をそろえ続ける。

再生/一時停止を押したときの知らせ(CollabSession.send_play)だけでは、
**再生したまま別の所へ飛んだとき**に追従側へ伝わらず、ずれたままになっていた
(利用者の報告 2026-12-23)。飛ぶ入口は波形・小節の矢印・ミニマップ・ループなど
いくつもあるので、入口ごとに知らせを足すのではなく、**再生位置が思った所に
無いこと**で気づく。

- 送る側: 短い間合いで位置を見て、飛んでいたら着いた所を知らせる。連続で
  動かしている間は送らず、落ち着いた所だけを送る。
- ほかに数秒ごとに位置を配る。受ける側は大きくずれているときだけ合わせ直す。
- 誰かを追っている人は送らない(互いに追うと、押し合って止まらなくなる)。
- 再生速度も追っている人に合わせる(違うと必ずずれていく)。やめたら元へ戻す。
"""
import time

from PySide6.QtCore import QObject, QTimer

TICK_MS = 100
#: 進んだはずの所とこれだけ違えば「飛んだ」(秒)。
JUMP_SEC = 0.2
#: 位置を配る間合い(秒)。
BEAT_SEC = 3.0
#: これより大きいずれが2回続いたら合わせ直す(1回だけなら通信の遅れ)。
DRIFT_SEC = 0.25
#: これより大きければ1回で合わせ直す。
FAR_SEC = 1.0


class PlaySync(QObject):
    def __init__(self, win, session):
        super().__init__(win)
        self._win = win
        self._cs = session
        self._base = None           # 1つ前に見たもの (位置, 見た時刻, 速さ)
        self._moved = False         # 飛んだあと、落ち着くのを待っている
        self._beat = 0.0
        self._off = 0               # ずれが続いた回数
        self._own_rate = None       # 追従を始める前の自分の速さ
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        session.stateChanged.connect(self._state)
        session.playPosReceived.connect(self.take_pos)

    def _state(self):
        if self._cs.is_on():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._base, self._moved, self._off = None, False, 0
            self._give_back_rate()

    # ---- 自分の再生 ----
    def position(self):
        pd = self._win.preview_dock
        return pd.audio.position() / 1000.0 - pd.lead_seconds()

    def rate(self):
        return self._win.preview_dock.playback_speed()

    def tick(self):
        win = self._win
        if win.collab_follow_who:
            self._base, self._moved = None, False
            return
        self._give_back_rate()
        if not win.preview_dock.audio.is_playing():
            self._base, self._moved = None, False
            return
        now, at, rate = time.monotonic(), self.position(), self.rate()
        if self._base is None:              # 押した知らせは send_play が出している
            self._base, self._beat = (at, now, rate), now
            return
        # 1つ前とだけ比べる。始めからの進みと比べると、音が詰まって少しずつ
        # 遅れたときまで「飛んだ」ことになり、相手を何度も飛ばしてしまう。
        (a0, t0, r0), self._base = self._base, (at, now, rate)
        if rate != r0 or abs(at - (a0 + (now - t0) * r0)) > JUMP_SEC:
            self._moved = True
            return
        if self._moved:
            self._moved = False
            self._cs.send_play(at, True, rate)
        elif now - self._beat >= BEAT_SEC:
            self._cs.send_play_pos(at, rate)
        else:
            return
        self._beat = now

    # ---- 追っている人に合わせる ----
    def take_pos(self, who, at):
        """追っている人の、いまの位置が届いた。"""
        win = self._win
        if (not who or who != win.collab_follow_who
                or not win.preview_dock.audio.is_playing()):
            self._off = 0
            return
        self.match_rate(who)
        off = abs(self.position() - at)
        self._off = self._off + 1 if off > DRIFT_SEC else 0
        if off > FAR_SEC or self._off >= 2:
            self._off = 0
            win._collab_take_play(who, at, True)

    def match_rate(self, who):
        """速さを who に合わせる。設定には残さない。"""
        rate = self._cs.play_rates.get(who)
        mine = self.rate()
        if rate is None or rate == mine:
            return
        if self._own_rate is None:
            self._own_rate = mine
        self._win.preview_dock.set_playback_speed(rate, save=False)

    def _give_back_rate(self):
        rate, self._own_rate = self._own_rate, None
        if rate is not None:
            self._win.preview_dock.set_playback_speed(rate, save=False)
