"""プラグイン設定(メニュー「設定 → プラグイン設定...」)。

入っているプラグインを並べ、有効/無効・追加(zip)・削除・読み直しをする。
初めて有効にするとき(と中身が変わったあと)は、中身がアプリと同じ権限で
動くことを伝えて確かめる(neotja/plugins.py の説明を参照)。
"""

import shutil

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QTextEdit, QVBoxLayout,
)

from neotja import plugins as plugins_mod


class PluginDialog(QDialog):
    def __init__(self, main_window, manager):
        super().__init__(main_window)
        self.setWindowTitle("プラグイン設定")
        self.resize(640, 440)
        self._mw = main_window
        self._mgr = manager

        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(220)
        self.list.currentRowChanged.connect(self._show_detail)
        self.list.itemChanged.connect(self._on_item_changed)
        body.addWidget(self.list, 2)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        body.addWidget(self.detail, 3)
        lay.addLayout(body, 1)

        row = QHBoxLayout()
        b_add = QPushButton("追加(zip)...")
        b_add.clicked.connect(self._add_zip)
        b_del = QPushButton("削除")
        b_del.clicked.connect(self._delete)
        b_reload = QPushButton("読み直す")
        b_reload.clicked.connect(self._reload)
        self.b_settings = QPushButton("設定...")
        self.b_settings.clicked.connect(self._open_settings)
        b_folder = QPushButton("フォルダを開く")
        b_folder.clicked.connect(lambda: plugins_mod.open_folder(self._mgr.base()))
        for b in (self.b_settings, b_add, b_del, b_reload, b_folder):
            b.setAutoDefault(False)
            row.addWidget(b)
        row.addStretch(1)
        b_close = QPushButton("閉じる")
        b_close.clicked.connect(self.accept)
        row.addWidget(b_close)
        lay.addLayout(row)

        self._filling = False
        self._fill()

    # ------------------------------------------------------------------
    def _fill(self, select_id=None):
        self._filling = True
        self.list.clear()
        for info in self._mgr.plugins:
            it = QListWidgetItem(info.name + (f"  {info.version}" if info.version else ""))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if self._mgr.is_enabled(info) else Qt.Unchecked)
            it.setData(Qt.UserRole, info.id)
            if info.error:
                it.setForeground(Qt.red)
            self.list.addItem(it)
        self._filling = False
        row = 0
        if select_id is not None:
            for i, info in enumerate(self._mgr.plugins):
                if info.id == select_id:
                    row = i
        if self.list.count():
            self.list.setCurrentRow(row)
        else:
            self.detail.setPlainText(
                "プラグインはまだ入っていません。\n\n"
                "「追加(zip)...」で入れるか、「フォルダを開く」で開いた場所へ\n"
                "プラグインのフォルダを置いて「読み直す」を押してください。")

    def _info_at(self, row):
        if 0 <= row < len(self._mgr.plugins):
            return self._mgr.plugins[row]
        return None

    def _show_detail(self, row):
        info = self._info_at(row)
        self.b_settings.setEnabled(bool(
            info is not None and info.api is not None
            and info.api._settings_factory is not None))
        if info is None:
            return
        lines = [info.name]
        if info.version:
            lines.append(f"版: {info.version}")
        if info.author:
            lines.append(f"作者: {info.author}")
        lines.append(f"場所: {info.path}")
        if info.description:
            lines += ["", info.description]
        if info.loaded:
            lines += ["", "正常に動作中"]
        if info.error:
            lines += ["", "エラー:", info.error]
        self.detail.setPlainText("\n".join(lines))

    def _on_item_changed(self, item):
        if self._filling:
            return
        info = next((p for p in self._mgr.plugins if p.id == item.data(Qt.UserRole)), None)
        if info is None:
            return
        on = item.checkState() == Qt.Checked
        if on:
            if info.error and not info.manifest:
                self._fill(info.id)
                return
            trust = None
            if self._mgr.needs_consent(info):
                text = (f"「{info.name}」を有効にしますか？\n\n"
                        f"作者: {info.author or '(書かれていません)'}\n\n"
                        "プラグインはこのアプリと同じ権限で動くプログラムです。"
                        "ファイルの読み書きなども自由にできます。"
                        "信用できる人のものだけ有効にしてください。")
                if QMessageBox.question(self, "プラグイン設定", text) != QMessageBox.Yes:
                    self._fill(info.id)
                    return
                trust = plugins_mod.fingerprint(info.path)
            self._mgr.set_enabled(info, True, trust)
        else:
            self._mgr.set_enabled(info, False)
        self._mgr.load_all()
        self._fill(info.id)

    def _open_settings(self):
        info = self._info_at(self.list.currentRow())
        if info is not None:
            self._mgr.open_settings_page(info, self)
            self._show_detail(self.list.currentRow())

    def _add_zip(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "プラグインの zip を選ぶ", "", "プラグイン (*.zip)")
        if not path:
            return
        try:
            dest = plugins_mod.install_zip(path, self._mgr.base())
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "プラグイン設定", f"入れられませんでした。\n\n{e}")
            return
        self._mgr.load_all()
        self._fill(dest.name)

    def _delete(self):
        info = self._info_at(self.list.currentRow())
        if info is None:
            return
        if QMessageBox.question(
                self, "プラグイン設定",
                f"「{info.name}」を削除しますか？\nフォルダごと消えます。") != QMessageBox.Yes:
            return
        self._mgr.set_enabled(info, False)
        self._mgr.unload_all()
        shutil.rmtree(info.path, ignore_errors=True)
        self._mgr.load_all()
        self._fill()

    def _reload(self):
        cur = self._info_at(self.list.currentRow())
        self._mgr.load_all()
        self._fill(cur.id if cur else None)
