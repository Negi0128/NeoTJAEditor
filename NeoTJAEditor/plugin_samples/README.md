# NeoTJAEditor プラグインの作り方

1つのプラグインは1つのフォルダです。zip にして配ります。

```
my_plugin/
  plugin.json   名前・作者など
  main.py       入口。setup(neo) を書く
```

## plugin.json

| キー | 中身 |
|---|---|
| id | 英数字と `_` `-` だけ。ほかのプラグインと被らない名前 |
| name | 表示する名前 |
| version | 版(自由な文字) |
| author | 作者 |
| description | 説明 |
| api | 対応する API の版。今は `1` |

## main.py

```python
def setup(neo):
    neo.add_command("メニューに出る名前", 押したときの関数)

def teardown(neo):   # 任意。止めるときに呼ばれる
    pass
```

## neo でできること(API 1)

| 書き方 | すること |
|---|---|
| `neo.add_command(名前, 関数, shortcut=None)` | メニュー「プラグイン」に項目を足す |
| `neo.get_text()` / `neo.set_text(文字)` | 譜面の文字全部を読む / 置き換える |
| `neo.get_selection()` | 選んでいる文字(無ければ None) |
| `neo.replace_selection(文字)` | 選んでいる所を置き換える |
| `neo.cursor_line()` | カーソルのある行(0 始まり) |
| `neo.selection_lines()` | 選んでいる範囲の (最初の行, 最後の行)(無ければ None) |
| `neo.message(文字)` / `neo.ask(文字)` | お知らせ / はい・いいえ |
| `neo.status(文字)` | 窓の下の行に短く出す |
| `neo.add_overlay(描く関数)` | 再生画面に絵を重ねる(下の例)。録画の動画にも入る |
| `neo.refresh_screen()` | 止まっている再生画面を描き直す |
| `neo.add_exporter(名前, 拡張子, 関数)` | ファイル → プラグインで書き出す に形式を足す。関数(text) は str か bytes を返す |
| `neo.chart_data()` | カーソルのあるコースの解析結果(dict)。無ければ None |
| `neo.on(出来事, 関数)` | 出来事を待つ(下の表) |
| `neo.add_panel(題, QWidget)` | 自分の窓を足す。メニュー「プラグイン」で出し入れ |
| `neo.set_settings_page(作る関数)` | プラグイン設定の「設定...」に出す画面。作る関数(parent) は QWidget を返す |
| `neo.settings` / `neo.save_settings()` | このプラグイン専用の設定(dict) |
| `neo.plugin_dir` | このプラグインのフォルダ |
| `neo.app_version` / `neo.api_version` | Neo の版 / API の版 |
| `neo.main_window` | アプリの中身(大きな改造用。版が変わると壊れることがある) |

書き換えはどれも「元に戻す」1回で戻ります。

### 出来事(neo.on)

| 出来事 | 関数が受け取るもの | |
|---|---|---|
| `file_opened` | `path` | 譜面を開いた |
| `before_save` | `path` | 保存する前。`False` を返すと保存を取りやめる |
| `after_save` | `path` | 保存した |
| `play_started` / `play_stopped` | `seconds` | 再生を始めた / 止めた(音源の秒) |
| `before_export` | `path` | 動画を書き出す前。`False` で取りやめる |
| `chart_updated` | `data` | 譜面が変わってプレビューを組み直した(解析結果の dict) |

```python
def setup(neo):
    neo.on("after_save", lambda path: neo.status(f"保存しました: {path}"))
```
窓(入力欄など)が要るときは PySide6 をそのまま使って作れます。

## お手本

`detarame/`(でたらめプラグイン)は、指定した小節を 16分の 1・2・0 でたらめ譜面に
作り直します。小節番号を聞く窓・譜面の読み方・書き換え・設定の使い方の例です。

### 再生画面に重ねる(neo.add_overlay)

描く関数は毎コマ `(painter, 秒)` で呼ばれます。painter は QPainter、座標は
1280x720 のまま。秒は譜面の時刻です。重い処理は避けてください(毎コマ呼ばれます)。
エラーを出した描く関数は自動で外れます。

```python
from PySide6.QtGui import QColor

def setup(neo):
    def draw(p, t):
        p.setPen(QColor("#ffe14d"))
        p.drawText(1100, 700, f"{t:.2f}")
    neo.add_overlay(draw)
```

### 書き出しの形式を足す(neo.add_exporter)

```python
def setup(neo):
    neo.add_exporter("音符の数", "txt",
                     lambda text: str(sum(c in "1234" for c in text)))
```

## 入れ方

設定 → プラグイン設定... →「追加(zip)...」。初めて有効にするときに確認が出ます。
中身を書き換えると、もう一度確認が出ます(書き換えた本人も同じ)。
「フォルダを開く」で開いた場所で直接作り、「読み直す」で試すこともできます。

## 気をつけること

プラグインはアプリと同じ権限で動きます。信用できる人のものだけ入れてください。
