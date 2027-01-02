"""Player の操作音。決めたら「ドン」、選んで動かしたら「カッ」。

**鳴らす道は Editor の音声エンジン(MainWindow.preview_dock.audio)を借りる。**
Player に入ると Editor の曲は止めてあり、そのエンジンは空いている。ここへ
効果音として1つ投げるだけなので:
- 選曲の画面でも、難易度選択の試聴用の PreviewDock(PlayerCore)を作らずに鳴る。
- 試聴(PlayerCore の別のエンジン)とは別の流れなので、試聴を止めたり
  音量を下げたりしない。
- 音量は Editor と同じ扱い(マスター音量 × 打音の音量)。打音の ON/OFF(F1)とは
  関係なく鳴る — ミキサーの "ui_now"(F1 を見ない「今すぐ1回」)を使う。

ドン・カッは Editor で選んでいる打音そのもの(面 = don、縁 = ka)。
戻る・一時停止・結果などは、利用者の System(TNDE-R/Sounds)から読む
(同梱はできない素材なので)。無ければ FALLBACK のドン・カッ、または無音。
"""

import os
import threading

#: 種類 -> System の TNDE-R/Sounds の中の名前(利用者の選択 2026-12-31)。
FILES = {
    "back": "Cancel.ogg",                       # 戻る
    "jump": "Skip.ogg",                         # 7曲送り
    "swap": "OniUraSwitch.ogg",                 # 表 / 裏
    "menu": "PauseMenu.ogg",                    # 一時停止のメニューを開く・決める
    "error": "Error.ogg",                       # できない操作
    "arrive": "CardSuccess.ogg",                # 配信リクエストが届いた
    "pom": "Result_Pom.ogg",                    # 結果: 数字が出る
    "gauge": "Result_Gauge.ogg",                # 結果: ゲージが伸びて「ドン」
    "rank": "RankIn.ogg",                       # 結果: ランク
    "best": "BestScore.ogg",                    # 結果: ベストスコア更新
    "fail": "Result_Failed.ogg",                # 結果: クリアできなかった
    "dan_door": "Dan/Section.ogg",              # 段位: ふすまが閉まって開く
    "dan_red": "Dan/Result_Red.ogg",            # 段位の成績: 合格・金合格・不合格の印
    "dan_gold": "Dan/Result_Golden.ogg",
    "dan_fail": "Dan/Result_Failed.ogg",
    "crown_silver": "CrownIn_Clear.ogg",
    "crown_gold": "CrownIn_FullCombo.ogg",
    "crown_rainbow": "CrownIn_DondaFullCombo.ogg",
}
#: 頭をとばす秒。ゲージの音は 3.3 秒かけて「ドン」まで上がるので、終わりの 1.2 秒を使う。
SKIP = {"gauge": 2.1}
#: 音が無いときの代わり。ここに無いもの(結果・できない操作)は鳴らさない。
FALLBACK = {"back": "don", "jump": "ka", "swap": "don", "menu": "don"}


def audible_seconds(pcm, sr):
    """音の頭から、いちばん大きい所の 1/100 より小さくなるまでの秒。"""
    import numpy as np
    a = np.abs(pcm).max(axis=1) if pcm.ndim > 1 else np.abs(pcm)
    top = float(a.max()) if a.size else 0.0
    if top <= 0.0:
        return 0.0
    return float(np.nonzero(a > top * 0.01)[0][-1] + 1) / float(sr)


def load(kind, path, sr):
    """効果音を読む(SKIP の頭はとばす)。読めなければ None。"""
    import numpy as np
    from neotja.mixer_engine import _load_sfx_or_none
    pcm = _load_sfx_or_none(path, sr)
    if pcm is None or kind not in SKIP:
        return pcm
    pcm = pcm[int(SKIP[kind] * sr):].copy()
    n = min(len(pcm), int(0.06 * sr))           # 途中から鳴らすので、頭をならす
    ramp = np.linspace(0.0, 1.0, n, dtype=pcm.dtype)
    pcm[:n] *= ramp[:, None] if pcm.ndim > 1 else ramp
    return pcm


class UiSounds:
    """audio_provider() が返す音声エンジンへ操作音を投げる。"""

    def __init__(self, audio_provider, cfg=None):
        self._provider = audio_provider
        self._cfg = cfg if cfg is not None else {}
        #: (ミキサーの id, 種類) -> (ミキサー, 積んだときのレート)。
        self._loaded = {}
        self._lock = threading.Lock()
        #: 種類 -> 聞こえている長さ(秒)。
        self._secs = {}

    def _engine(self):
        try:
            return self._provider() if self._provider is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _paths(self):
        """System にある音 {種類: 道筋}。"""
        try:
            from neotja import skin_cache
            base = skin_cache.find_system_dir(self._cfg)[0]
        except Exception:  # noqa: BLE001
            base = None
        if not base:
            return {}
        d = os.path.join(str(base), "TNDE-R", "Sounds")
        return {k: p for k, p in ((k, os.path.join(d, f)) for k, f in FILES.items())
                if os.path.isfile(p)}

    def _ready(self, eng, kind):
        return (eng.core, eng.device_sr) == self._loaded.get((id(eng.core), kind))

    def _load(self, eng, kind, path):
        """ミキサーに積む(同じ先へは1回だけ)。"""
        sr = eng.device_sr
        pcm = load(kind, path, sr)
        if pcm is not None:
            self._secs[kind] = audible_seconds(pcm, sr)
            eng.core.post(("sfx", "ui_" + kind, pcm))
            self._loaded[(id(eng.core), kind)] = (eng.core, sr)     # 積んでから印

    def seconds(self, kind, default=0.35):
        """その音が聞こえている長さ(秒)。読めていなければ default。"""
        return self._secs.get(kind, default)

    def preload(self):
        """裏で読んでおく。初めての1回は ogg を直すので、画面を止めないように
        押したときには読まない(間に合わなければ FALLBACK で鳴らす)。"""
        eng = self._engine()
        if getattr(eng, "core", None) is None:
            return None
        paths = self._paths()

        def work():
            with self._lock:
                for kind, path in paths.items():
                    try:
                        if not self._ready(eng, kind):
                            self._load(eng, kind, path)
                    except Exception:  # noqa: BLE001
                        pass
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t

    def play(self, kind):
        """kind: "don"(決定) / "ka"(選ぶ・動かす) / FILES の種類。"""
        if kind not in FILES:
            (self.ka if kind == "ka" else self.don)()
            return
        eng = self._engine()
        if getattr(eng, "core", None) is not None and self._ready(eng, kind):
            eng.core.post(("ui_now", "ui_" + kind))
        elif kind in FALLBACK:
            self.play(FALLBACK[kind])

    def _hit(self, kind):
        eng = self._engine()
        core = getattr(eng, "core", None)
        try:
            if core is not None:
                core.post(("ui_now", kind))
            else:
                eng.hit_sounds.play_once(kind)     # ミキサーでない経路
        except Exception:  # noqa: BLE001
            pass

    def don(self):
        self._hit("don")

    def ka(self):
        self._hit("ka")
