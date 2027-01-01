"""Real-Qt integration fixture with settings isolated before MainWindow import."""
import hashlib
import json
import tempfile
import time
import wave
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from neotja import settings
from neotja import user_dirs

# 試験は exe(アプリ)の横の「ユーザーデータ」に書かない。差し替えていなければ
# 一時フォルダへ(録画の既定の保存先・YouTube・ジャケットの写しがここへ来る)。
if user_dirs.base_override is None:
    user_dirs.base_override = tempfile.mkdtemp(prefix='neotja-userdata-test-')

# 設定も同じ。試験が失敗して閉じ損ねた窓は editor_session を抜けたあとで
# 保存することがあり、そのとき本物の settings.json の窓の位置を書き換えていた
# (2026-12-23)。ここで先に行き先を一時フォルダへ替えておき、本物は見張るだけ。
_REAL_SETTINGS = {settings.settings_path(), settings._primary_settings_path(),
                  settings._fallback_settings_path()}
_STRAY_SETTINGS = Path(tempfile.mkdtemp(prefix='neotja-settings-test-')) / 'settings.json'
settings.settings_path = lambda: _STRAY_SETTINGS
settings._fallback_settings_path = lambda: _STRAY_SETTINGS

_app = None


def close_test_editor(win):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from neotja.worker_util import LINGERING_WORKERS
    win.preview_dock.game_preview_window.close()
    chara = getattr(win.preview_dock.game_screen, '_chara', None)
    if chara is not None:
        chara.sprites.cancel_preload()
    win.editor.modified_lines.clear()
    # DAW の編集も捨てたことにする(閉じるときに確認の窓を出さない)。
    win.preview_dock.daw_unsaved_ask_cb = lambda: "discard"
    win.close()
    deadline = time.monotonic() + 5
    while LINGERING_WORKERS and time.monotonic() < deadline:
        QTest.qWait(10)
        time.sleep(0.005)
    QApplication.processEvents()

# 試験が Windows の通知を出さないように。
from neotja import notify  # noqa: E402
notify.show = lambda *_a, **_k: False


def real_qt_test(function):
    """通常のQtイベントループ内で試験する（Windowsの同期入力中のCOM再入を避ける）。"""
    @wraps(function)
    def run(*args, **kwargs):
        global _app
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        _app = QApplication.instance() or QApplication([])
        _app.setQuitOnLastWindowClosed(False)
        failures = []
        def execute():
            try:
                function(*args, **kwargs)
            except BaseException as exc:
                failures.append((exc, exc.__traceback__))
            finally:
                _app.quit()
        QTimer.singleShot(0, execute)
        _app.exec()
        if failures:
            exc, tb = failures[0]
            raise exc.with_traceback(tb)
    return run


@contextmanager
def editor_session(dispose=False):
    """dispose=True: 閉じた窓を本当に片付ける。

    閉じただけの窓は残り続け、次の窓がテーマを当てるたびに残り全部を塗り直す
    (本数の多い試験は1本ごとに遅くなり、止まったように見えていた)。ただし
    窓を自分でもう1つ作る試験では落ちやすくなるので、既定では片付けない。"""
    global _app
    real = _REAL_SETTINGS
    def snapshot():
        return {str(p): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                if p.exists() else None for p in real}
    before = snapshot()
    original_path, original_fallback = settings.settings_path, settings._fallback_settings_path
    with tempfile.TemporaryDirectory(prefix='neotja-regression-') as scratch:
        root = Path(scratch)
        target = root / 'settings.json'
        cfg = settings.default_settings()
        cfg.update(master_volume=0.0, check_updates_on_startup=False,
                   auto_save_enabled=False, gpu_render=False,
                   player_window_mode=True,  # 試験で画面を全画面にふさがない
                   player_unlocked=True)   # Player の試験が多いので鍵は開けておく
        target.write_text(json.dumps(cfg), encoding='utf-8')
        settings.settings_path = lambda: target
        settings._fallback_settings_path = lambda: target
        from PySide6.QtWidgets import QApplication
        from neotja.main_window import MainWindow
        _app = QApplication.instance() or QApplication([])
        win = MainWindow(_app)
        try:
            yield win, root
        finally:
            close_test_editor(win)
            if dispose:
                from PySide6.QtCore import QCoreApplication, QEvent
                win.preview_dock.chart_preview._toast_timer.stop()
                win.deleteLater()
                QCoreApplication.sendPostedEvents(win, QEvent.DeferredDelete)
            settings.settings_path, settings._fallback_settings_path = original_path, original_fallback
            assert before == snapshot(), 'User settings changed'


def open_test_chart(win, root, body='1111,\n1111,\n1111,\n1111,', bpm=120):
    from PySide6.QtTest import QTest
    wav_path = root / 'test.wav'
    if not wav_path.exists():
        with wave.open(str(wav_path), 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(44100)
            wav.writeframes(b'\x00\x00' * 44100 * 20)
    text = ('TITLE:動作確認\nBPM:%s\nOFFSET:0\nWAVE:test.wav\nCOURSE:oni\n#START\n%s\n#END\n'
            % (bpm, body))
    path = root / 'test.tja'
    path.write_text(text, encoding='cp932')
    win._open_path(str(path))
    for _ in range(250):
        if win.preview_dock.btn_play.isEnabled() and not win.preview_dock.is_decoding():
            break
        QTest.qWait(20)
        time.sleep(0.005)  # Pythonのデコードワーカーにも実行時間を渡す
    assert win.preview_dock.btn_play.isEnabled(), win.preview_dock.status_label.text()
    return text
