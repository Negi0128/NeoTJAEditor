"""実行中の QThread を「取り逃がさない」ための共有ヘルパ。

Qt の QThread は、run() が動いている最中に Python 側の最後の参照が消えて
GC されると "QThread: Destroyed while thread is still running" で
アプリごと落ちる。ダイアログを閉じた・別のファイルを開いて古いワーカーの
参照を上書きした、といった何気ない操作でこれが起きる。

そこでプロセスレベルの「待機所」にワーカーを移し、自分で終わるまで参照を
保持する。終了したら finished シグナルで待機所から自動的に外れる。

もともと dialogs/new_project_dialog.py にあった実装を、同じ問題を抱える
他の場所(preview_dock の曲デコード等)からも使えるように切り出したもの。

アプリを閉じるときも同じで、走ったまま Python が片付けに入ると落ちる。
finish_all() が、残っているワーカーを全部止めて待つ(__main__ の終わりと
atexit の両方から呼ぶ)。
"""
import atexit
import gc
import time

# プロセスレベルの待機所。ここに入っている間は GC されない。
LINGERING_WORKERS = []


def detach_worker(worker):
    """実行中かもしれないワーカーを呼び出し元から切り離し、単独で寿命を
    全うできるようにする。終了済み(または None)なら何もしない。"""
    if worker is None:
        return
    try:
        if not worker.isRunning():
            return
    except RuntimeError:
        # 既に C++ 側が破棄されている(= 走っていない)。
        return
    if hasattr(worker, "cancel"):
        worker.cancel()
    worker.setParent(None)
    LINGERING_WORKERS.append(worker)
    worker.finished.connect(lambda: LINGERING_WORKERS.remove(worker)
                            if worker in LINGERING_WORKERS else None)


#: 終わるときに待つ長さの合計(秒)。通信の待ちなど、これで終わらないものは
#: 置いて行く。
FINISH_SEC = 4.0


def _running_threads():
    """まだ走っている QThread 全部。待機所に入れ忘れたものも拾う。"""
    from PySide6.QtCore import QThread
    out = []
    for o in gc.get_objects():
        try:
            if isinstance(o, QThread) and o is not QThread.currentThread() and o.isRunning():
                out.append(o)
        except (RuntimeError, ReferenceError):
            continue            # C++ 側がもう無い
    return out


def finish_all(seconds=None):
    """走っているワーカーを全部止めて、終わるまで待つ。待っても終わらなかった
    ものを返す。"""
    import sys
    if "PySide6.QtCore" not in sys.modules:
        return []
    left = _running_threads()
    for w in left:
        try:
            if hasattr(w, "cancel"):
                w.cancel()
            w.requestInterruption()
            w.quit()            # イベントループで動くもの
        except Exception:  # noqa: BLE001
            pass
    end = time.monotonic() + (FINISH_SEC if seconds is None else seconds)
    for w in left:
        try:
            w.wait(max(1, int((end - time.monotonic()) * 1000)))
        except RuntimeError:
            continue
    LINGERING_WORKERS[:] = [w for w in LINGERING_WORKERS if w in left and w.isRunning()]
    return [w for w in left if w.isRunning()]


def exit_app(code):
    """アプリの終わり。窓の片付け(ここを抜けると始まる)より先にワーカーを
    止める。通信の返事待ちなどで終わらないものが残ったときだけ、片付けに
    進まずプロセスを終える(進むと Qt が異常終了する)。設定の保存と音声の
    停止は、窓を閉じるとき(closeEvent)に済んでいる。"""
    import os
    import sys
    if finish_all():
        for f in (sys.stdout, sys.stderr):
            try:
                f.flush()
            except Exception:  # noqa: BLE001
                pass            # exe には出力の口が無い
        os._exit(code)
    sys.exit(code)


atexit.register(finish_all)
