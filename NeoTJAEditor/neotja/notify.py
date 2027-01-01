"""Windows の通知(右下に出るもの)を1つ出す。

ほかの作業をしているあいだに録画が終わったことを知らせる。専用の部品は足さず、
通知領域の印(QSystemTrayIcon)を出しているあいだだけ借りて、しばらくしたら消す。
押すと窓を前に出す。
"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

HOLD_MS = 12000
_live = []


def show(window, title, text):
    """通知を出す。window は押したときに前へ出す窓。出せたら True。"""
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return False
    icon = window.windowIcon() if window is not None else QApplication.windowIcon()
    if icon.isNull():
        icon = QApplication.windowIcon()
    tray = QSystemTrayIcon(icon, window)
    _live.append(tray)

    def front():
        if window is not None:
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()
        gone()

    def gone():
        if tray in _live:
            _live.remove(tray)
            tray.hide()
            tray.deleteLater()
    tray.messageClicked.connect(front)
    tray.activated.connect(lambda *_a: front())
    tray.show()
    tray.showMessage(title, text, icon, HOLD_MS)
    QTimer.singleShot(HOLD_MS, tray, gone)
    return True


def tell_if_away(window, title, text):
    """窓を見ていないときだけ知らせる(通知と、タスクバーの点滅)。"""
    if window is None or (window.isActiveWindow() and not window.isMinimized()):
        return False
    QApplication.alert(window)
    return show(window, title, text)
