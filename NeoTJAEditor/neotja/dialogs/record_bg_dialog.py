# -*- coding: utf-8 -*-
"""録画の背景を決める専用の窓(利用者の指定 2026-10-24「背景は専用の画面で
調整したい」)。

録画ダイアログには「背景」の1行だけを残し、中身はここで決める。
**見本は本番と同じ大きさで重ねる** — 背景の上に、背景を描かずに起こした
譜面画面を重ねたもの。出来上がりと同じ道(ffmpeg の overlay)ではなく
QPainter で重ねているが、縮め方・暗さ・位置の出し方は本番と同じ式。
押してすぐ出るほうが大事なので、確認の1枚に ffmpeg を起こさない。
"""
import functools
import inspect
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStyle, QStyleOptionButton, QVBoxLayout, QWidget,
)

from neotja import recorder
from neotja import settings as settings_mod
from neotja.dialogs.record_bg_check import (
    PENDING, _bg_frame, compose_check_frame, frame_loader,
)

#: 見本を焼き直すまでの間合い(ms)。つまみを動かしているあいだは焼かない。
PREVIEW_MS = 150

FILE_FILTER = ("動画と画像 (*.mp4 *.webm *.mov *.mkv *.avi *.m4v"
               " *.png *.jpg *.jpeg *.bmp *.webp);;すべて (*.*)")


def _guarded(fn):
    """Qt から呼ばれる関数を包み、Python の例外で窓が固まったり落ちたり
    しないようにする(利用者の報告 2026-11-13「背景の画面で落ちた」)。

    拾った例外は crash.log へ残す(crashlog.log_handled)。つまみ1つの
    見本が出ないほうが、アプリごと落ちるよりずっとましなため。

    渡す引数は fn が受け取れる数までに切る。包むと PySide から引数の数が
    見えなくなり、clicked(bool) の checked まで渡されて TypeError になる。"""
    try:
        ps = list(inspect.signature(fn).parameters.values())
        n = (None if any(p.kind == p.VAR_POSITIONAL for p in ps)
             else sum(1 for p in ps if p.kind in (p.POSITIONAL_ONLY,
                                                  p.POSITIONAL_OR_KEYWORD)))
    except (TypeError, ValueError):
        n = None                      # 組み込みの関数などは数えられない

    @functools.wraps(fn)
    def run(*a, **k):
        if n is not None:
            a = a[:n]
        try:
            return fn(*a, **k)
        except Exception:  # noqa: BLE001
            from neotja import crashlog
            crashlog.log_handled("録画の背景の窓: %s" % fn.__name__)
            return None
    return run


#: YouTube から落としている途中の係。窓より長生きさせるためにここで持つ
#: (窓を親にすると、落としている最中に窓が消えたとき係も一緒に消され、
#: Qt が「QThread: Destroyed while thread is still running」で落とす)。
_YT_ALIVE = set()


def _keep_worker(worker):
    """係を窓から切り離して、終わったら片づける。"""
    from PySide6.QtWidgets import QApplication
    _YT_ALIVE.add(worker)

    def gone():
        _YT_ALIVE.discard(worker)
    # finished は係のスレッドから出るが、受け手(deleteLater)は係自身で
    # GUI のスレッドに住んでいるので、GUI のほうで順に片づく。QThread の
    # 終わりかけで消しても待ってくれる(Qt の決まった使い方)。
    worker.finished.connect(worker.deleteLater)
    worker.destroyed.connect(gone)
    app = QApplication.instance()
    if app is not None:
        # アプリを閉じるときにまだ落としていたら、止めて少しだけ待つ。
        # 待たずに抜けると、後始末で走っている係が消されて落ちる。
        def quit_wait():
            try:
                worker.cancel()
                worker.wait(3000)
            except RuntimeError:
                pass
        app.aboutToQuit.connect(quit_wait)


def _tight(widget):
    """欄を横いっぱいに伸ばさない(フォームに直に置くと伸びてしまう)。"""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(widget)
    row.addStretch(1)
    return row


class _FadeCheckBox(QCheckBox):
    """暗色テーマでも未選択・選択が読めるフェードのチェック欄。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator,
                                           option, self).adjusted(1, 1, -1, -1)
        painter = QPainter(self)
        edge = "#8acfe6" if self.isEnabled() else "#475767"
        fill = "#397491" if self.isChecked() else "#0c1521"
        if not self.isEnabled():
            fill = "#273849" if self.isChecked() else "#141e2b"
        painter.setPen(QPen(QColor(edge), 1))
        painter.setBrush(QColor(fill))
        painter.drawRect(rect)
        if self.isChecked():
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor("#ffffff" if self.isEnabled() else "#91a1b1"),
                                2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(rect.left() + 3, rect.center().y(),
                             rect.left() + 6, rect.bottom() - 3)
            painter.drawLine(rect.left() + 6, rect.bottom() - 3,
                             rect.right() - 2, rect.top() + 3)
        painter.end()


class RecordBackgroundDialog(QDialog):
    """背景の調整。OK を押したら background() が新しい設定を返す。

    make_widget は「画面外の描画用ウィジェットを返す呼び出し」。録画
    ダイアログが見積もりに使っているものをそのまま借りる(同じ大きさ・
    同じ中身でなければ、見本が本番と食い違う)。
    """

    MAX_VIEW_W = 1920

    #: どこから開いたか。"record"(既定: Editor の録画・まとめ録画)/
    #: "player"(Player の難易度設定「背景・ジャケットを指定」)。
    CONTEXTS = ("record", "player")

    def __init__(self, parent, make_widget, duration, bg, out_dir="",
                 song_path="", canvas_wh=None, art_track=None, art_note="",
                 chart_path="", file_title="", allow_defaults=True,
                 context="record", jacket_hidden=False):
        super().__init__(parent)
        #: Player から開いたときは、録画でしか使わない欄(フェード・この画面を
        #: PNG で保存)を出さない。隠した欄の値は触らず、そのまま返す。
        self._context = context if context in self.CONTEXTS else "record"
        #: 基本ジャケット → 歌詞に合わせた切り替えの区切り、を作る呼び出し
        #: (録画の窓が渡す)。見本の1コマを「見ている時刻の絵」にするため。
        #: まとめ録画からは渡らない(切り替えない)。
        self._art_track = art_track
        self._allow_defaults = bool(allow_defaults)
        self.setWindowTitle("録画の背景")
        self._make_widget = make_widget
        self._widget = None
        #: YouTube から落としたものを置く場所(録画の書き出し先と同じ)。
        self._out_dir = str(out_dir or "")
        #: 曲の音源。「音から推定」で背景の音と見比べる相手。
        self._song = str(song_path or "")
        #: 譜面ファイル。PNG に書き出すときの名前と、置き場所の候補に使う。
        #: まとめ録画からは渡らない(曲が1つに決まらない)。
        self._chart = str(chart_path or "")
        #: 録画の窓で入れた動画タイトル(ファイル名に使える形にしたもの)。
        #: 渡されたら PNG も動画と同じ名前「<タイトル>.png」にする(利用者の
        #: 指定 2026-11-13)。まとめ録画からは渡らず、従来の名前のまま。
        self._file_title = str(file_title or "")
        self._yt = None
        #: YouTube の係へつないだ (知らせ, 受け手)。窓を閉じたら外す。
        self._yt_links = []
        #: 閉じたか。閉じた窓は見本を描かない(done の説明)。
        self._closed = False
        #: 出来上がりの大きさ (w, h)。見本を本番と同じ画面比で作るため。
        self._canvas_wh = tuple(canvas_wh) if canvas_wh else None
        self._duration = max(0.1, float(duration or 0.1))

        self.setObjectName("RecordBackgroundDialog")
        # 画面の使える高さを超えない(ノートPC の 125% 表示では 816 しかなく、
        # 下の OK が画面の外へ出る)。入らないぶんは右の欄の中でスクロールする。
        avail = (parent.screen() if parent is not None
                 else QGuiApplication.primaryScreen()).availableGeometry()
        self.resize(min(1380, avail.width() - 40), min(840, avail.height() - 60))
        self.setMinimumSize(800, 520)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setStyleSheet("""
            QDialog#RecordBackgroundDialog { background: #101925; color: #e5edf7; }
            #RecordBackgroundDialog QWidget { color: #e5edf7; font-family: "Yu Gothic UI"; font-size: 13px; }
            #RecordBackgroundDialog QGroupBox {
                background: #152132; border: 1px solid #2c4056; border-radius: 3px;
                margin-top: 12px; padding: 18px 12px 12px; font-weight: 600;
            }
            #RecordBackgroundDialog QGroupBox::title {
                subcontrol-origin: margin; left: 12px; padding: 0 5px;
                color: #b9d9ed;
            }
            #RecordBackgroundDialog QLabel { background: transparent; border: none; }
            #RecordBackgroundDialog QLineEdit,
            #RecordBackgroundDialog QAbstractSpinBox,
            #RecordBackgroundDialog QComboBox {
                background: #0c1521; border: 1px solid #3b536d;
                border-radius: 2px; padding: 5px 7px; min-height: 20px;
                selection-background-color: #356d9b;
            }
            #RecordBackgroundDialog QLineEdit:focus,
            #RecordBackgroundDialog QAbstractSpinBox:focus,
            #RecordBackgroundDialog QComboBox:focus { border-color: #8bcfe5; }
            #RecordBackgroundDialog QComboBox QAbstractItemView {
                background: #152132; selection-background-color: #2b506b;
            }
            #RecordBackgroundDialog QPushButton {
                background: #19283a; border: 1px solid #54758d; border-radius: 3px;
                padding: 7px 12px; min-height: 20px; font-weight: 600;
            }
            #RecordBackgroundDialog QPushButton:hover { background: #233d54; border-color: #8ad9ee; }
            #RecordBackgroundDialog QPushButton:pressed { background: #101d2c; }
            #RecordBackgroundDialog QPushButton:default { border-color: #8ad9ee; background: #23415a; }
            #RecordBackgroundDialog QWidget:disabled { color: #687789; }
            #RecordBackgroundDialog QPushButton:disabled { border-color: #2b3b4d; background: #172230; }
            #RecordBackgroundDialog QAbstractSpinBox:disabled,
            #RecordBackgroundDialog QComboBox:disabled { border-color: #29394b; }
            #RecordBackgroundDialog QCheckBox { spacing: 7px; background: transparent; }
            #RecordBackgroundDialog QCheckBox::indicator { width: 16px; height: 16px; }
            #RecordBackgroundDialog QSlider::groove:horizontal { height: 4px; background: #33485d; }
            #RecordBackgroundDialog QSlider::sub-page:horizontal { background: #76bedb; }
            #RecordBackgroundDialog QSlider::handle:horizontal {
                width: 10px; margin: -5px 0; background: #b0e0ef; border-radius: 2px;
            }
            #RecordBackgroundDialog QScrollArea { border: none; background: transparent; }
            #RecordBackgroundDialog QWidget#BackgroundControls { background: #101925; }
            #RecordBackgroundDialog QLabel#BackgroundPreview { background: #080e16; border: 1px solid #2c4056; }
            #RecordBackgroundDialog QSplitter::handle { background: #101925; width: 12px; }
            #RecordBackgroundDialog QScrollBar:vertical { width: 10px; background: #101925; }
            #RecordBackgroundDialog QScrollBar::handle:vertical { background: #415a70; min-height: 30px; }
            #RecordBackgroundDialog QScrollBar::add-line:vertical,
            #RecordBackgroundDialog QScrollBar::sub-line:vertical { height: 0; }
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        preview_pane = QWidget()
        preview_lay = QVBoxLayout(preview_pane)
        preview_lay.setContentsMargins(0, 0, 0, 0)
        preview_lay.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(414)
        controls = QWidget()
        controls.setObjectName("BackgroundControls")
        settings_lay = QVBoxLayout(controls)
        settings_lay.setContentsMargins(2, 0, 6, 0)
        settings_lay.setSpacing(14)
        scroll.setWidget(controls)
        split.addWidget(preview_pane)
        split.addWidget(scroll)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([930, 430])
        lay.addWidget(split, 1)
        bg_group = QGroupBox("背景")
        bg_lay = QVBoxLayout(bg_group)
        bg_lay.setSpacing(12)
        settings_lay.addWidget(bg_group)
        art_group = QGroupBox("ジャケット")
        art_lay = QVBoxLayout(art_group)
        art_lay.setSpacing(12)
        settings_lay.addWidget(art_group)
        fade_group = QGroupBox("フェード")
        self.fade_group = fade_group
        fade_form = QFormLayout(fade_group)
        fade_form.setHorizontalSpacing(14)
        fade_form.setVerticalSpacing(12)
        settings_lay.addWidget(fade_group)
        settings_lay.addStretch(1)

        # ---- ファイル ----
        row = QHBoxLayout()
        self.ed_path = QLineEdit(bg.path if bg is not None else "")
        self.ed_path.setPlaceholderText("なし（動画 mp4/webm/mov・画像 png/jpg）")
        self.ed_path.textChanged.connect(self._schedule)
        btn_pick = QPushButton("選ぶ...")
        btn_pick.clicked.connect(self._browse)
        self.btn_yt = QPushButton("YouTube...")
        self.btn_yt.setToolTip("URL を貼って背景の動画をダウンロードします。")
        self.btn_yt.clicked.connect(self._from_youtube)
        btn_none = QPushButton("なし")
        btn_none.clicked.connect(lambda: self.ed_path.setText(""))
        bg_lay.addWidget(self.ed_path)
        for b in (btn_pick, self.btn_yt, btn_none):
            row.addWidget(b)
        # YouTube から落とした動画が 720p 未満だったときだけ、その高さを出す。
        self.lb_yt_res = QLabel()
        self.lb_yt_res.setObjectName("YouTubeResolution")
        self.lb_yt_res.hide()
        self.ed_path.textChanged.connect(lambda _t: self.lb_yt_res.hide())
        row.addWidget(self.lb_yt_res)
        row.addStretch(1)
        bg_lay.addLayout(row)

        # ---- 見本 ----
        self.view = QLabel("背景を選ぶと、ここに重なった1コマが出ます。")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setObjectName("BackgroundPreview")
        self.view.setMinimumSize(240, 180)
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view.setFrameShape(QFrame.StyledPanel)
        self.view.setToolTip("縦横が合わないときは上下を合わせて、左右は黒で埋めます。")
        preview_lay.addWidget(self.view, 1)

        at_row = QHBoxLayout()
        self.sl_at = QSlider(Qt.Horizontal)
        self.sl_at.setRange(0, int(self._duration * 100))
        self.sl_at.setValue(min(int(self._duration * 100), 200))
        self.sl_at.valueChanged.connect(self._schedule)
        self.lb_at = QLabel()
        self.btn_play = QPushButton("再生")
        self.btn_play.clicked.connect(self._toggle_play)
        at_row.addWidget(self.btn_play)
        at_row.addWidget(QLabel("見る位置"))
        at_row.addWidget(self.sl_at, 1)
        at_row.addWidget(self.lb_at)
        # 見ているコマを PNG に書き出す(利用者の指定 2026-11-13「この画面を
        # png で保存ボタンでいいや その場で生成した方がいいね」)。
        # 窓に出ている縮めた絵を取るのではなく、押したときに**出来上がりの
        # 大きさ**で焼き直す。サムネや告知に使うので、縮んだ絵では足りない。
        self.btn_png = QPushButton("この画面をPNGで保存…")
        self.btn_png.setToolTip(
            "いまの設定と見る位置で、出来上がりと同じ大きさの1コマを"
            + chr(10) + "PNG で保存します。")
        self.btn_png.clicked.connect(self._save_png)
        preview_lay.addLayout(at_row)
        png_row = QHBoxLayout()
        png_row.addStretch(1)
        png_row.addWidget(self.btn_png)
        preview_lay.addLayout(png_row)

        # ---- つまみ ----
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        bg_lay.addLayout(form)
        off_row = QHBoxLayout()
        self.sp_offset = QDoubleSpinBox()
        self.sp_offset.setDecimals(3)
        self.sp_offset.setRange(-3600.0, 3600.0)
        self.sp_offset.setSingleStep(0.1)
        self.sp_offset.setSuffix(" 秒")
        self.sp_offset.setValue(bg.offset if bg is not None else 0.0)
        self.sp_offset.setToolTip(
            "曲の 0 秒のときに、背景動画の何秒目を出すか。\n"
            "録画は曲の %.0f 秒前から始まるので、そのあいだは黒くなります。"
            % recorder.RECORD_LEAD_SEC)
        self.sp_offset.valueChanged.connect(self._schedule)
        self.btn_guess = QPushButton("音から推定")
        self.btn_guess.setToolTip("背景動画の音と曲の音源を見比べて、ずれを当てます。")
        self.btn_guess.clicked.connect(self._guess_offset)
        self.lb_sure = QLabel()
        off_row.addWidget(self.sp_offset)
        off_row.addWidget(self.btn_guess)
        self.lb_sure.setWordWrap(True)
        self.lb_sure.hide()
        off_row.addStretch(1)
        form.addRow("開始位置", off_row)
        form.addRow("", self.lb_sure)

        self.sp_dim = QSpinBox()
        self.sp_dim.setRange(0, 80)
        self.sp_dim.setSuffix(" %")
        self.sp_dim.setValue(int(round((bg.dim if bg is not None else 0.0) * 100)))
        self.sp_dim.setToolTip("背景を暗くして譜面を見やすくします。")
        self.sp_dim.valueChanged.connect(self._schedule)
        form.addRow("暗さ", _tight(self.sp_dim))

        self.cb_motion = QComboBox()
        self.cb_motion.addItem("元の動き", "keep")
        self.cb_motion.addItem("なめらか", "blend")
        self.cb_motion.setCurrentIndex(max(0, self.cb_motion.findData(
            getattr(bg, "motion", "keep"))))
        self.cb_motion.setToolTip(
            "録画より fps の低い動画を、前後のコマを混ぜてなめらかにします。\n"
            "速い動きは二重に見えることがあります。")
        form.addRow("動き", _tight(self.cb_motion))

        self.sp_lane = QSpinBox()
        self.sp_lane.setRange(0, 100)
        self.sp_lane.setSuffix(" %")
        self.sp_lane.setValue(int(round((bg.lane if bg is not None else 1.0) * 100)))
        self.sp_lane.setToolTip(
            "譜面レーンの地の濃さ。下げると背景が透けます。\n"
            "音符・文字・枠はそのままです。")
        self.sp_lane.valueChanged.connect(self._schedule)
        form.addRow("レーンの濃さ", _tight(self.sp_lane))

        # 踊り子とモブを背景の上に出すか(利用者の指定 2026-12-23)。
        self.chk_dancers = _FadeCheckBox("踊り子")
        self.chk_dancers.setChecked(bool(getattr(bg, "show_dancers", False)))
        self.chk_mob = _FadeCheckBox("モブ")
        self.chk_mob.setChecked(bool(getattr(bg, "show_mob", False)))
        crowd = QHBoxLayout()
        crowd.setSpacing(18)
        for c in (self.chk_dancers, self.chk_mob):
            c.toggled.connect(self._schedule)
            crowd.addWidget(c)
        crowd.addStretch(1)
        form.addRow("出現", crowd)

        # フェード。入りと終わりで別々に秒数を決める(利用者の指定 2026-10-25)。
        fade = QHBoxLayout()
        self.chk_in = _FadeCheckBox("入り")
        self.chk_in.setChecked(bool(getattr(bg, "fade_in", 0.0)))
        self.sp_in = QDoubleSpinBox()
        self.sp_in.setDecimals(1)
        self.sp_in.setRange(0.1, 30.0)
        self.sp_in.setSingleStep(0.5)
        self.sp_in.setSuffix(" 秒")
        self.sp_in.setValue(float(getattr(bg, "fade_in", 0.0)) or 1.0)
        self.chk_out = _FadeCheckBox("終わり")
        self.chk_out.setChecked(bool(getattr(bg, "fade_out", 0.0)))
        self.sp_out = QDoubleSpinBox()
        self.sp_out.setDecimals(1)
        self.sp_out.setRange(0.1, 30.0)
        self.sp_out.setSingleStep(0.5)
        self.sp_out.setSuffix(" 秒")
        self.sp_out.setValue(float(getattr(bg, "fade_out", 0.0)) or 1.0)
        self.cb_target = QComboBox()
        self.cb_target.addItem("画面全体", "all")
        self.cb_target.addItem("背景だけ", "bg")
        i = self.cb_target.findData(getattr(bg, "fade_target", "all"))
        self.cb_target.setCurrentIndex(max(0, i))
        fade.addWidget(self.chk_in)
        fade.addWidget(self.sp_in)
        fade.addStretch(1)
        fade_form.addRow("", fade)
        fade_end = QHBoxLayout()
        fade_end.addWidget(self.chk_out)
        fade_end.addWidget(self.sp_out)
        fade_end.addStretch(1)
        fade_form.addRow("", fade_end)
        fade_form.addRow("対象", self.cb_target)
        self.chk_in.toggled.connect(self.sp_in.setEnabled)
        self.chk_out.toggled.connect(self.sp_out.setEnabled)
        self.sp_in.setEnabled(self.chk_in.isChecked())
        self.sp_out.setEnabled(self.chk_out.isChecked())


        # ---- 飾り(ジャケット写真) ----
        # 以下の欄は **bg is not None** で見る。背景の道が空の bg は偽に
        # なるが、ジャケットは背景なしでも付けられるようになった
        # (2026-11-13)ので、偽だからと既定へ戻すと、窓を開いて閉じる
        # だけで大きさ・位置・枠が初期値へ戻ってしまう。
        art_row = QHBoxLayout()
        self.ed_art = QLineEdit(getattr(bg, "art", "") if bg is not None else "")
        self.ed_art.setPlaceholderText("なし（png / jpg）")
        if art_note:
            self.ed_art.setToolTip(art_note)
        self.ed_art.textChanged.connect(self._schedule)
        btn_art = QPushButton("選ぶ...")
        btn_art.clicked.connect(self._browse_art)
        btn_art_none = QPushButton("なし")
        btn_art_none.clicked.connect(lambda: self.ed_art.setText(""))
        art_lay.addWidget(self.ed_art)
        art_row.addWidget(btn_art)
        art_row.addWidget(btn_art_none)
        #: Player から開いたときだけ: 道は残したまま、ジャケットを出さない。
        self.chk_art_hidden = QCheckBox("表示しない")
        self.chk_art_hidden.setChecked(bool(jacket_hidden))
        # 暗い地でも読めるように(環境設定のチェックと同じ見た目)。
        self.chk_art_hidden.setStyleSheet(
            "QCheckBox { color: #e6edf7; font-size: 13px; spacing: 8px; background: transparent; }"
            "QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px;"
            " background-color: #152233; border: 1px solid #93a3bf; }"
            "QCheckBox::indicator:hover { border: 1px solid #4f9cf9; }"
            "QCheckBox::indicator:checked { background-color: #4f9cf9; border: 1px solid #4f9cf9; }")
        self.chk_art_hidden.toggled.connect(self._schedule)
        art_row.addSpacing(10)
        art_row.addWidget(self.chk_art_hidden)
        if self._context != "player":
            self.chk_art_hidden.hide()
        art_row.addStretch(1)
        art_lay.addLayout(art_row)

        art_opt = QFormLayout()
        art_opt.setHorizontalSpacing(14)
        art_opt.setVerticalSpacing(12)
        self.sp_art_pct = QSpinBox()
        self.sp_art_pct.setRange(2, 60)
        self.sp_art_pct.setSuffix(" %")
        self.sp_art_pct.setValue(int(round(getattr(bg, "art_pct", 20.0)
                                           if bg is not None else 20.0)))
        self.sp_art_pct.setToolTip("画面の高さに対する大きさ。")
        self.sp_art_pct.valueChanged.connect(self._schedule)
        self.sp_art_pad = QSpinBox()
        self.sp_art_pad.setRange(0, 400)
        self.sp_art_pad.setSuffix(" px")
        self.sp_art_pad.setValue(int(getattr(bg, "art_pad", 24) if bg is not None else 24))
        self.sp_art_pad.setToolTip("左と下の端からの余白。")
        self.sp_art_pad.valueChanged.connect(self._schedule)
        # 置き場所は**座標(画素)**(利用者の指定 2026-10-31)。0,0 がゲーム
        # 画面の下背景(レーンより下)の真ん中(利用者の指定 2026-11-14)。
        # 数字は 1080p の画素で、720p で書き出すときは同じ割合で縮める
        # (recorder.art_xy)ので、画質を替えても置き場所は変わらない。
        (lo_x, hi_x), (lo_y, hi_y) = recorder.ART_POS_RANGE
        # 既定は 0,0(recorder.ART_POS_DEFAULT)。
        dx, dy = recorder.ART_POS_DEFAULT
        pos_tip = (chr(10) + "0, 0 でレーンより下の背景の真ん中。"
                   + chr(10) + "数字は 1080p の画素で、"
                   + "720p などで書き出すときは同じ割合で縮めます。"
                   + chr(10) + "既定は (%d, %d)。" % (dx, dy))
        self.sp_art_x = QSpinBox()
        self.sp_art_x.setRange(lo_x, hi_x)
        self.sp_art_x.setSuffix(" px")
        self.sp_art_x.setValue(int(getattr(bg, "art_x", dx) if bg is not None else dx))
        self.sp_art_x.setToolTip("横の位置。右へ +、左へ −。" + pos_tip)
        self.sp_art_x.valueChanged.connect(self._schedule)
        self.sp_art_y = QSpinBox()
        self.sp_art_y.setRange(lo_y, hi_y)
        self.sp_art_y.setSuffix(" px")
        self.sp_art_y.setValue(int(getattr(bg, "art_y", dy) if bg is not None else dy))
        self.sp_art_y.setToolTip("縦の位置。下へ +、上へ −。" + pos_tip)
        self.sp_art_y.valueChanged.connect(self._schedule)
        art_opt.addRow("大きさ", _tight(self.sp_art_pct))
        art_opt.addRow("位置 X", _tight(self.sp_art_x))
        art_opt.addRow("位置 Y", _tight(self.sp_art_y))
        self.sp_art_edge = QSpinBox()
        self.sp_art_edge.setRange(0, 40)
        self.sp_art_edge.setSuffix(" px")
        self.sp_art_edge.setValue(int(getattr(bg, "art_edge", 6) if bg is not None else 6))
        self.sp_art_edge.setToolTip("写真のまわりの枠の太さ。0 で枠なし。")
        self.sp_art_edge.valueChanged.connect(self._schedule)
        self._art_color = str(getattr(bg, "art_edge_color", "#ffffff")
                              if bg is not None else "#ffffff")
        self.btn_art_color = QPushButton("枠の色")
        self.btn_art_color.clicked.connect(self._pick_art_color)
        edge_row = QHBoxLayout()
        edge_row.addWidget(self.sp_art_edge)
        edge_row.addWidget(self.btn_art_color)
        edge_row.addStretch(1)
        art_opt.addRow("枠", edge_row)
        self._show_art_color()
        art_lay.addLayout(art_opt)
        for spin in (self.sp_offset, self.sp_dim, self.sp_lane, self.sp_in,
                     self.sp_out, self.sp_art_pct, self.sp_art_x,
                     self.sp_art_y, self.sp_art_edge):
            spin.setAlignment(Qt.AlignCenter)

        # ---- 波形(音に合わせて動く棒) ----
        # **出さない。** 使わないことにした(利用者の指定 2026-10-31
        # 「ジャケットの下の波形は消して」)。中の仕掛けは残してあるが、
        # 窓から入れる口が無いので、どの道これ以降は描かれない。
        self._wave_color = "#ffb300"

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.Ok).setText("OK")
        box.button(QDialogButtonBox.Cancel).setText("キャンセル")
        box.button(QDialogButtonBox.Ok).setDefault(True)
        # 「既定にする」= いまの**見た目**を覚えて、次に開いたときの
        # 始まりにする(利用者の指定 2026-11-06)。絵の道は覚えない —
        # 曲ごとに選び直すもの。
        self.btn_def = QPushButton("既定にする")
        self.btn_def.setToolTip(
            "いまの暗さ・レーンの濃さ・フェード・ジャケットの大きさと"
            + chr(10) + "位置を、次に開いたときの始まりにします。"
            + chr(10) + "背景の動画とジャケットの絵は覚えません。")
        self.btn_def.clicked.connect(self._save_default)
        self.btn_def_clear = QPushButton("既定を消す")
        self.btn_def_clear.setToolTip("覚えた既定を忘れて、元の初期値に戻します。")
        self.btn_def_clear.clicked.connect(self._clear_default)
        self.lbl_def = QLabel("")
        self.lbl_def.setWordWrap(True)
        box.addButton(self.btn_def, QDialogButtonBox.ResetRole)
        box.addButton(self.btn_def_clear, QDialogButtonBox.ResetRole)
        row_def = QHBoxLayout()
        row_def.addWidget(self.lbl_def)
        row_def.addStretch()
        lay.addLayout(row_def)
        lay.addWidget(box)
        self._sync_default_buttons()
        if not self._allow_defaults:
            self.btn_def.hide()
            self.btn_def_clear.hide()
            self.lbl_def.hide()

        # 窓の大きさが変わったら見本も焼き直す(収まる大きさが変わるため)。
        self.view.installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._render)
        #: 見本の再生(BgPlayer)。止まっていれば None。
        self._play = None
        # 背景の動画のコマが別のスレッドで取れたら描き直す(見本は ffmpeg を
        # 待たない — record_bg_check._FrameLoader)。窓が消えれば Qt が
        # このつなぎを外す。
        frame_loader().ready.connect(self._frame_ready)
        if self._context == "player":
            # 録画でしか効かないもの。値はそのまま background() で返る。
            self.fade_group.hide()
            self.btn_png.hide()
            form.setRowVisible(crowd, False)
        self._sync_enabled()
        self._schedule()

    # ------------------------------------------------------------------
    def done(self, r):
        """閉じる(OK・キャンセル・×のどれでも通る)。

        閉じた窓も、呼び手が消すまでは生きている。そのあいだに見本の
        時計が鳴ると、録画の窓が再開した見積もりと**同じ画面外の画面**を
        取り合って描いてしまう(利用者の報告 2026-11-13 の固まり・落ち)。
        閉じたらすぐ時計と見張りを止め、YouTube の係からも手を離す。"""
        try:
            self._closed = True
            self._stop_play()
            self._timer.stop()
            self.view.removeEventFilter(self)
            try:
                frame_loader().ready.disconnect(self._frame_ready)
            except (RuntimeError, TypeError):
                pass
            self._release_yt()
        except Exception:  # noqa: BLE001
            from neotja import crashlog
            crashlog.log_handled("録画の背景の窓: done")
        super().done(r)

    def _release_yt(self):
        """落としている途中の係から手を離す(止めるよう頼むだけ。待たない)。"""
        worker, self._yt = self._yt, None
        for sig, slot in self._yt_links:
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._yt_links = []
        if worker is not None:
            try:
                worker.cancel()
            except RuntimeError:
                pass

    @_guarded
    def _frame_ready(self):
        """背景のコマが1枚取れた。開いていれば見本を描き直す。"""
        if not self._closed:
            self._timer.start(0)

    # ------------------------------------------------------------------
    def eventFilter(self, obj, ev):
        try:
            from PySide6.QtCore import QEvent
            if (not self._closed and obj is self.view
                    and ev.type() == QEvent.Resize):
                self._timer.start(PREVIEW_MS)
        except Exception:  # noqa: BLE001
            from neotja import crashlog
            crashlog.log_handled("録画の背景の窓: eventFilter")
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------------
    # 既定(利用者の指定 2026-11-06「デフォルト設定を自分で作れるように」)
    # ------------------------------------------------------------------
    def _sync_default_buttons(self):
        cfg = settings_mod.load_settings()
        has = isinstance(cfg.get("rec_bg_default"), dict) and             bool(cfg.get("rec_bg_default"))
        self.btn_def_clear.setEnabled(has)
        self.lbl_def.setText("既定を覚えています。" if has else "")

    def _save_default(self):
        if not self._allow_defaults:
            return
        cfg = settings_mod.load_settings()
        cfg["rec_bg_default"] = recorder.bg_defaults(self.background())
        settings_mod.save_settings(cfg)
        self._sync_default_buttons()
        self.lbl_def.setText("いまの設定を既定にしました。")

    def _clear_default(self):
        if not self._allow_defaults:
            return
        cfg = settings_mod.load_settings()
        cfg.pop("rec_bg_default", None)
        settings_mod.save_settings(cfg)
        self._sync_default_buttons()
        self.lbl_def.setText("既定を消しました。")

    def jacket_hidden(self):
        """「表示しない」に印があるか(Player から開いたときだけ意味がある)。"""
        return self._context == "player" and self.chk_art_hidden.isChecked()

    def background(self):
        """いま欄に入っている背景。path が空なら「背景なし」。"""
        return recorder.RecordBackground(
            self.ed_path.text().strip(),
            offset=self.sp_offset.value(),
            dim=self.sp_dim.value() / 100.0,
            lane=self.sp_lane.value() / 100.0,
            fade_in=self.sp_in.value() if self.chk_in.isChecked() else 0.0,
            fade_out=self.sp_out.value() if self.chk_out.isChecked() else 0.0,
            fade_target=self.cb_target.currentData(),
            art=self.ed_art.text().strip(),
            art_pct=self.sp_art_pct.value(),
            art_pad=self.sp_art_pad.value(),
            art_x=self.sp_art_x.value(),
            art_y=self.sp_art_y.value(),
            art_edge=self.sp_art_edge.value(),
            art_edge_color=self._art_color,
            wave=False,
            wave_pct=15.0,
            wave_color=self._wave_color,
            wave_alpha=70,
            motion=self.cb_motion.currentData(),
            show_dancers=self.chk_dancers.isChecked(),
            show_mob=self.chk_mob.isChecked(),
            art_track=(self._art_track(self.ed_art.text().strip())
                       if self._art_track else None))

    def _sync_enabled(self):
        on = bool(self.ed_path.text().strip())
        for wdg in (self.sp_offset, self.sp_dim, self.sp_lane, self.chk_in,
                    self.chk_out, self.cb_target):
            wdg.setEnabled(on)
        # 踊り子・モブは、ジャケットだけのときも選べる。
        for wdg in (self.chk_dancers, self.chk_mob):
            wdg.setEnabled(on or bool(self.ed_art.text().strip()))
        self.cb_motion.setEnabled(on and not recorder.RecordBackground(
            self.ed_path.text().strip()).is_image)
        # ジャケットは**背景が無くても**付けられる(利用者の指定 2026-11-13
        # 「背景なしでデフォルト背景でもジャケットつけられるようにしてほしい」)。
        # いつもの画面の上へ重ねる(recorder._art_only_filter_complex)。
        # 見る時刻のつまみも、ジャケットの切り替えを確かめるのに要る。
        for wdg in (self.ed_art, self.sp_art_pct, self.sp_art_pad,
                    self.sp_art_x, self.sp_art_y,
                    self.sp_art_edge, self.btn_art_color):
            wdg.setEnabled(True)
        # 背景もジャケットも「なし」でも、画面があれば**いつもの見た目の
        # サムネ**は出せる(利用者の報告 2026-11-16「背景なしだとPNGで
        # 保存が押せない」)。_frame は空の背景を _compose_plain_frame へ
        # 回すので、ジャケットが無くても描ける。画面が無いのはまとめ録画
        # から開いたときだけで、そのときは今までどおり背景かジャケットが要る。
        self.sl_at.setEnabled(on or bool(self.ed_art.text().strip())
                              or self._screen() is not None)
        # 見本が出せるときだけ押せる(出ないときに押しても書くものが無い)。
        self.btn_png.setEnabled(self.sl_at.isEnabled())
        self.btn_play.setEnabled(self.sl_at.isEnabled())
        self.sp_in.setEnabled(on and self.chk_in.isChecked())
        self.sp_out.setEnabled(on and self.chk_out.isChecked())
        # 「音から推定」は動画(＝音が入りうるもの)で、曲の音源があるときだけ。
        bg = self.background()
        self.btn_guess.setEnabled(on and not bg.is_image and bool(self._song))

    def _show_art_color(self):
        """ボタンの地をいまの色にする(見れば分かるように)。"""
        c = QColor(self._art_color)
        fg = "#000" if c.lightness() > 140 else "#fff"
        self.btn_art_color.setStyleSheet(
            "QPushButton{background:%s;color:%s}" % (self._art_color, fg))

    @_guarded
    def _pick_art_color(self):
        from PySide6.QtWidgets import QColorDialog
        c = QColorDialog.getColor(QColor(self._art_color), self, "枠の色")
        if c.isValid():
            self._art_color = c.name()
            self._show_art_color()
            self._schedule()

    @_guarded
    def _browse_art(self):
        got, _ = QFileDialog.getOpenFileName(
            self, "ジャケット写真",
            self.ed_art.text().strip() or "",
            "画像 (*.png *.jpg *.jpeg *.bmp *.webp);;すべて (*.*)")
        if got:
            self.set_art_file(got)

    def set_art_file(self, path):
        """選んだジャケットを ユーザーデータ/ジャケット へ写して、その道を使う
        (元の絵を消しても困らないように)。写せなければ元の道のまま。"""
        from neotja import user_dirs
        self.ed_art.setText(user_dirs.copy_into("jackets", path))

    @_guarded
    def _browse(self):
        got, _ = QFileDialog.getOpenFileName(
            self, "背景に使う動画・画像",
            self.ed_path.text().strip() or "", FILE_FILTER)
        if got:
            self.ed_path.setText(got)

    def youtube_dir(self):
        """YouTube から落とした背景の動画の置き場所: ユーザーデータ/YouTube。
        作れなければ今までどおり録画の書き出し先(無ければ背景の欄の場所)。"""
        from neotja import user_dirs
        try:
            return str(user_dirs.user_dir("youtube"))
        except OSError:
            return self._out_dir or os.path.dirname(self.ed_path.text()) or "."

    @_guarded
    def _from_youtube(self):
        """URL を貼って、背景に敷く動画を落とす(利用者の指定 2026-10-25
        「新規作成の時と同じように YouTube からダウンロードしたい」)。

        落とし屋は新規作成と同じ YtDlpDownloadWorker。あちらは音だけを
        取るので、こちらは want="video" で頼む。"""
        from PySide6.QtWidgets import QMessageBox, QProgressDialog
        from neotja.ytdlp_worker import YtDlpDownloadWorker
        url, height = self._ask_youtube()
        if not url or self._closed:
            return
        out_dir = self.youtube_dir()
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError:
            pass
        prog = QProgressDialog("用意しています...", "やめる", 0, 100, self)
        prog.setWindowTitle("YouTube から")
        prog.setWindowModality(Qt.WindowModal)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        # 親は付けない(_keep_worker が窓より長く持つ)。窓を親にすると、
        # 落としている最中に窓を閉じて消したとき、走っている係ごと消されて
        # 落ちる。
        worker = YtDlpDownloadWorker(url, out_dir, parent=None, want="video",
                                     max_height=height)
        _keep_worker(worker)
        self._release_yt()                     # 前の係がいれば手を離す
        self._yt = worker

        def on_pct(v):
            if v is None or v < 0:
                prog.setRange(0, 0)            # 何割か分からないときは流す
            else:
                prog.setRange(0, 100)
                prog.setValue(int(v))

        @_guarded
        def done(path, title, _uploader, _thumb):
            prog.close()
            if self._closed:
                return
            self.ed_path.setText(path)
            self.show_youtube_height(getattr(worker, "video_height", None), height)
            self.setWindowTitle("録画の背景 — %s" % (title or ""))

        @_guarded
        def failed(msg):
            prog.close()
            if self._closed:
                return
            QMessageBox.warning(self, "YouTube から",
                                "ダウンロードできませんでした。\n%s" % msg)

        on_pct = _guarded(on_pct)
        label = _guarded(prog.setLabelText)
        # どれも窓(と進み具合の窓)を触るので、窓を閉じたら外す(_release_yt)。
        self._yt_links = [(worker.progress, label),
                          (worker.progress_pct, on_pct),
                          (worker.finished_ok, done),
                          (worker.failed, failed)]
        for sig, slot in self._yt_links:
            sig.connect(slot)
        prog.canceled.connect(worker.cancel)
        worker.start()

    #: 前に選んだ画質(アプリを閉じるまで)。
    _yt_height = 1080

    def _ask_youtube(self):
        """URL と画質を聞く。やめたら ("", 0)。"""
        from neotja.ytdlp_worker import VIDEO_HEIGHTS
        dlg = QDialog(self)
        dlg.setObjectName("RecordBackgroundDialog")   # この窓と同じ見た目に
        dlg.setWindowTitle("YouTube から")
        dlg.setMinimumWidth(460)
        form = QFormLayout(dlg)
        form.setContentsMargins(20, 18, 20, 16)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        url = QLineEdit()
        url.setClearButtonEnabled(True)
        quality = QComboBox()
        for h in VIDEO_HEIGHTS:
            quality.addItem("4K" if h == 2160 else "%dp" % h, h)
        quality.setCurrentIndex(max(0, quality.findData(type(self)._yt_height)))
        form.addRow("URL", url)
        form.addRow("画質", _tight(quality))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = box.button(QDialogButtonBox.Ok)
        ok.setText("ダウンロード")
        box.button(QDialogButtonBox.Cancel).setText("キャンセル")
        ok.setDefault(True)
        ok.setEnabled(False)
        url.textChanged.connect(lambda t: ok.setEnabled(bool(t.strip())))
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        form.addRow(box)
        got = dlg.exec() == QDialog.Accepted
        text, height = url.text().strip(), int(quality.currentData())
        dlg.deleteLater()
        if not got:
            return "", 0
        type(self)._yt_height = height
        return text, height

    def show_youtube_height(self, height, want=0):
        """落とした動画が低い解像度(720p 未満)か、選んだ画質に届かなければ、
        その値だけ出す。"""
        from neotja.ytdlp_worker import MIN_VIDEO_HEIGHT
        if height and int(height) < max(MIN_VIDEO_HEIGHT, int(want or 0)):
            self.lb_yt_res.setText("%dp" % int(height))
            self.lb_yt_res.show()
        else:
            self.lb_yt_res.clear()
            self.lb_yt_res.hide()

    @_guarded
    def _guess_offset(self):
        """背景の音と曲の音源を見比べて、ずれを当てる。

        当てた値は**欄に入れるだけ**(仕様 2026-10-24「候補として欄に
        入れるだけにする」)。そのまま見本で確かめてもらう。"""
        from PySide6.QtWidgets import QApplication, QMessageBox
        from neotja import bg_align
        bg = self.background()
        if not bg or not self._song:
            QMessageBox.information(self, "音から推定",
                                    "曲の音源が無いので推定できません。")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            got, sure = bg_align.estimate_offset(self._song, bg.path)
        finally:
            QApplication.restoreOverrideCursor()
        if got is None:
            QMessageBox.information(
                self, "音から推定",
                "音源から推定できませんでした。\n"
                "背景の動画に音が入っていないか、曲と違う音のようです。")
            return
        self.sp_offset.setValue(got)
        self.lb_sure.show()
        self.lb_sure.setText("推定 %.3f 秒（確からしさ %d%%）"
                             % (got, int(round(sure * 100))))

    # ------------------------------------------------------------------
    @_guarded
    def _schedule(self):
        if self._closed:
            return
        self._sync_enabled()
        at = self.sl_at.value() / 100.0
        self.lb_at.setText("%6.2f 秒" % at)
        if self._play is not None:
            # 再生したまま、いまの設定・位置へ合わせる。
            self._play.change(self._shown_background(), at)
            return
        self._timer.start(PREVIEW_MS)

    # ---- 見本の再生(利用者の指定 2026-12-30) ----------------------------
    @_guarded
    def _toggle_play(self):
        if self._play is not None:
            self._stop_play()
            self._schedule()
            return
        from neotja.dialogs.record_bg_play import BgPlayer
        at = self.sl_at.value() / 100.0
        if at >= self._duration - 0.05:
            at = 0.0
        self._timer.stop()
        self._play = BgPlayer(self._shown_background(), at, self._screen(),
                              self._canvas_wh, parent=self)
        self._play.shown.connect(self._play_frame)
        self.btn_play.setText("停止")
        self._play.start()

    def _stop_play(self):
        play, self._play = self._play, None
        if play is not None:
            play.stop()
            play.deleteLater()
            self.btn_play.setText("再生")

    @_guarded
    def _play_frame(self, img, at):
        if self._closed or self._play is None:
            return
        self.sl_at.blockSignals(True)
        self.sl_at.setValue(int(at * 100))
        self.sl_at.blockSignals(False)
        self.lb_at.setText("%6.2f 秒" % at)
        self._show_image(img, Qt.FastTransformation)
        if at >= self._duration:
            self._stop_play()

    def _shown_background(self):
        """見本に出す背景(「表示しない」のジャケットは外す)。"""
        bg = self.background()
        if self.jacket_hidden():
            bg.art = ""
            bg.art_track = None
        return bg

    def _screen(self):
        """重ねる画面(無ければ作る)。まとめ録画から開いたときは None。"""
        if self._widget is None:
            self._widget = self._make_widget()
        return self._widget

    def _frame(self, wait=True):
        """いまの設定と見る位置の1コマ。(絵, 出せないときの文言) を返す。

        見本も PNG の書き出しも**ここ1か所**で作る。別々に組むと、
        見本と保存した絵が食い違っても気づけない。

        wait=False(見本)は背景の動画のコマを待たない。まだ取れていなければ
        (PENDING, "") を返す。"""
        bg = self._shown_background()
        # 背景が空なら「いつもの見た目(+あればジャケット)」の経路。
        # ジャケットが無くても、画面があればサムネは描ける(_sync_enabled)。
        plain = not bg and (recorder.wants_art_only(bg)
                            or self._screen() is not None)
        if not plain and (not bg or not os.path.exists(bg.path)):
            return None, ("背景かジャケットを選ぶと、ここに重なった"
                          "1コマが出ます。")
        self._screen()
        if plain and self._widget is None:
            # まとめ録画から開いたとき(重ねる譜面が決まらない)は、背景が
            # 無ければ出す絵が無い。
            return None, "背景を選ぶと、ここに重なった1コマが出ます。"
        if self._widget is None:
            # まとめ録画から開いたときは、重ねる譜面が1つに決まらない。
            # 背景だけを出す(暗さと位置はここで見られる)。
            cw, ch = self._canvas_wh or (960, 540)
            img = _bg_frame(bg, bg.offset + self.sl_at.value() / 100.0,
                            cw, ch, wait=wait)
        else:
            img = compose_check_frame(self._widget, bg,
                                      self.sl_at.value() / 100.0,
                                      canvas=self._canvas_wh,
                                      song=self._song, wait=wait)
        if img is PENDING:
            return PENDING, ""
        if img is None:
            return None, "背景のコマを取り出せませんでした。"
        return img, ""

    @_guarded
    def _render(self):
        # 閉じた窓・隠れた窓では描かない(done の説明)。
        if self._closed or not self.isVisible() or self._play is not None:
            return
        img, msg = self._frame(wait=False)
        if img is PENDING:
            # 背景のコマを取りに行っている。前の絵を出したまま待つ — 取れたら
            # _frame_ready がもう一度ここへ来る。
            return
        if img is None:
            self.view.setText(msg)
            return
        self._show_image(img)

    def _show_image(self, img, how=Qt.SmoothTransformation):
        # **入る大きさに収める。** 幅だけで縮めていたので、窓が低いと
        # 下が切れて「レーンの所だけ」に見えていた(利用者の報告
        # 2026-10-26「全部プレビューしてほしい」)。
        box = self.view.contentsRect()
        bw = max(160, min(self.MAX_VIEW_W, box.width()))
        bh = max(120, box.height())
        pm = QPixmap.fromImage(img).scaled(bw, bh, Qt.KeepAspectRatio,
                                           how)
        self.view.setPixmap(pm)

    # ------------------------------------------------------------------
    # PNG の書き出し
    # ------------------------------------------------------------------
    def _png_dir(self):
        """保存の窓を最初に開く場所。録画の書き出し先 → 譜面のフォルダ →
        前回 PNG を置いた場所 → ホーム、の順で、実在するものを使う
        (外付けを外したなどで無くなったフォルダは飛ばす)。"""
        cfg = settings_mod.load_settings()
        for cand in (self._out_dir,
                     os.path.dirname(self._chart) if self._chart else "",
                     str(cfg.get("rec_bg_png_dir", "") or "")):
            if cand and os.path.isdir(cand):
                return cand
        return os.path.expanduser("~")

    def _png_name(self):
        """既定のファイル名「譜面名_分-秒.png」。同じ曲で何コマか書き出しても
        見る位置で見分けられるように時刻を付ける(":" は名前に使えないので "-")。"""
        if self._file_title:
            return self._file_title + ".png"
        at = int(self.sl_at.value() / 100.0)
        base = (os.path.splitext(os.path.basename(self._chart))[0]
                if self._chart else "背景")
        return "%s_%02d-%02d.png" % (base, at // 60, at % 60)

    @_guarded
    def _save_png(self):
        """見ているコマを出来上がりの大きさで焼いて PNG に保存する。

        欄も見本も触らない(焼くだけ)。保存の窓でやめたら何もしない。"""
        self._stop_play()
        img, msg = self._frame()
        if img is None:
            self.lbl_def.setText(msg)
            return
        got, _ = QFileDialog.getSaveFileName(
            self, "この画面をPNGで保存",
            os.path.join(self._png_dir(), self._png_name()),
            "PNG 画像 (*.png)")
        if not got:
            return
        if not got.lower().endswith(".png"):
            got += ".png"
        if not img.save(got, "PNG"):
            self.lbl_def.setText("保存できませんでした: %s" % got)
            return
        # 置いた場所を覚える。譜面も書き出し先も分からない(まとめ録画)
        # ときに、次はここから開けるように。
        cfg = settings_mod.load_settings()
        cfg["rec_bg_png_dir"] = os.path.dirname(got)
        settings_mod.save_settings(cfg)
        self.lbl_def.setText("保存しました: %s（%d×%d）"
                             % (os.path.basename(got), img.width(), img.height()))
