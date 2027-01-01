import os
import sys

from neotja import std_handles               # noqa: E402
std_handles.fix()   # 窓だけの起動で子プロセスが WinError 6 で落ちないように
from neotja import crashlog                   # noqa: E402
from neotja import prewarm                    # noqa: E402
prewarm.start()




from PySide6.QtCore import Qt                 # noqa: E402
from PySide6.QtGui import QCursor, QIcon      # noqa: E402
from PySide6.QtWidgets import (               # noqa: E402
    QApplication, QCheckBox, QMessageBox,
)




# Qt が言い残すこと(qFatal の文言など)もログへ。Qt の import より後で
# ないと掛けられないので、フック本体(neotja/__init__.py で有効化済み)
# とは別にここで呼ぶ。
crashlog.install_qt()

from neotja import settings as settings_mod   # noqa: E402
from neotja import skin_cache                 # noqa: E402
from neotja.main_window import MainWindow     # noqa: E402


def _missing_system_text(searched):
    """System が見つからないときの案内。

    書くべきことは3つ。**何が足りないのか**(TNDE の System フォルダ)、
    **どうすれば直るのか**(exe の隣に置く / 環境設定で指定する)、そして
    **どこを見たのか**。最後のものが無いと、利用者は「置いたつもりなのに
    出る」ときに手の打ちようがない — 実際に見に行ったパスをそのまま並べれば、
    一段深く置いてしまった等の食い違いが自分で分かる。

    前に別の System から展開した素材がキャッシュに残っていても、この起動
    では読みに行かない(skin_cache.use_bundled_only)。案内と実際の
    見た目を食い違わせないため。"""
    places = "\n".join("　・%s" % p for p in searched) or "　（なし）"
    tail = (
        "このまま起動すると、内蔵スキン（アプリが自前で描く絵と合成打音）"
        "で動きます。編集・保存・譜面画像生成・動画の書き出しは"
        "そのまま使えますが、見た目と音は本家と違うものになります。"
    )
    return (
        "音符・背景・打音などの素材が入った System フォルダが"
        "見つかりませんでした。\n\n"
        "このアプリは、これらの素材を TNDE（太鼓さん次郎の派生）に付属する "
        "System フォルダから読み込みます。素材は再配布できないため"
        "アプリには同梱していません。\n\n"
        "■ 直しかた\n"
        "NeoTJAEditor.exe と同じ場所に、TNDE の System フォルダをそのまま"
        "置いてください。\n"
        "別の場所にあるものを使いたい場合は、「設定 → 環境設定 → "
        "書き出し・素材」の「素材（System フォルダ）」で指定できます"
        "（どちらの場合も、反映されるのは次回の起動からです）。\n\n"
        "■ 探した場所\n" + places + "\n\n"
        + tail
    )


def _warn_missing_system(cfg, searched):
    """System が見つからないことを伝える。起動は止めない。

    以前はここで「フォルダを選ぶ / 終了」を出し、選ばれなければ**起動そのもの
    を諦めていた**。素材が無いと真っ黒な画面になる、という前提で書かれた作り
    だったが、描画側はもともと素材が無ければ自前の絵へ落ちるようにできている
    ので、起動を止める理由が無い。素材を持っていない人がまず触ってみることも
    できなくなっていた。

    フォルダ選択もここには置かない。起動のたびに出るダイアログでファイル
    ダイアログまで開かせるのは重く、同じことは環境設定の「素材（System
    フォルダ）」からいつでもできる(文面でその場所を案内している)。

    「次回から表示しない」を押されたら設定へ残す。素材を置くつもりが無い人に
    毎回同じ話をしても読まれなくなるだけで、そのぶん本当に読んでほしい他の
    警告まで流し読みされる。"""
    box = QMessageBox()
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("素材（System フォルダ）が見つかりません")
    box.setText(_missing_system_text(searched))
    box.addButton("内蔵スキンで再生", QMessageBox.AcceptRole)
    # QMessageBox のチェックボックスは「押したボタンに関わらず」読める。
    # ボタンが1つしか無いので、押されたかどうかではなく状態だけを見る。
    never = QCheckBox("次回から表示しない")
    box.setCheckBox(never)
    box.exec()
    if not never.isChecked():
        return
    cfg["warn_missing_system"] = False
    # 保存できたかを確かめる。書けない場所(Program Files 配下など)に
    # アプリを置いていると黙って残らず、「次回から表示しない」を押したのに
    # 毎回出る、という一番いらだつ壊れ方をする。save_settings は書けなければ
    # %LOCALAPPDATA% へ退避するので、False は本当にどこへも書けなかったとき。
    if not settings_mod.save_settings(cfg):
        QMessageBox.warning(
            None, "設定を保存できませんでした",
            "「次回から表示しない」を保存できませんでした。\n\n"
            "今回はこのまま起動しますが、次回の起動でもこの案内が"
            "表示されます。\n\n"
            "保存先:\n　%s" % settings_mod.settings_path())


def _warn_unusable_configured(configured, system_dir):
    """環境設定で指定された System が使えず、別のもので代用したときの断り。

    黙って別の System へ切り替わると、外付けや NAS を繋ぎ忘れた起動で、
    絵や音が変わった理由が利用者にまったく分からない(しかも本人は
    「指定してあるはず」と思っている)。"""
    QMessageBox.warning(
        None, "指定された System フォルダが使えません",
        "環境設定で指定されている System フォルダが見つからないか、"
        "中身が TNDE の System ではありませんでした。\n\n"
        "　指定:\n　%s\n\n"
        "代わりに次のフォルダの素材で起動します。\n\n"
        "　%s\n\n"
        "外付けドライブやネットワークドライブを指定している場合は、"
        "接続されているか確認してください。"
        % (configured, system_dir))


def _warn_partial_extract(res):
    """展開が部分的にしか成功しなかったときの断り。

    以前は ensure_cache の戻り値を誰も見ていなかったので、420件のうち何百件
    落ちていても利用者には何も伝わらず、「絵が出ない」とだけ言われることに
    なっていた。数枚欠けた程度でいちいち出しても邪魔なので、目に見えて
    足りないときだけ出す。"""
    QMessageBox.warning(
        None, "素材の一部を取り出せませんでした",
        "TNDE の System フォルダから取り出せなかった素材が %d 件あります"
        "（全 %d 件中）。\n\n"
        "絵や音の一部が本来と違う見た目・音になります。System フォルダが"
        "壊れているか、対応していない版の TNDE の可能性があります。\n\n"
        "別の System フォルダを使う場合は、環境設定の「書き出し・素材」"
        "から指定し直してください。" % (res.get("failed", 0), res.get("total", 0)))


def _warn_cache_unwritable(res):
    """キャッシュへ書けないときの案内。素材は1つも用意できないが、**起動は
    続ける** — 内蔵スキンでなら動くので、ここで終わらせる理由が無い。
    何が起きたかを伝えて、直せるようにする。"""
    QMessageBox.warning(
        None, "素材を展開できませんでした",
        "素材を展開するフォルダに書き込めませんでした。\n\n"
        "　%s\n\n"
        "ウイルス対策ソフトに止められていないか、ディスクの空き容量が"
        "残っているか、フォルダが読み取り専用になっていないかを"
        "確認してください。\n\n"
        "今回は内蔵スキン（アプリが自前で描く絵と合成打音）で起動します。"
        % res.get("error", ""))


def _prepare_skin(cfg):
    """素材の用意。System を見つけ、キャッシュへ展開するところまで。

    **どう転んでも起動は止めない。** 以前は素材が揃わないと起動そのものを
    諦めていたが、描画側はもともと「素材が無ければ自前の絵と合成打音へ落ちる」
    作りなので、止める理由が無かった(素材を持っていない人が試すことすら
    できなかった)。ここでやるのは案内を出すことだけ。"""
    system_dir, searched, unusable = skin_cache.find_system_dir(cfg)
    if system_dir is None:
        # 内蔵スキンで続ける。前に展開した TNDE の素材がキャッシュに
        # 残っていても読みに行かない — 案内した内容(内蔵スキンで動く)と
        # 実際の見た目が食い違ってしまうため。中身は消さないので、
        # System を置き直せば次の起動でそのまま戻る。
        skin_cache.use_bundled_only(True)
        # 案内は「次回から表示しない」で黙らせられる。
        if cfg.get("warn_missing_system", True):
            _warn_missing_system(cfg, searched)
        return
    if unusable:
        _warn_unusable_configured(unusable, system_dir)

    # 展開は初回で 2 秒程度、2 回目以降は指紋が一致するので 10ms 弱で終わる。
    # スプラッシュを出すほどではないので、砂時計カーソルだけ見せる。
    # NamePlate.png を置いてもらうフォルダは、起動のたびに用意しておく。
    # 描くときに作る作りだと、譜面を開くまでフォルダが現れず「どこに置けば
    # いいのか」が分からない。作れなくても素材が無いだけなので黙って進む。
    try:
        settings_mod.nameplate_dir()
    except Exception:  # noqa: BLE001
        pass
    QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))
    try:
        res = skin_cache.ensure_cache(system_dir)
    except Exception as exc:  # noqa: BLE001
        # ensure_cache は書き込みの失敗も戻り値で返す約束だが、それでも例外が
        # 抜けてきたときに**ウィンドウも案内も無いまま落ちる**のだけは避ける。
        # 利用者に残るのが「起動しない」だけになってしまうため。
        res = {"error": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        QApplication.restoreOverrideCursor()

    # 展開の結果はここで初めて人の目に触れる。ensure_cache は例外を投げず、
    # 書き込みの失敗も戻り値に載せてくるので、ここで場合分けする。
    if res.get("error"):
        _warn_cache_unwritable(res)
        return
    if not res.get("skipped") and res.get("failed"):
        # 「ほとんど成功しなかった」(指紋を書かなかった)ときは必ず、
        # そうでなければ1割以上落ちたときだけ知らせる。数枚の欠けは
        # TNDE の版違いでふつうに起きるので、毎回出すと読まれなくなる。
        if not res.get("trusted") or res["failed"] * 10 >= res.get("total", 1):
            _warn_partial_extract(res)


def _selftest_crash():
    """わざとアクセス違反を起こして、記録の仕掛けが働くことを確かめる。

    環境変数 NEOTJA_CRASH_SELFTEST=1 のときだけ、起動から3秒後に走る。

    **なぜこんなものが要るのか**
    faulthandler は「アクセス違反が起きたら全スレッドの Python スタックを
    書き出す」仕掛けだが、それが**配布している exe の中でも本当に働くか**は、
    実際に落としてみるまで分からない(PyInstaller のブートローダが自分の
    例外処理を挟んでいる可能性がある)。落ちるのを待って確かめるのでは、
    働いていなかったときに何度も取り逃す。ここを通せば、手元で一度に
    確かめられる。

    ふだんの起動には一切影響しない(環境変数を立てない限り呼ばれない)。"""
    import faulthandler
    if crashlog.LOG is not None:
        crashlog.LOG.write("--- ここから自己診断。わざと落とします ---\n")
    faulthandler._sigsegv()


def _schedule_old_player_cleanup():
    """旧 NeoTJAPlayer.exe(v15.3.x まで)をごみ箱へ移すのを、窓が出たあとに回す。

    起動を待たせないよう少し遅らせる。中身は old_player_cleanup を参照。
    ここで何が起きても起動は続ける(片付けは次の起動でもう一度試せる)。"""
    try:
        from PySide6.QtCore import QTimer
        from neotja import old_player_cleanup
        QTimer.singleShot(3000, old_player_cleanup.run_at_startup)
    except Exception:  # noqa: BLE001
        pass


def _close_boot_splash():
    """exe の起動の札(PyInstaller の Splash)を閉じる。ソースから動かした
    ときは札が無いので何もしない。"""
    try:
        import pyi_splash  # noqa: F401  exe の中だけにある
    except ImportError:
        return
    try:
        pyi_splash.close()
    except Exception:  # noqa: BLE001
        pass


class _SplashCloser:
    """起動の札は、窓(案内の窓・確認の窓を含む)が1つでも出たらすぐ閉じる。
    札は最前面に出るので、閉じないと「素材が見つかりません」などの案内を
    隠して先へ進めなくなる(v15.5.0 の試し版で起きた)。"""

    def __init__(self, app):
        from PySide6.QtCore import QObject, QEvent

        class _F(QObject):
            def eventFilter(self, obj, ev):
                try:
                    if (ev.type() == QEvent.Show and getattr(obj, "isWindow", None)
                            and obj.isWindow()):
                        _close_boot_splash()
                        app.removeEventFilter(self)
                except Exception:  # noqa: BLE001
                    pass
                return False
        self._f = _F()
        app.installEventFilter(self._f)


def main():
    # GPU 描画の面の作り方は **QApplication より先**に決める。
    # あとから setDefaultFormat しても、できあがった面には効かない。
    from neotja import game_screen as _gs_fmt
    _gs_fmt.apply_gl_surface_format(settings_mod.load_settings())
    app = QApplication(sys.argv)
    # 招待リンクから起こされ、もう動いているものがあれば、渡して終わる。
    from neotja import room_link
    link = room_link.link_in(sys.argv)
    if link and room_link.send(link):
        _close_boot_splash()
        return
    # 確認の窓の Yes / No / Cancel を日本語に。
    from neotja import qt_ja
    qt_ja.install(app)
    # どの窓が先に出ても(起動時の案内でも)、その時点で札を閉じる。
    _splash_closer = _SplashCloser(app)  # noqa: F841
    # Alt+Space で窓のシステムメニューが開くのを止める(win_keys の説明)。
    from neotja import win_keys
    win_keys.install(app)
    icon_path = settings_mod.icon_path()
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    # 素材の用意は MainWindow より先。組み立ての途中で絵を読みに行く箇所が
    # あるので、順番を逆にすると案内の裏で空のウィンドウが見える。素材が
    # 無くても _prepare_skin は案内を出すだけで、起動はそのまま続く。
    cfg = settings_mod.load_settings()
    _prepare_skin(cfg)
    win = MainWindow(app)
    win.show()
    _close_boot_splash()
    win.start_discord_presence()
    win._room_link = room_link.Receiver(win.collab_open_link, win)
    if link:
        win._room_link.take(link)
    _schedule_old_player_cleanup()
    from PySide6.QtCore import QTimer
    from neotja import tool_store
    QTimer.singleShot(1500, tool_store.warm_up)
    QTimer.singleShot(2000, room_link.register)
    if os.environ.get("NEOTJA_CRASH_SELFTEST") == "1":
        # 窓が出てから落とす。import の途中ではなく、ふだん落ちているのと
        # 同じ「Qt が回っている最中」で確かめたいため。
        from PySide6.QtCore import QTimer
        QTimer.singleShot(3000, _selftest_crash)
    from neotja.worker_util import exit_app
    exit_app(app.exec())


if __name__ == "__main__":
    main()
