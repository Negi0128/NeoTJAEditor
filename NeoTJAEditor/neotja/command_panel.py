"""作譜モードの命令パネル。

ゲーム画面の**空いている場所**(レーンの枠より上・右寄り)に置く板。値を決めて
「追加」を押すと、その命令が**編集カーソルの位置**に入る(PeepoDrumKit の右の
パネルと同じ形)。右クリックのメニューや行の直接クリックと同じ操作を、目に
見えるボタンでもできるようにするためのもの — TJA の命令を覚えていなくても
譜面が作れる、という利用者の狙いに沿う。

置ける高さは、レーンの枠の上までの 110px ほどしかない(game_screen の
LANE_Y=196、枠はその 56px 上から)。窓は広げない・レーンには触らない、という
指定なので、縦積みにはせず **命令ごとの枠を横に並べた 3×2 のます目** にして
収めている。

値の欄は、カーソルが動くたびに「その位置で今効いている値」へ追従する。
ただし自分が触っている欄(フォーカスがある欄)は書き換えない — 入力中に
数字が飛ぶのを防ぐため。
"""

from neotja.measure_value import fmt_meter, fmt_part, parse_meter
from PySide6.QtCore import Qt, QTimer, Signal, QEvent
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QSpinBox,
                               QVBoxLayout)


class _SelectAllOnClick:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lineEdit().installEventFilter(self)

    def eventFilter(self, obj, event):
        if (obj is self.lineEdit() and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton):
            # 通常のマウス処理が選択を解除した後で選ぶ。上下ボタンには干渉しない。
            QTimer.singleShot(0, self.selectAll)
        return super().eventFilter(obj, event)


class _CommandDoubleSpinBox(_SelectAllOnClick, QDoubleSpinBox):
    pass


class _BpmSpinBox(_CommandDoubleSpinBox):
    """BPM の欄。矢印・ホイールは 1 ずつ、Shift を押しながらなら 0.1 ずつ
    (αテストの要望 2026-12-16)。"""

    FINE_STEP = 0.1

    def stepBy(self, steps):
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            self.setValue(round(self.value() + steps * self.FINE_STEP,
                                self.decimals()))
            return
        super().stepBy(steps)

    def scale_by(self, k):
        """いまの値を k 倍にする。入る範囲を超えるなら何もしない。"""
        v = self.value() * k
        if self.minimum() <= v <= self.maximum():
            self.setValue(v)


class _ScrollSpinBox(_CommandDoubleSpinBox):
    entered = Signal()
    stepped = Signal()

    def __init__(self):
        super().__init__()
        self.setKeyboardTracking(False)

    def keyPressEvent(self, event):
        enter = event.key() in (Qt.Key_Return, Qt.Key_Enter)
        super().keyPressEvent(event)
        if enter:
            # Enter はここで使い切る。親(ゲーム画面など)へ流れると、そちらの
            # キー操作まで動いてしまう。
            event.accept()
            self.entered.emit()

    def stepBy(self, steps):
        old = self.value()
        super().stepBy(steps)
        if self.value() != old:
            self.stepped.emit()


class _CommandSpinBox(_SelectAllOnClick, QSpinBox):
    pass


class _MeterSpinBox(_CommandDoubleSpinBox):
    """拍子記号の分子・分母。小数も入る(`0.25/16`。利用者の指定 2026-12-03)。

    整数は「4」のまま出す(「4.000000」にしない)。矢印は 1 ずつ。1 より
    下へは矢印では行かない(0.25 などは打って入れる)。"""

    DECIMALS = 6

    def __init__(self):
        super().__init__()
        self.setDecimals(self.DECIMALS)
        self.setRange(10 ** -self.DECIMALS, 99999)
        self.setSingleStep(1.0)

    def textFromValue(self, value):
        return fmt_part(round(float(value), self.DECIMALS))

    def stepBy(self, steps):
        if self.value() + steps < 1:
            if self.value() <= 1:
                return
            self.setValue(1)
            return
        super().stepBy(steps)


class CommandPanel(QFrame):
    #: 値のある命令を置く。(名前, 値)。名前は note_edit.COMMAND_NAMES。
    placeCommand = Signal(str, object)
    #: すでに置いてある命令の値を書き換える。(名前, 値)。どの命令かは
    #: 呼ばれた側(preview_dock)が、選んでいるもの/カーソルの位置から決める。
    editCommand = Signal(str, object)
    #: 開始/終了の印を置く。(種類, "on"/"off")。種類は GOGO / BARLINE。
    placeMarker = Signal(str, str)
    #: 譜面分岐の系統を選ぶ。("N"/"E"/"M")
    selectBranch = Signal(str)
    #: 拍子の「!」。選んだ音符すべてに小節線が付くように拍子を変える
    #: (利用者の指定 2026-10-31)。
    meterSplitRequested = Signal()
    #: スクロールの「!」。ハイスピ変換の窓を開く(利用者の指定 2026-10-31)。
    #: 欄ごとの「!」。その欄の値を**選んだ音符すべて**に付ける。(名前, 値)
    selectionCommand = Signal(str, object)
    #: 値の無い欄(ゴーゴー / 小節線)の「!」。付けるか外すかを選ぶ小メニューを
    #: 出してもらう。(種類, 押されたボタン)
    selectionRegion = Signal(str, object)
    #: 元に戻す / やり直す(利用者の要望 2026-10-08)。キー(Ctrl+Z / Ctrl+Y)と
    #: 同じ所へ繋ぐ。
    undoRequested = Signal()
    redoRequested = Signal()

    #: 命令の行の種類 → その枠を持っている欄の名前(set_values の editing 用)。
    KINDS = ("bpm", "measure", "hs")

    #: 欄ごとの「!」ボタンの幅。
    MARK_W = 26
    #: 元に戻す / やり直すの高さ(譜面分岐の下に横長で置く)。レーンの枠まで
    #: 残りが少ないので、ほかのボタン(24px)より薄い**細長い**形にする
    #: (利用者の指定 2026-10-08)。枠(cmdBox)も付けない。
    UNDO_H = 16
    #: 3つの枠 + 間 6x2 + 左右の余白 6x2 + 6。822 まで広げたら左端が連打数の
    #: 扇(game_screen の ROLL_FAN_*、5桁の数字ぶんまで)に掛かったので、
    #: 掛からない所まで戻して 720(枠 230)。扇の右端 x=542 から 6px 空けて
    #: 1280 - 10 - 720 = 550(利用者の指定 2026-12-02)。
    WIDTH = 720
    #: 4 + 52 + 3 + 52 + 3 + 16 + 2。ます目を詰めたので外の大きさは据え置き。
    HEIGHT = 132
    #: 命令1つぶんの枠の大きさ。
    BOX_W = 230
    #: 拍子記号の欄と「追加」の幅。
    #: 枠の中 216px に 69 + 2 + 4 + 2 + 69 + 2(伸び) + 2 + 38 + 2 + 26 = 216
    #: (この枠だけ並びの間を 2px に詰める)。
    #: 扇に掛からない幅ではここまでで、矢印を残したまま見えるのは 4桁(9999)。
    #: 5桁は打てるが、欄の中で横に送って見る(2026-12-02)。
    MEASURE_SPIN_W = 69
    MEASURE_BTN_W = 38
    #: 58 -> 52。「戻す / 進む」の行を下に足したぶん、ます目の背を詰めた
    #: (利用者の指定 2026-10-08)。パネルの外の大きさは 672x132 のまま
    #: — ゲージの箱(y=141 から)に掛からない高さがここまでしかない。
    #: 中身(見出し16 + 間1 + ボタン30 + 余白2+2)でちょうど 52。50 にしたら
    #: ボタンの下が 4px 欠けていた(利用者の報告 2026-10-08)。
    BOX_H = 52

    def __init__(self, parent=None):
        super().__init__(parent)
        # 種類 → (枠, ボタン)。「追加」と「変更」を切り替えるために持つ。
        # ボタンの無い枠なら None(いまは3つともボタンがある)。
        self._boxes = {}
        # 値をいじってから入れるまでの待ち。種類 → QTimer。
        self._auto_timers = {}
        # 待っているあいだ控えておく、いじった時点の値。種類 → 値。
        self._auto_pending = {}
        # こちらから欄を書き換えている最中(set_values)。そのあいだは入れない。
        self._syncing = False
        # 倍率 ⇔ 見た目BPM を写し合っている最中。行ったり来たりを止める。
        self._linking = False
        # 倍率欄の表示は3桁のまま、見た目BPMから求めた倍率は丸めずに保持する。
        self._hs_exact = None
        # 欄ごとの「!」(選んだ音符へまとめて効かせる)。
        self._marks = []
        # いま「変更」になっている種類。
        self._editing = set()
        # 譜面分岐の入れ物(_branch_box で作る)。
        self._branch_auto = None
        self._branch_combo = None
        self._branch_title = None
        self._branch_level = None
        self._has_branches = False
        self.setObjectName("commandPanel")
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        # ゲーム画面の上に置くので、窓の QSS 任せにせず自前で色を決める
        # (暗い背景に暗い文字だと読めない)。
        self.setStyleSheet(self._style_for(1.0))

        grid = QGridLayout(self)
        # 上下の余白は詰める(細長い「戻す / 進む」の行をここに足したので、
        # レーンの枠までの残りが惜しい)。
        grid.setContentsMargins(6, 4, 6, 2)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        self._grid = grid
        #: いま当てている表示倍率(1.0 = 原寸)。
        self._ui_scale = 1.0

        # --- BPM ---
        self.sp_bpm = _BpmSpinBox()
        self.sp_bpm.setDecimals(3)
        self.sp_bpm.setRange(1.0, 9999.0)
        self.sp_bpm.setValue(120.0)
        self.sp_bpm.setFixedWidth(106)
        self.sp_bpm.setToolTip("Shift を押しながら矢印・ホイールで 0.1 ずつ動きます。")
        # 半分・倍(αテストの要望 2026-12-16)。矢印と同じで、すぐ譜面に入る。
        self._bpm_scale_buttons = []
        for text, k in (("÷2", 0.5), ("×2", 2.0)):
            b = QPushButton(text)
            b.setFixedWidth(30)
            b.clicked.connect(lambda _c=False, _k=k: self.sp_bpm.scale_by(_k))
            self._bpm_scale_buttons.append(b)
        # BPM の「!」は使い道が無いので出さない(利用者の指定 2026-10-31)。
        # 「追加」ボタンは戻す(利用者の報告 2026-11-13「BPM追加ボタンが右上の
        # パネルから消えちゃった」)。13.0.9 で欄をいじれば入る形にしたとき
        # ボタンごと外したが、それだと**いまと同じ BPM をもう一か所へ置く**
        # 手が無い。スクロールと同じく auto のままボタンも出す。
        # 枠の中 216px を 106 + 4 + 30 + 4 + 30 + 4 + 38 で埋める。
        grid.addWidget(self._box("bpm", "BPM",
                                 [self.sp_bpm] + self._bpm_scale_buttons,
                                 "BPMCHANGE",
                                 lambda: self.sp_bpm.value(), auto=True,
                                 mark=None, button=True,
                                 btn_w=self.MEASURE_BTN_W),
                       0, 0)

        # --- 拍子記号 ---
        self.sp_num = _MeterSpinBox()
        self.sp_num.setValue(4)
        self.sp_num.setFixedWidth(self.MEASURE_SPIN_W)
        self.sp_den = _MeterSpinBox()
        self.sp_den.setValue(4)
        self.sp_den.setFixedWidth(self.MEASURE_SPIN_W)
        slash = QLabel("/")
        slash.setFixedWidth(4)
        slash.setAlignment(Qt.AlignCenter)
        # 拍子の「!」は**選んだ音符ごとに小節線を付ける**
        # (利用者の指定 2026-10-31)。
        measure_box = self._box("measure", "拍子記号",
                                 [self.sp_num, slash, self.sp_den], "MEASURE",
                                 lambda: fmt_meter(self.sp_num.value(),
                                                   self.sp_den.value()),
                                 mark=self._meter_mark,
                                 btn_w=self.MEASURE_BTN_W)
        measure_box.layout().itemAt(1).layout().setSpacing(2)
        grid.addWidget(measure_box, 0, 1)

        # --- スクロール(HS): 倍率と「見た目BPM」。どちらを変えても連動する
        #     (利用者の指定 2026-10-08)。本文へ書くのは倍率のほう。
        self.sp_hs = _ScrollSpinBox()
        self.sp_hs.setDecimals(3)
        self.sp_hs.setRange(-100.0, 100.0)
        self.sp_hs.setSingleStep(0.05)
        self.sp_hs.setValue(1.0)
        # 枠の中(216px)をちょうど埋める幅にする: 86 + 4 + 84 + 4 + 38(「追加」は3つの枠で同じ幅)。
        # 「!」を外したあと 64/62/36 のままだったので、真ん中に 32px の
        # すき間が空いて「追加」だけ右へ浮いていた(利用者の報告
        # 2026-11-05「SCROLLパネル微妙にレイアウト崩れてる」)。
        # 枠の幅(BOX_W)を変えたら、ここも合わせて埋め直すこと。
        self.sp_hs.setFixedWidth(86)
        self.sp_hs.setToolTip("流れる速さの倍率(#SCROLL)。Enterでカーソル位置へ配置します\n"
                              "(そこに置いてあれば、その値を書き換えます)。")
        self.sp_hs_bpm = _ScrollSpinBox()
        self.sp_hs_bpm.setDecimals(1)
        self.sp_hs_bpm.setRange(0.0, 99999.0)
        self.sp_hs_bpm.setSingleStep(1.0)
        self.sp_hs_bpm.setValue(120.0)
        self.sp_hs_bpm.setFixedWidth(84)
        self.sp_hs_bpm.setToolTip(
            "見た目の速さを BPM で。いまの BPM × 倍率。\n"
            "Enterで倍率をカーソル位置へ配置します\n"
            "(そこに置いてあれば、その値を書き換えます)。")
        # スクロールの「!」(ハイスピ変換)は外した。「追加」を足したぶん
        # 欄が狭く、同じことはツールバーの「ハイスピ変換」と右クリックの
        # メニューからできる(利用者の指定 2026-11-05)。
        self.sp_hs.valueChanged.connect(self._on_hs_value_changed)
        grid.addWidget(self._box("hs", "スクロール  倍率 / 見た目BPM",
                                 [self.sp_hs, self.sp_hs_bpm], "SCROLL",
                                 self._scroll_value, mark=None,
                                 btn_w=self.MEASURE_BTN_W),
                       0, 2)
        # 倍率 ⇔ 見た目BPM の連動。BPM の欄が動いたときも見た目を出し直す。
        self.sp_bpm.valueChanged.connect(self._sync_hs_bpm)
        self.sp_hs_bpm.valueChanged.connect(self._on_hs_bpm_changed)
        for spin in (self.sp_hs, self.sp_hs_bpm):
            # Enter も▲▼と同じ道を通す。カーソルの所にスクロールが置いてあれば
            # その行の値を書き換え、無ければ新しく置く(利用者の報告 2026-11-14
            # 「Enterで変えると行が増える」)。
            spin.entered.connect(self._apply_scroll_step)
            spin.stepped.connect(self._apply_scroll_step)

        # --- 小節線 / GOGO: 値が無いのでボタン2つ ---
        # 小節線の「!」は使い道が無いので出さない(利用者の指定 2026-10-31)。
        grid.addWidget(self._pair_box("小節線の表示", "表示", "非表示",
                                      lambda: self.placeMarker.emit("BARLINE", "off"),
                                      lambda: self.placeMarker.emit("BARLINE", "on")),
                       1, 0)
        grid.addWidget(self._pair_box("ゴーゴータイム", "開始", "終了",
                                      lambda: self.placeMarker.emit("GOGO", "on"),
                                      lambda: self.placeMarker.emit("GOGO", "off"),
                                      "GOGO"),
                       1, 1)

        # --- 譜面分岐: どの系統を見て(編集して)いるか ---
        grid.addWidget(self._branch_box(), 1, 2)

        # --- 元に戻す / やり直す: 譜面分岐の下に横長で ---
        grid.addWidget(self._undo_box(), 2, 2)


        # 縮めるときに戻れるよう、原寸の寸法をここで覚えておく。
        self._capture_base()

    # ------------------------------------------------------------------
    # 表示倍率にあわせて縮める
    #
    # ゲーム画面は ScaledHost が倍率をかけて描くが、このパネルは画面の上に
    # 重ねた**ふつうのウィジェット**なので倍率がかからない。小さい画面
    # (ノートPC)ではパネルだけが原寸のまま残り、右や下が切れていた。
    # 窓の大きさは変えない・並びも変えない・文字が小さくなるのは構わない、
    # という指定(利用者 2026-10-02)なので、寸法と文字を原寸から掛け直す。
    # ------------------------------------------------------------------
    #: QSS の px は倍率をかけて作る。min-height と font-size だけが効く。
    _QSS = (
        "#commandPanel { background: rgba(10,12,18,215);"
        " border: 1px solid #222a3a; }"
        "QFrame#cmdBox { background: rgba(20,24,34,220);"
        " border: 1px solid #33405c; border-radius: 4px; }"
        # 「変更」になっている枠。ここに入れておくと、切り替えのたびに
        # setStyleSheet を呼ばずに済む(set_editing を参照)。
        "QFrame#cmdBox[editing=\"1\"] { background: rgba(28,34,50,230);"
        " border: 1px solid #7aa2f7; border-radius: 4px; }"
        "#commandPanel QLabel { color: #cdd6f4; background: transparent; }"
        "#commandPanel QLabel#boxTitle { color: #8fa3c0; }"
        "#commandPanel QAbstractSpinBox { color: #ffffff; background: #10141d;"
        " border: 1px solid #2e3a50; border-radius: 3px; padding: 1px 3px;"
        " min-height: %(h)dpx; font-size: %(sp)dpx; }"
        "#commandPanel QPushButton { color: #cdd6f4; background: #232b3b;"
        " border: 1px solid #3a4763; border-radius: 3px;"
        " padding: %(bp)dpx 0px; min-height: %(h)dpx; font-size: %(bt)dpx; }"
        "#commandPanel QPushButton:hover { background: #2d3750; }"
        "#commandPanel QPushButton#undoBtn { min-height: %(uh)dpx;"
        " padding: 0px; font-size: %(ub)dpx; }"
        "#commandPanel QPushButton#cmdMark { font-size: %(mk)dpx;"
        " font-weight: bold; padding: 0px; }"
        "#commandPanel QPushButton#cmdMark:disabled { color: #4b5569;"
        " background: #1a2030; border-color: #2a3346; }")

    #: 縮めたときだけ足す。数字の欄の矢印は OS が原寸で描くので、拍子記号の
    #: ような狭い欄(48px)では 50% にすると矢印が欄を食い尽くし、**数字が
    #: 見えなくなる**(実機で確認)。矢印も倍率ぶん細くする。
    _QSS_ARROW = ("#commandPanel QAbstractSpinBox::up-button,"
                  "#commandPanel QAbstractSpinBox::down-button"
                  " { width: %(ar)dpx; }"
                  "#commandPanel QComboBox::drop-down { width: %(ar)dpx; }")

    @staticmethod
    def _button_pad(s):
        """ボタンの字の上下の余白。左右は 0(字は真ん中に出る)。

        以前は 2px 6px の決め打ちで、画面を縮めてもそこだけ原寸で残り、
        「追加」などの字が削れていた(利用者の報告 2026-12-20)。"""
        return 0 if s < 0.7 else int(round(2 * s))

    def _style_for(self, s):
        def px(v):
            return max(1, int(round(v * s)))
        # 矢印の幅は**原寸でも**決める。Windows 11 の既定の描き方は上下の
        # 矢印を横に並べて幅を取り(実測 44px)、72px の拍子記号の欄では
        # 99999 が「999」までしか見えなかった(利用者の報告 2026-12-02)。
        qss = self._QSS + self._QSS_ARROW
        qss = qss % {"h": px(24), "sp": px(14), "bt": px(13),
                     "ar": px(16), "mk": px(20), "bp": self._button_pad(s),
                     "uh": px(self.UNDO_H - 2), "ub": px(12)}
        # 字は FOT-Seurat Pro(利用者の System から。無ければ今まで)。
        try:
            from neotja.player.difficulty import ui_family
            fam = ui_family()
        except Exception:  # noqa: BLE001
            fam = ""
        if fam:
            qss = 'QWidget { font-family: "%s"; }\n' % fam + qss
        return qss

    def _capture_base(self):
        """原寸の寸法・余白・文字の大きさを覚える(ui_scale.UiScaler に任せる)。"""
        from neotja.ui_scale import UiScaler
        self._base_size = (self.width(), self.height())
        self._scaler = UiScaler(self)

    #: いま「!」を押せるか。変わっていないのに触らないための覚え。
    _marks_on = None

    def set_selection_enabled(self, on):
        """音符を選んでいるあいだだけ「!」を押せるようにする。

        変わっていなければ触らない。setEnabled はボタンを塗り直すので、
        このパネル(ゲーム画面に重ねてある)では1回ぶんの合成になる。"""
        on = bool(on)
        if on == self._marks_on:
            return
        self._marks_on = on
        for b in self._marks:
            b.setEnabled(on)

    def ui_scale(self):
        return self._ui_scale

    def set_ui_scale(self, s):
        """表示倍率ぶんパネルごと縮める/広げる(1.0 で原寸)。"""
        from neotja.ui_scale import px
        # 上限を 1.0 から 4.0 へ。全画面では中身ぜんぶを同じ倍率で拡大する
        # (利用者の指定 2026-10-05)。通常の窓の 100/75/50% は 1.0 以下。
        s = max(0.25, min(4.0, float(s)))
        if abs(s - self._ui_scale) < 1e-6:
            return
        self._ui_scale = s
        self.setStyleSheet(self._style_for(s))
        self._scaler.apply(s)
        # 分岐の枠は板ごとの CSS を持っているので、当て直す。
        self.set_branch(self._branch_level, self._has_branches)
        self.setFixedSize(px(self._base_size[0], s), px(self._base_size[1], s))

    # ------------------------------------------------------------------
    def _new_box(self, title):
        box = QFrame(self)
        box.setObjectName("cmdBox")
        box.setFixedSize(self.BOX_W, self.BOX_H)
        v = QVBoxLayout(box)
        v.setContentsMargins(7, 2, 7, 2)
        v.setSpacing(2)
        lab = QLabel(title)
        lab.setObjectName("boxTitle")
        f = lab.font()
        f.setPixelSize(12)
        lab.setFont(f)
        v.addWidget(lab)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        v.addLayout(row)
        return box, row

    #: 欄をいじってから実際に入れるまでの待ち(ms)。0 = 次の一巡で入れる
    #: (利用者の指定 2026-10-08「即時反映」)。信号の最中に譜面を書き換えると
    #: 欄の更新と競るので、呼び出しは1回ぶん遅らせる。
    #: 打ち込み途中の数字は setKeyboardTracking(False) のほうで止めてある。
    AUTO_DELAY_MS = 0

    def _box(self, kind, title, widgets, name, get_value, auto=False,
             mark="selection", button=None, btn_w=52):
        """[見出し / 値の欄… (+ 追加(変更))] の枠。

        その位置に同じ命令が居るときは editCommand(新しく足すのではなく、
        その行の値を書き換える)、居なければ placeCommand。

        auto=True の欄は**値をいじっただけで入る**(利用者の指定 2026-10-08)。
        カーソルに合わせて欄を書き換えるとき(set_values)は入れない —
        動かすたびに命令が増えてしまうため。

        button は「追加」ボタンを出すか。既定(None)は auto の裏返し。"""
        box, row = self._new_box(title)
        for wdg in widgets:
            row.addWidget(wdg)
        row.addStretch()

        def commit(_c=False, _k=kind, _n=name, _v=get_value, _sel=False):
            # 待っているあいだに set_values で欄が書き戻されることがあるので、
            # **いじった時点の値**を控えてあればそちらを使う。欄を読み直すと
            # 書き戻されたほうの値が入ってしまう。
            val = self._auto_pending.pop(_k, None)
            if val is None:
                val = _v()
            # 音符を選んでいるときの「追加」は、**選んだ全部に付ける**
            # (利用者の指定 2026-11-05)。欄をいじっただけ(auto)のほうは
            # 今までどおりカーソルの所だけ — 矢印を1つ押すたびに選んだ
            # ぶん全部が書き換わると、戻すのが大変なため。
            if _sel and self._marks_on:
                self.selectionCommand.emit(_n, val)
                return
            if _k in self._editing:
                self.editCommand.emit(_n, val)
            else:
                self.placeCommand.emit(_n, val)

        btn = None
        if button is None:
            button = not auto
        if auto:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(self.AUTO_DELAY_MS)
            timer.timeout.connect(commit)
            self._auto_timers[kind] = timer
            # 打ち込んでいる途中の数字では飛ばさない(Enter か欄を離れた
            # とき、矢印を押したときだけ valueChanged が来る)。
            for wdg in widgets:
                setter = getattr(wdg, "setKeyboardTracking", None)
                if setter is not None:
                    setter(False)
            for wdg in widgets:
                sig = getattr(wdg, "valueChanged", None)
                if sig is None:
                    continue
                sig.connect(lambda *_a, _k=kind, _t=timer, _v=get_value:
                            self._auto_changed(_k, _t, _v))
        if button:
            btn = QPushButton("追加")
            btn.setFixedWidth(btn_w)
            # 音符を選んでいれば選んだ全部へ。**スクロールだけ**
            # (利用者の指定 2026-11-05)。拍子は小節のものなので音符ごとには
            # 付けない。BPM もカーソルの所だけ(Enter で入れるのと同じ)。
            to_sel = name == "SCROLL"
            btn.setToolTip("カーソルの位置に置きます。"
                           + (chr(10) + "音符を選んでいるときは、"
                              "選んだ全部に付けます。" if to_sel else ""))
            btn.clicked.connect(lambda _c=False, _s=to_sel: commit(_sel=_s))
            row.addWidget(btn)
        # 「!」は欄ごとに役目が違う(利用者の指定 2026-10-31)。
        #   "selection" … この値を、選んだ音符すべてに付ける
        #   (関数)       … その中身を呼ぶ(ハイスピ変換など)
        #   None         … 「!」を出さない
        if mark == "selection":
            row.addWidget(self._mark_button(
                "この値を、選んだ音符すべてに付けます",
                lambda _n=name, _v=get_value:
                self.selectionCommand.emit(_n, _v())))
        elif callable(mark):
            row.addWidget(mark())
        self._boxes[kind] = (box, btn)
        return box

    def _sync_hs_bpm(self, *_a):
        """倍率(または BPM)が動いた → 見た目BPM を出し直す。

        こちらは**見せるだけ**なので、譜面へは何も書かない。"""
        if self._linking or self.sp_hs_bpm.hasFocus():
            return
        self._linking = True
        try:
            self._put(self.sp_hs_bpm, self.sp_bpm.value() * self._scroll_value())
        finally:
            self._linking = False

    def _on_hs_bpm_changed(self, *_a):
        """見た目BPMを倍率へ写す。配置はEnter・上下ボタンの操作で確定する。"""
        if self._linking or self._syncing:
            return
        base = self.sp_bpm.value()
        if not base:
            return
        want = max(self.sp_hs.minimum(), min(self.sp_hs.maximum(), self.sp_hs_bpm.value() / base))
        self._hs_exact = want
        self._linking = True
        try:
            self.sp_hs.setValue(want)
            self.sp_hs_bpm.setValue(base * want)
        finally:
            self._linking = False

    def _apply_scroll_step(self):
        signal = self.editCommand if "hs" in self._editing else self.placeCommand
        signal.emit("SCROLL", self._scroll_value())

    def _scroll_value(self):
        return self.sp_hs.value() if self._hs_exact is None else self._hs_exact

    def _on_hs_value_changed(self, *_args):
        if not self._linking and not self._syncing:
            self._hs_exact = None
        self._sync_hs_bpm()

    def _auto_changed(self, kind, timer, get_value):
        """値の欄が動いた。こちらから書き換えたぶん(_syncing)は無視する。"""
        if self._syncing:
            return
        self._auto_pending[kind] = get_value()
        timer.start()

    def _meter_mark(self):
        """拍子の「!」。選んだ音符それぞれに小節線が付くように拍子を
        変える(利用者の指定 2026-10-31)。"""
        return self._mark_button(
            "選んだ音符それぞれに小節線が付くように拍子を変えます",
            self.meterSplitRequested.emit)

    def _mark_button(self, tip, fn):
        """欄ごとの「!」。選んだ音符へまとめて効かせる
        (利用者の指定 2026-10-04)。音符を選んでいないあいだは押せない。"""
        b = QPushButton("！")
        b.setObjectName("cmdMark")
        b.setFixedWidth(self.MARK_W)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip(tip)
        b.setEnabled(False)
        b.clicked.connect(lambda _c=False, f=fn: f())
        self._marks.append(b)
        return b

    #: 系統 → (ボタンの文字, 選ばれているときの色)。色は TNDE-R のレーンの
    #: 地の色に合わせた(普通=灰、玄人=青緑、達人=紫)。先頭の「自動」は
    #: 本家と同じ動き(#BRANCHSTART の条件で区間ごとに決まる)。
    BRANCHES = (("auto", "自動", "#3f6b3f"), ("N", "普通", "#5b6470"),
                ("E", "玄人", "#2f6f86"), ("M", "達人", "#7d2a72"))

    def _branch_box(self):
        """[譜面分岐 / 普通・玄人・達人] の枠。

        分岐のある譜面でだけ押せる。押すとゲーム画面の表示と、**作譜モードの
        編集先**が、その系統に切り替わる(分岐は同じ時間の別案なので、どれを
        編集しているのかが分からないと打ち込めない)。

        「自動」は本家と同じ — #BRANCHSTART の条件で区間ごとに決まる
        (自動演奏なので精度は常に100%、連打は全部拾う)。普通/玄人/達人を
        選ぶと、条件を見ずにその系統だけを通して流す。"""
        box, row = self._new_box("譜面分岐")
        self._branch_title = box.findChild(QLabel, "boxTitle")
        row.setSpacing(4)
        # ボタンは2つだけ(利用者の指定 2026-10-01)。「自動」と、系統を選ぶ
        # プルダウン。4つ並べていたころは枠がいっぱいで、どれが効いているかも
        # 読みにくかった。
        self._branch_auto = QPushButton("自動")
        self._branch_auto.setFixedWidth(46)
        self._branch_auto.clicked.connect(
            lambda _c=False: self.selectBranch.emit("auto"))
        row.addWidget(self._branch_auto)
        self._branch_combo = QComboBox()
        for key, text, _col in self.BRANCHES:
            if key != "auto":
                self._branch_combo.addItem(text, key)
        self._branch_combo.setCurrentIndex(self._branch_combo.count() - 1)  # 達人
        self._branch_combo.activated.connect(self._on_branch_combo)
        row.addWidget(self._branch_combo, 1)
        self._branch_box_w = box
        self.set_branch(None, False)
        return box

    def _undo_box(self):
        """[← 戻す / 進む →] の枠(利用者の要望 2026-10-08)。

        キー(Ctrl+Z / Ctrl+Y)と同じものを目に見えるボタンでも。ゲーム画面の
        上に居るあいだはテキストのエディタが見えないので、押せる所が無いと
        1手戻すだけで下のパネルへ切り替える必要があった。

        置き場所は**譜面分岐の下に横長**(利用者の指定 2026-10-08)。見出しも
        枠も付けず、ほかのボタンより薄い**細長い**2つを並べるだけ — 高さは
        レーンの枠までの残りぶんしかないので、1px も惜しい。"""
        box = QFrame(self)
        box.setFixedSize(self.BOX_W, self.UNDO_H)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for attr, text, tip in (
                ("btn_undo", "← 戻す", "元に戻す (Ctrl+Z)"),
                ("btn_redo", "進む →", "やり直す (Ctrl+Y / Ctrl+Shift+Z)")):
            btn = QPushButton(text)
            btn.setObjectName("undoBtn")
            btn.setToolTip(tip)
            btn.setFixedHeight(self.UNDO_H)
            setattr(self, attr, btn)
            row.addWidget(btn, 1)
        self.btn_undo.clicked.connect(
            lambda _c=False: self.undoRequested.emit())
        self.btn_redo.clicked.connect(
            lambda _c=False: self.redoRequested.emit())
        self._undo_box_w = box
        return box

    def _on_branch_combo(self, _idx):
        key = self._branch_combo.currentData()
        if key:
            self.selectBranch.emit(key)

    def choose_branch(self, key):
        """系統を選ぶ(プルダウンを操作したのと同じ)。試験からも使う。"""
        if key == "auto":
            self._branch_auto.click()
            return
        i = self._branch_combo.findData(key)
        if i >= 0:
            self._branch_combo.setCurrentIndex(i)
            self._on_branch_combo(i)

    #: 選ばれている側だけ色を付ける。板ごとに当てるので、選び手は自分自身。
    _BRANCH_ON_CSS = ("QComboBox, QPushButton { color: #ffffff; background: %s;"
                      " border: 1px solid #cdd6f4; border-radius: 3px;"
                      " padding: %dpx 0px; min-height: %dpx; font-size: %dpx; }"
                      "QComboBox { padding-left: 3px; }")

    def _branch_css(self, color):
        """分岐の枠に当てる CSS。色が None なら「選ばれていない」。

        板ごとの CSS は板の QSS より強いので、倍率ぶんの大きさもここで
        入れ直さないと、縮めたときにここだけ原寸で残る。"""
        s = self._ui_scale

        def px(v):
            return max(1, int(round(v * s)))
        # 見出しの下に残る高さに収める(枠の線と余白を引いた中身の高さ)。
        pad = self._button_pad(s)
        h = max(1, px(26) - 2 * pad - 2)
        css = "QComboBox, QPushButton { min-height: %dpx; }" % h
        if color:
            css += self._BRANCH_ON_CSS % (color, pad, h, px(13))
        if s < 0.999:
            # プルダウンの▼は OS が原寸で描く。縮めると枠を食い尽くして
            # 文字が見えなくなるので、ここも細くする(実機で確認)。
            # 中身を自分で描いていない相手には ::drop-down だけ指定しても
            # 効かない(Qt は本体が素のままなら OS の描き方を通す)ので、
            # 色が付いていないときは本体の見た目もここで決める。
            if not color:
                css += ("QComboBox { color: #cdd6f4; background: #232b3b;"
                        " border: 1px solid #3a4763; border-radius: 3px;"
                        " padding: %dpx 3px; min-height: %dpx;"
                        " font-size: %dpx; }" % (pad, h, px(13)))
            css += ("QComboBox::drop-down { width: %dpx; border: 0; }"
                    "QComboBox::down-arrow { width: %dpx; height: %dpx; }"
                    % (px(16), px(10), px(7)))
        return css

    def set_branch(self, level, has_branches):
        """いまの系統を反映する。分岐の無い譜面では押せなくする。"""
        self._has_branches = bool(has_branches)
        keys = {k for k, _t, _c in self.BRANCHES}
        self._branch_level = level if level in keys else None
        cols = {k: c for k, _t, c in self.BRANCHES}
        on = bool(has_branches)
        self._branch_auto.setEnabled(on)
        self._branch_combo.setEnabled(on)
        auto_on = on and self._branch_level == "auto"
        self._branch_auto.setStyleSheet(
            self._branch_css(cols["auto"] if auto_on else None))
        if self._branch_level in ("N", "E", "M"):
            i = self._branch_combo.findData(self._branch_level)
            if i >= 0 and i != self._branch_combo.currentIndex():
                self._branch_combo.blockSignals(True)
                self._branch_combo.setCurrentIndex(i)
                self._branch_combo.blockSignals(False)
        combo_on = on and self._branch_level in ("N", "E", "M")
        self._branch_combo.setStyleSheet(self._branch_css(
            cols.get(self._branch_level, "#5b6470") if combo_on else None))
        if self._branch_title is not None:
            self._branch_title.setText("譜面分岐" if has_branches
                                       else "譜面分岐（この譜面には無い）")

    def _pair_box(self, title, a_text, b_text, on_a, on_b, kind=None):
        """[見出し / ボタン2つ (+ 「!」)] の枠(値が無い命令)。"""
        box, row = self._new_box(title)
        for text, fn in ((a_text, on_a), (b_text, on_b)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(btn)
        if kind is not None:
            mark = self._mark_button(
                "選んだ音符すべてに付けます(外すのもここから)", lambda: None)
            mark.clicked.disconnect()
            mark.clicked.connect(
                lambda _c=False, k=kind, b=mark: self.selectionRegion.emit(k, b))
            row.addWidget(mark)
        return box

    # ------------------------------------------------------------------
    def set_editing(self, kinds):
        """「変更」にする枠を決める(kinds は "bpm"/"hs"/"measure" の集まり)。

        その位置に同じ命令が置いてある枠だけ、ボタンが「変更」に変わり、枠の
        線が明るくなる。欄の値は set_values でその命令自身の値になっている。

        ボタンの無い欄があれば枠の線だけで示す。"""
        kinds = set(kinds or ())
        if kinds == self._editing:
            return
        self._editing = kinds
        for kind, (box, btn) in self._boxes.items():
            on = kind in kinds
            want = "1" if on else "0"
            # **変わった枠だけ触る。** 以前は毎回3枠ぜんぶに setStyleSheet を
            # 当て直していた。あれは QSS を読み直して枠と中の部品ぜんぶの
            # スタイルを作り直す(polish)ので高い。見た目は本体の QSS の
            # [editing="1"] に入れてあるので、印を変えてその枠だけ塗り直す
            # 合図を出せばよい(利用者の報告 2026-10-16「作譜モードを触って
            # るとfpsが30くらいまで落ちる」)。
            if box.property("editing") == want:
                continue
            if btn is not None:
                btn.setText("変更" if on else "追加")
            box.setProperty("editing", want)
            st = box.style()
            st.unpolish(box)
            st.polish(box)
            box.update()


    def set_values(self, bpm=None, scroll=None, measure=None):
        """カーソルの位置で効いている値へ欄を合わせる。

        触っている欄(フォーカスがある欄)は書き換えない。
        **ここで書き換えたぶんは譜面へ入れない**(_syncing)。カーソルを
        動かすたびに命令が増えてしまうため。"""
        self._syncing = True
        try:
            if bpm is not None and not self.sp_bpm.hasFocus():
                self._put(self.sp_bpm, float(bpm))
            if scroll is not None and not self.sp_hs.hasFocus() and not self.sp_hs_bpm.hasFocus():
                self._hs_exact = float(scroll)
                self._put(self.sp_hs, float(scroll))
                self._sync_hs_bpm()
            if measure:
                mt = parse_meter(measure)
                if mt is None:
                    return
                n, d = (float(x) for x in mt)
                if not self.sp_num.hasFocus():
                    self._put(self.sp_num, n)
                if not self.sp_den.hasFocus():
                    self._put(self.sp_den, d)
        finally:
            self._syncing = False

    @staticmethod
    def _put(spin, value):
        """値が変わるときだけ入れる。

        **同じ値でも setValue は欄を塗り直す。** このパネルはゲーム画面
        (QOpenGLWidget)の上に重ねてあるので、ほんの少しでも塗り直すと窓
        ぜんたいの合成が走り、1回 10ms 掛かる。カーソルを動かすたびに
        4つの欄へ入れ直していたため、同じ小節の中を動いているだけでも
        毎回その 10ms を払っていた(利用者の報告 2026-10-16
        「作譜モードを触ってるとfpsが30くらいまで落ちる」)。

        見比べるのは**欄に出ている桁**で。表示が同じなら入れ直す意味は無い
        (0.1 刻みの欄に 1.2000000000000002 が来ても塗り直さない)。"""
        try:
            if round(spin.value(), 9) == round(float(value), 9):
                return
            dec = spin.decimals() if hasattr(spin, "decimals") else 0
            if round(spin.value(), dec) == round(float(value), dec):
                return
        except (TypeError, ValueError):
            pass
        spin.setValue(value)
