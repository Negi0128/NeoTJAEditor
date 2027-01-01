"""Qt が用意しているボタン(OK / Cancel / Yes / No …)を日本語にする。

確認の窓(QMessageBox)と QDialogButtonBox の標準ボタンは、翻訳を渡さないと
英語のまま出る。窓ごとに setText して回ると漏れるので、ここで1度に差し替える。"""

from PySide6.QtCore import QTranslator

WORDS = {
    "OK": "OK", "Cancel": "キャンセル", "Close": "閉じる", "Yes": "はい",
    "Yes to All": "すべてはい", "No": "いいえ", "No to All": "すべていいえ",
    "Save": "保存", "Save All": "すべて保存", "Discard": "保存しない",
    "Don't Save": "保存しない", "Open": "開く", "Apply": "適用",
    "Reset": "リセット", "Help": "ヘルプ", "Retry": "再試行",
    "Ignore": "無視", "Abort": "中止", "Restore Defaults": "既定に戻す",
    "Show Details...": "詳細を表示...", "Hide Details...": "詳細を隠す...",
}
#: 入力欄と本文の右クリックメニュー。後ろに「\tCtrl+Z」のようなキーが付く。
EDIT_WORDS = {
    "Undo": "元に戻す", "Redo": "やり直す", "Cut": "切り取り", "Copy": "コピー",
    "Paste": "貼り付け", "Delete": "削除", "Select All": "すべて選択",
    "Copy Link Location": "リンクの場所をコピー",
}
_EDIT_CONTEXTS = ("QWidgetTextControl", "QLineEdit", "QAbstractSpinBox")
_CONTEXTS = ("QPlatformTheme", "QDialogButtonBox", "QMessageBox", "QProgressDialog")


class JaButtons(QTranslator):
    def isEmpty(self):
        return False

    def translate(self, context, source, disambiguation=None, n=-1):
        if context in _CONTEXTS and source:
            return WORDS.get(source.replace("&", ""))
        if context in _EDIT_CONTEXTS and source:
            return EDIT_WORDS.get(source.replace("&", ""))
        # 訳が無いときは None。空の文字を返すと「空の文字に訳した」ことになり、
        # Ctrl の字やメニューの名前が消える。
        return None


def install(app):
    """アプリに入れる。何度呼んでも1つだけ。"""
    if getattr(app, "_neotja_ja_buttons", None) is None:
        app._neotja_ja_buttons = JaButtons(app)
        app.installTranslator(app._neotja_ja_buttons)
