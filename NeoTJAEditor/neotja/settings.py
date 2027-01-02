import copy
import json
import os
import sys
from pathlib import Path

_SETTINGS_KEYS = (
    "run_config", "custom_shortcuts", "theme", "font_family", "font_size",
    "resize_ext", "resize_wrap_16", "resize_wrap_12", "roll_speed",
    "preview_volume", "last_project_folder", "check_updates_on_startup", "auto_save_enabled",
    "hit_sound_don_path", "hit_sound_ka_path", "hit_sound_use_custom",
    "sfx_volume", "audio_backend",
    "master_volume", "audio_output_device",
    "wireless_offset_enabled", "wireless_offset_ms",
    "waveform_stereo", "se_text_enabled", "note_input_sound",
    "recent_files", "window_geometry", "popout_geometry", "splitter_state_v15", "preview_max_fps",
    "gpu_render", "gpu_vsync", "gpu_screen_window", "preview_strobe_snap", "preview_sim_fps",
    "preview_show_fps", "preview_modes_legacy", "command_panel_follow",
    "play_reflect_edits",
    "chart_edit_tail_measure", "chart_edit_wave_gain",
    "chart_edit_move_basis", "strobe_note_edit",
    "collab_name",
    "preview_bottom_mode",
    "peepo_edit_redraw_fps",
    "preview_zoom", "preview_speed", "waveform_window",
    "player_select_bgm", "player_select_bgm_volume",
    # NeoTJAPlayer の演奏モード(実験的機能)。default_settings() と両方に要る。
    "player_play_mode",
    # DAW モードの鍵(実験的機能。環境設定「DAW（実験的）」で開ける)。
    "daw_unlocked",
    # 同居 Player(v15.5〜)の選曲: 最近開いた楽曲・保存済み楽曲(元ファイルへの
    # 参照)・登録フォルダ。default_settings() と両方に要る。
    "player_recent", "player_saved", "player_folders", "player_dan_folders", "player_dan_plates",
    "player_sort",
    # 難易度選択: 譜面ごとのジャケット・背景(表示用)と、表示の ON/OFF。
    "player_chart_art", "player_show_jacket", "player_show_bg", "player_show_lyric",
    "player_wasapi_exclusive", "player_clear_voice", "player_window_mode", "player_dan_to_end",
    "player_keys", "editor_keys", "player_request_auto", "player_request_band",
    # オート演奏・FPS表示・インプットラグ・全体OFFSET。既定を変えるときは
    # play_options.py と difficulty.py の既定もそろえる。
    "player_auto", "player_show_fps", "player_input_lag", "player_global_offset",
    # 演奏オプション(player/play_options.py)。
    "player_opt_speed", "player_opt_doron", "player_opt_abekobe", "player_opt_random",
    # 連続再生の板(手動/自動・待ち・録画の仕方・画質)。default_settings() と
    # 両方に要る(片方だけだと再起動で戻る)。
    "player_playlist_auto", "player_playlist_wait",
    "player_playlist_rec_mode", "player_playlist_rec_quality",
    # 動画書き出しの保存先。ここに書き忘れていたため default_settings() には
    # あるのに load_settings() が読み戻さず、環境設定で指定した保存先が再起動の
    # たびに空へ戻っていた。
    "record_output_dir", "record_last_dir",
    # 録画の音量。"auto"(大きい曲を下げる)か "keep"(そのまま)。
    "record_loudness",
    # クリア演出を始める位置("bar" / "note")と、クリアボイスを鳴らすか
    # (再生と録画で共通)。
    "record_end_effect_anchor",
    "clear_voice_enabled",
    # プラグイン(neotja/plugins.py): 有効/無効・確かめた中身の指紋・各自の設定。
    "plugins",
    # 録画の背景の「既定にする」で覚えた見た目(絵の道は入れない)。
    # 一覧と default_settings() の**両方**に要る — 片方だけだと
    # 次の起動で読み戻せない(上の record_output_dir が実際にそうなっていた)。
    "rec_bg_default",
    # 録画の背景そのもの(絵の道・開始位置・暗さ・ジャケット…)。録画の窓と
    # Player のまとめ録画が書き込んでいたのに、ここに無かったので再起動の
    # たびに読み戻されず、毎回「背景なし」から選び直しになっていた
    # (2026-11-13 に見つけた)。default_settings() と両方に要る。
    "rec_bg_path", "rec_bg_offset", "rec_bg_dim", "rec_bg_lane",
    "rec_bg_fade_in", "rec_bg_fade_out", "rec_bg_fade_target",
    "rec_bg_art", "rec_bg_art_pct", "rec_bg_art_pad",
    "rec_bg_art_x", "rec_bg_art_y", "rec_bg_art_edge", "rec_bg_art_edge_color",
    "rec_bg_wave", "rec_bg_wave_pct", "rec_bg_wave_color", "rec_bg_wave_alpha",
    "rec_bg_motion", "rec_bg_show_dancers", "rec_bg_show_mob",
    # ジャケットの位置の決まりの印。"lower_center" なら rec_bg_art_x / y は
    # 「ゲーム画面の下背景の真ん中が 0、1080p の画素」(2026-11-14 から)。
    # 違えば古い決まり("center" = 画面の真ん中が 0、無し = 左上が 0)の
    # 値なので、読むときに一度だけ既定 (0, 0) へ戻す(_migrate_art_pos)。
    # default_settings() と両方に要る。
    "rec_bg_art_pos",
    # 録画の背景の窓で「この画面をPNGで保存」した場所(次に開く場所)。
    # これも default_settings() と両方に要る。
    "rec_bg_png_dir",
    # 利用者が用意した TNDE の System フォルダ。ここと default_settings() の
    # 両方に書くこと(片方だけだと再起動のたびに空へ戻る。上の
    # record_output_dir が実際にそうなっていた)。
    "system_dir",
    # System が見つからないときに起動時の案内を出すか。これも
    # default_settings() と両方に要る — ここに書き忘れると「次回から
    # 表示しない」を押しても再起動で戻り、案内が永遠に出続ける。
    "warn_missing_system",
    # ネームプレート。これも default_settings() と両方に要る。
    "nameplate_name", "nameplate_title", "nameplate_title_type",
    "nameplate_title_image", "nameplate_dan", "nameplate_dan_type",
    "nameplate_dan_text_color", "arrange_ref",
    "nameplate_title_dx", "nameplate_title_dy", "nameplate_title_size",
    "nameplate_name_dx", "nameplate_name_dy", "nameplate_name_size",
    "nameplate_dan_dx", "nameplate_dan_dy", "nameplate_dan_size",
    "nameplate_title_image_dx", "nameplate_title_image_dy",
    "nameplate_title_image_dw", "nameplate_title_image_dh",
    # 保存したネームプレートの一覧と、選んでいる番号(neotja/nameplate_profiles.py)。
    # これも default_settings() と両方に要る — 片方だけだと再起動で一覧が消える。
    "nameplate_profiles", "nameplate_profile_index",
    # 新規作成の窓の「BPM自動入力」「OFFSET自動入力」。default_settings() と
    # 両方に要る(片方だけだと次の起動で覚えた選択が戻ってしまう)。
    "new_project_auto_bpm", "new_project_auto_offset",
    # Discord の「プレイ中」表示。default_settings() と両方に要る。
    "discord_presence", "discord_show_editing",
)


def default_settings() -> dict:
    return {
        "run_config": {
            "F1": {"name": "NeoTJAPlayer", "path": ""},
            **{k: {"name": f"シミュレータ{k}", "path": ""} for k in ("F2", "F3")},
        },
        "custom_shortcuts": {str(i): "" for i in range(10)},
        # 動画書き出しの保存先。ユーザーが環境設定で決める既定で、書き出しても
        # 勝手には変わらない(空 = 前回使った場所 / TJA と同じフォルダ)。
        "record_output_dir": "",
        "record_loudness": "auto",
        # 曲の終わりの演出を始める位置。"bar" = 最終小節の後 / "note" = 最終ノーツの後。
        "record_end_effect_anchor": "bar",
        # 再生中のクリアボイス(曲の終わりの演出の声)を鳴らすか。
        "clear_voice_enabled": True,
        "plugins": {},
        # 録画の背景の既定(「既定にする」で入る)。空なら覚えていない。
        "rec_bg_default": {},
        # 録画の背景。値の形(整数か小数か)は録画の窓が書き込む形に合わせる —
        # _coerce は既定の型へ寄せるので、ここが違うと読み戻しで丸まる。
        # 暗さ(dim)と地の濃さ(lane)は % の整数、ほかは recorder.RecordBackground
        # の既定と同じ数字。
        "rec_bg_path": "",
        "rec_bg_offset": 0.0,
        "rec_bg_dim": 0,
        "rec_bg_lane": 100,
        "rec_bg_fade_in": 0.0,
        "rec_bg_fade_out": 0.0,
        "rec_bg_fade_target": "all",
        "rec_bg_art": "",
        "rec_bg_art_pct": 30.0,
        "rec_bg_art_pad": 24,
        # 下背景の真ん中が 0・1080p の画素(recorder.ART_POS_DEFAULT と同じ
        # 数字。ここは recorder を読まない)。
        "rec_bg_art_x": ART_POS_DEFAULT[0],
        "rec_bg_art_y": ART_POS_DEFAULT[1],
        "rec_bg_art_pos": ART_POS_MARK,
        "rec_bg_art_edge": 6,
        "rec_bg_art_edge_color": "#ffffff",
        "rec_bg_wave": False,
        "rec_bg_wave_pct": 15.0,
        "rec_bg_wave_color": "#ffb300",
        "rec_bg_wave_alpha": 70,
        "rec_bg_motion": "keep",
        "rec_bg_show_dancers": False,
        "rec_bg_show_mob": False,
        # 録画の背景の窓で PNG を最後に置いたフォルダ。空なら覚えていない。
        "rec_bg_png_dir": "",
        # 動画書き出しで最後に実際に使った場所。録画のたびに書き換わる履歴で、
        # 上の record_output_dir(ユーザーの指定)とは別に持つ。一緒にしていた
        # ころは、環境設定で保存先を決めても一度別の場所へ書き出すだけで
        # 上書きされ、二度と戻らなかった。
        "record_last_dir": "",
        # 利用者が用意した TNDE の System フォルダ。絵・音・フォントはすべて
        # ここから取り出してキャッシュへ展開する(neotja/skin_cache.py)。
        # 空 = 未指定で、そのときは exe の隣だけを見る(デスクトップ配下などの
        # 自動探索はやめた — 理由は skin_cache.find_system_dir の説明)。
        # 見つからなくても起動はする。案内を出したうえで、素材を使わない
        # 「内蔵スキン」(描画側の自前の絵と合成打音)で動く。
        "system_dir": "",
        # System が見つからないときに、起動時の案内を出すか。案内の
        # 「次回から表示しない」で False になる。素材を置くつもりが無い人に
        # 毎回同じダイアログを見せても読まれないだけなので、逃げ道を用意した。
        # 環境設定「エディタ・ツール」タブの素材の枠から戻せる。
        "warn_missing_system": True,
        # --- ネームプレート(ゲーム画面の左下のネームプレート) ---
        # 中身はここが正。
        "nameplate_name": "どんちゃん",
        "nameplate_title": "NeoTJAPlayer",
        # 称号バーの色。NAMEPLATE_TITLE_TYPES の値。
        "nameplate_title_type": 2,
        # 称号バーを丸ごと差し替える絵。空 = 使わない。帯も文字も焼き込んだ
        # 1枚として貼るので、指定すると上の色と文字は出ない。
        "nameplate_title_image": "",
        # 称号の背景画像の置き方。帯の枠からのずらし(右, 下)と、
        # 幅・高さに足す量。絵の縦横比が枠と違うときに詰めるためのもの。
        "nameplate_title_image_dx": 0,
        "nameplate_title_image_dy": 0,
        "nameplate_title_image_dw": 0,
        "nameplate_title_image_dh": 0,
        # 段位。空 = 段位を出さない。NAMEPLATE_DAN_NAMES から選ぶ。
        "nameplate_dan": "",
        # 段位の背景。NAMEPLATE_DAN_TYPES の値。
        "nameplate_dan_type": 2,
        # 段位の文字色。NAMEPLATE_DAN_TEXT_COLORS の値。
        "nameplate_dan_text_color": "gold",
        # 文字の位置と大きさ。位置は配置の既定からのずらし量(右, 下)で、
        # 0 なら既定のまま。大きさは px そのもの。既定値は
        # game_screen.NAMEPLATE_LAYOUTS["tnde"] の *_size と揃えてある。
        "nameplate_title_dx": 0,
        "nameplate_title_dy": 0,
        "nameplate_title_size": 10,
        "nameplate_name_dx": 0,
        "nameplate_name_dy": 0,
        "nameplate_name_size": 15,
        "nameplate_dan_dx": 0,
        "nameplate_dan_dy": 0,
        "nameplate_dan_size": 15,
        # 保存したネームプレートの一覧。1枚は {"label": 名前, 上の nameplate_* の値}。
        # 上の平らなキーが「いま使っている1枚」で、ゲーム画面はそちらだけを
        # 読む。こちらは切り替え用の控え。空なら読み込みのときに、いまの
        # ネームプレートから1枚作る(nameplate_profiles.ensure_profiles)。
        "nameplate_profiles": [],
        # 環境設定の「保存したネームプレート」で選んでいる番号。
        "nameplate_profile_index": 0,
        # 実験的機能: アレンジ譜面(表=本家 / 裏=アレンジ を重ねて見る)。
        "arrange_ref": False,
        # 実験的機能: 作譜モードで、ストロボの中の音符を直接置く・動かす。
        "strobe_note_edit": False,
        # 実験的機能: NeoTJAPlayer の演奏モード(自分で叩いて判定する)。
        # オンにするとコース選択のあとに「再生／演奏」を選ぶ画面が出る。
        "player_play_mode": False,
        "daw_unlocked": False,
        "theme": "dark",
        "font_family": "Consolas",
        "font_size": 12,
        "resize_ext": False,
        "resize_wrap_16": 16,
        "resize_wrap_12": 24,
        "roll_speed": 45,
        "preview_volume": 0.8,
        "last_project_folder": "",
        # 新規作成の窓で、音源の解析結果を BPM / OFFSET の欄へ自動で入れるか
        # (利用者の指定 2026-11-13)。既定はどちらも入れる。
        "new_project_auto_bpm": True,
        "new_project_auto_offset": True,
        # Discord に「NeoTJAEditor をプレイ中」と出すか、その下に「作譜中」と
        # 出すか(利用者の指定 2026-11-15。どちらも既定オン)。曲名は設定に
        # 関わらず送らない(neotja/discord_presence.py)。
        "discord_presence": True,
        "discord_show_editing": True,
        "check_updates_on_startup": True,
        "auto_save_enabled": False,
        "hit_sound_don_path": "",
        "hit_sound_ka_path": "",
        # 上の2つ(自分で選んだ WAV)を使うか。既定は使わない = System の
        # TNDE-R/Sounds/Taiko の dong.ogg / ka.ogg が鳴る。
        "hit_sound_use_custom": False,
        # 効果音(打音/メトロノーム共通)の音量。ミキサー経路の SE 音量スライダー。
        "sfx_volume": 0.9,
        # 再生バックエンド: "mixer"(既定, sounddevice の単一ミキサー)/"qt"(旧
        # QMediaPlayer+QSoundEffect 三点セットを強制)。切替 UI は無く settings.json
        # のみ。"mixer" でもストリームが開けなければ自動的に "qt" 相当へ退避する。
        "audio_backend": "mixer",
        # マスターボリューム(0.0〜1.0)。preview_volume(曲)/sfx_volume(打音・
        # メトロノーム)は「マスターに対する比率」で、実際に出る音量は
        # マスター × 比率 になる。プレビュー窓の音量行の一番左のスライダー。
        "master_volume": 1.0,
        # 音声出力デバイス。空文字 = OS の既定デバイス。指定するときは
        # sounddevice のデバイス「名前」を入れる(番号は再起動や機器の抜き差しで
        # 変わるため)。名前が見つからなければ黙って既定へ落ちる。環境設定
        # ダイアログ「音声」タブで選ぶ。ミキサー経路でのみ有効。
        "audio_output_device": "",
        # ワイヤレス調整(出力遅延の補正)。Bluetooth イヤホン等で音が遅れて
        # 届くぶんを打ち消すための、曲・打音・メトロノームすべてに一律で効く
        # オフセット。既存の BPM 依存の打音レイテンシ補正とは別物で、そちらに
        # 加算される。正の値 = 出力がその ms だけ遅れているとみなす。
        "wireless_offset_enabled": False,
        "wireless_offset_ms": 0.0,
        # 波形表示: True = L/R を上下2段で個別表示、False = 合成(モノラル)1段。
        "waveform_stereo": True,
        # 打音表記(ド/ドン/コ/カ/カッ)をゲーム風プレビューのレーン下段に
        # 表示するか。PeepoDrumKit の自動判定を移植したもの(neotja/se_text.py)。
        # 環境設定ダイアログ「エディタ・ツール」タブのチェックボックスで変更。
        "se_text_enabled": True,
        # エディタでノーツ文字(1〜9)を打鍵した瞬間にドン/カツ音を鳴らすか。
        # 譜面本体(#START〜#END内)でのみ発音し、ヘッダ/コメント/コース外や
        # ペースト操作では鳴らない。環境設定ダイアログ「エディタ・ツール」
        # タブのチェックボックスで変更。
        "note_input_sound": True,
        # 譜面プレビューの最大再描画fps(CPU負荷の上限)。20〜1000。
        # 既定は 1000 — GPU 描画で実際に出るのが 366fps 程度なので、この値なら
        # 頭打ちにかからない。数字で持たせてあるのは、非力な機械で下げられる
        # ようにするため(60 など)。
        # 0 は「無制限」として扱う(12.1.4 の既定。古い設定ファイル向け)。
        # (120 以下のときは、パネルのリフレッシュレートの2倍と比べて小さい
        #  ほうを採る。ソフト描画のちらつき/カクつき対策。)
        "preview_max_fps": 1000,
        # ゲーム画面を GPU(OpenGL)で塗る。既定 True。
        # 実測(GTX 970 / 1280x720 / 音符216): 1コマの塗りが 2.77ms -> 1.37ms、
        # 実 fps 277 -> 427。絵は CPU 版と一致する。
        # **効くのは等倍(表示 100%)の画面だけ。** 縮小表示と録画は
        # QWidget.render() で別の描き先へ描く経路で、OpenGL 版はそれが
        # できない(絵が壊れる)ため、そちらは CPU のまま。
        # 古い環境や描画がおかしい環境では false にすると元の塗り方に戻る。
        "gpu_render": True,
        # GPU 描画のとき、モニタの走査に合わせて待つか。既定 False。
        # True にするとパネルのリフレッシュレートちょうどに揃い、絵が横に
        # 裂ける現象(ティアリング)が出ない。代わりに **描き終わってから次の
        # 走査まで UI が止まる** — 120Hz なら 1コマ 8.3ms 刻みになり、
        # 実測では無関係なタイマーの間隔まで 5.2ms -> 8.3ms(最大 20ms)へ
        # 伸びた。入力と音のタイミングに響きうるので既定は切ってある。
        # 絵が横に裂ける現象(ティアリング)が気になるときだけ入れること。
        # 譜面プレビューの塗り直しはもともとタイマーで刻んでおり、垂直同期に
        # 頼っていない(preview_max_fps 参照)。
        # gpu_render が False のときは関係ない。
        "gpu_vsync": False,
        # GPU 描画のとき、ゲーム画面を **OS 側の窓** として持つか。既定 False。
        # 下のペイン(作譜・音声波形)はゲーム画面と同じ面の中へ描いていて
        # (game_screen.attach_pane)、塗り直しの綱引きはそれで消えている。
        # 別の窓にすると、ペインのウィジェットを画面へ重ねられなくなる
        # (native な窓は兄弟より前に出るので、下に沈んで押せない)ため、
        # ペインは下部パネルに残り、上下とも少し遅くなる。
        #   ペインを中へ(既定)  上下とも 304fps
        #   別の窓             レーン 233fps / ペイン 280回per秒
        # 画面だけを出すモード(通常再生・軽量)では別の窓のほうが速いので、
        # そこを重く見るなら true にする。gpu_render が False なら関係ない。
        "gpu_screen_window": False,
        # ストロボ(1小節がちょうど1フレームの区間)を、その刻みで見せるか。
        # 既定 True。ストロボは「1小節 = シミュレータの1フレーム」で作る絵で、
        # その刻みで見たときだけ狙いどおりに止まって見える(区間の中身は
        # 音符なしで、絵を作っているのは小節線そのもの)。プレビューは 400fps
        # 前後で回っているので、そのままだと1つの刻みを3〜4回に割って見る
        # ことになり、判定枠のあたりで小節線が暴れる。
        # True にすると、**小節がとても短い区間でだけ**描く時刻をその小節の
        # 頭へ丸めて、120fps のシミュレータと同じ絵にする。音と再生位置は
        # そのまま(chart_preview_widget.STROBE_MEASURE_MAX_SEC に実測値)。
        "preview_strobe_snap": True,
        # ギミック区間(小節がとても短い所)を「何fps のシミュレータで見た絵」に
        # するか。60 か 120(既定 120)。それ以外(昔の MAX = 0 など)は 120 と
        # して読む。どちらでも描く時刻は TNDE と同じくミリ秒の整数で読む
        # (chart_preview_widget._view_time。利用者の指定 2026-11-15)。
        #
        # ここが効くのは、見る側の fps で**見え方そのものが変わる**から。
        # 実測(LAMIA (Laur Remix) の 53刻み/秒の区間): 60fps では差の 6.7Hz で
        # ゆっくり逆走して見え、120fps では 2.25 コマに1刻みで乱れて見える。
        # プレイヤーの画面でどう出るかを確かめるには、その環境と同じ刻みで
        # 見る必要がある。(preview_strobe_snap は 2026-11-15 から見ていない。
        # MAX を無くしたので、いつも入り。)
        "preview_sim_fps": 120,
        # 譜面プレビュー左上に実測fpsを小さく表示する(描画が本当に出ているか
        # 確認するための目安)。既定True。気になる場合はfalseで消せる。
        "preview_show_fps": True,
        # 譜面プレビュー下部パネルの最後に使っていたモード(Tab / モード切替
        # ボタン)。番号ではなくモード名で持つ — モードの並びが変わっても
        # (preview_modes_legacy)、番号で覚えていると別のモードが開くため。
        # 既定は「作譜」(利用者の指定 2026-10-04)。以前のモードへ戻している
        # ときは作譜が無いので、起動時に素直に「通常再生」へ落ちる。
        # 低スペック機は「軽量」を選んでおくと次回もその状態で開く。
        "preview_bottom_mode": "作譜",
        # 再生画面の表示倍率(%)。100/75/50/25 を循環する。
        # 小さい画面で 720px の絵が入りきらないとき用。
        "preview_zoom": 100,
        # 再生速度の倍率。0.25 / 0.50 / 0.75 / 1.00 の 4 段階だけを取り、
        # 等倍より速い再生は無い。旧版で 1.50 や 2.00 が保存されていても、
        # 読み込み時に chart_preview_widget.snap_speed() が段階へ丸める。
        "preview_speed": 1.00,
        # 音声波形モードで一度に見せる秒数(表示幅)。Alt/Ctrl+ホイールで
        # 1〜60秒のあいだを変えられ、変えた値がそのまま次回の既定になる。
        # 表示倍率(preview_zoom)やモードと同じ「触ったら覚える」扱い。
        # 音声波形・作譜の表示幅(秒)。6 ÷ 1.25^5(preview_dock.WAVEFORM_WINDOW_DEFAULT)。
        "waveform_window": 6.0 / (1.25 ** 5),
        # NeoTJAPlayer の選曲画面で、譜面を開いていないあいだ BGM を流すか。
        # 音源は System の TNDE-R/Sounds/BGM/SongSelect.ogg。
        "player_select_bgm": True,
        # 選曲画面の BGM の音量比率(0.0〜1.0)。曲の音量(preview_volume)に
        # 掛けて使う。待っているあいだ流すものなので、曲より控えめが既定。
        "player_select_bgm_volume": 0.6,
        # 最近開いた/保存したファイルのパス(新しい順、最大10件)。
        "recent_files": [],
        # 同居 Player の選曲。player_recent は [{"path", "title", "opened"}]
        # 新しい順、player_saved は [{"path", "title"}](参照だけ。外しても
        # 元の TJA は消さない)、player_folders は
        # [{"simulator", "path"}](古い文字列だけの項目は「その他」として読む)。
        "player_recent": [],
        "player_saved": [],
        "player_folders": [],
        # 段位道場だけで探すフォルダ(道の文字列)。player_folders の中も探す。
        "player_dan_folders": [],
        # 段位の演奏画面に出すパネルの画像 {段位の名前: 道}。
        "player_dan_plates": {},
        # 選曲の並べ方。mode は登録フォルダ・保存済み、recent_mode は最近開いた
        # 楽曲。reverse はその並べ方の素直な向きの逆か。
        "player_sort": {"mode": "name", "recent_mode": "recent", "reverse": False},
        # 譜面ごとのジャケット・背景。{path_key: {"path", "jacket", "background"}}。
        # いまは Player の表示用だけ(録画の rec_bg_* とは別。関係は未定)。
        "player_chart_art": {},
        # 難易度選択の設定パネルの切り替え。
        "player_show_jacket": True,
        "player_show_bg": True,
        "player_show_lyric": True,
        # Player のあいだ、WASAPI 排他モードで鳴らす(遅れが小さい。ほかの
        # アプリの音は止まる)。
        "player_wasapi_exclusive": False,
        # 段位: 途中の曲で条件を落としても、最後の曲まで演奏する。
        "player_dan_to_end": False,
        # 太鼓の4か所(左カッ・左ドン・右ドン・右カッ)のキー。既定は D・F・J・K。
        "player_keys": [[68], [70], [74], [75]],
        # Editor の作譜・再生のキー(editor_keys.BASE と同じ)。
        "editor_keys": {"don": [70, 74], "ka": [68, 75], "roll": [82, 85],
                        "balloon": [69, 73], "flip": [87], "size": [81],
                        "range": [16777217], "delete": [16777223],
                        "play": [32], "prev": [16777234], "next": [16777236],
                        "first": [16777232], "last": [16777233], "gogo": [71], "barline": [83],
                        "faster": [67], "slower": [90], "lyric": [76]},
        # 配信リクエスト: 成績を閉じたら次の曲へ進む。
        "player_request_auto": True,
        # 配信リクエストの曲を演奏しているあいだ、下に曲の帯を出すか。
        "player_request_band": True,
        "player_auto": True,
        "player_show_fps": False,
        "player_input_lag": 0,
        "player_global_offset": 0,
        # Player のクリアボイス。Editor の「クリアボイス」(clear_voice_enabled)とは別。
        "player_clear_voice": True,
        # 演奏オプション: はやさ(HS に掛ける)・ドロン・あべこべ・ランダム(0=なし)。
        "player_opt_speed": 1.0,
        "player_opt_doron": False,
        "player_opt_abekobe": False,
        "player_opt_random": 0,
        # Player を窓のまま出す。False なら Player のあいだ枠の無い全画面。
        "player_window_mode": False,
        # 連続再生の板で最後に選んだもの。rec_quality が None なら録画の既定。
        "player_playlist_auto": False,
        "player_playlist_wait": 10,
        "player_playlist_rec_mode": "both",
        "player_playlist_rec_quality": None,
        # ウィンドウのサイズ・位置とサイドバー分割比を次回起動へ引き継ぐための
        # base64 文字列(QMainWindow.saveGeometry / QSplitter.saveState)。空文字
        # なら既定サイズで開く。
        "window_geometry": "",
        # 切り離したプレビューの窓の位置と大きさ(preview_popout)。
        "popout_geometry": "",
        # 左の TJA と右の再生画面の境目の位置。
        "splitter_state_v15": "",
        # 実験的機能: 譜面プレビュー下部パネルの「作譜」モード(波形の上に
        # グリッドとカーソルを出し、キーで音符を直接置ける)を出すかどうか。
        # 既定はオフ。環境設定ダイアログ「実験的機能」タブのチェックボックスで
        # 変更でき、反映はアプリの再起動後(preview_dock.py がここを見て
        # 「作譜」ページを最初から作るかどうかを決めるため)。
        # 再生ウィンドウのモードの並び。既定(False)は 13.0.0 からの
        #   通常再生 / 軽量 / 同時再生 / 作譜
        # True にすると 12.x までの
        #   通常再生 / 軽量 / 音声波形 / 情報
        # に戻る(実験的機能)。※反映にはアプリの再起動が要る。
        "preview_modes_legacy": False,
        # 作譜モードの命令パネルの数値を、カーソル(再生位置)で効いている値へ
        # 合わせ続けるか。既定はオン。オフにすると、自分で入れた数字が
        # 動かないまま残る(利用者の指定 2026-10-03)。
        "command_panel_follow": True,
        # 再生を始める前に、直前の編集をレーンへ反映するか。既定はオン。
        # 重い譜面では反映を待つぶん再生の始まりが少し遅れるので、
        # 切れるようにしてある(利用者の承認 2026-11-14)。
        # 既定は入(利用者 2026-12-21)。1音の編集は速い道(edit_fast)で数 ms で
        # 反映できるようになったため。切っていた頃のキー play_flush_before_play
        # (2026-11-14「操作性が悪い」で既定を切にした)と play_flush_edits は読まない。
        "play_reflect_edits": True,
        # 作譜で譜面を書いたあと、末尾に空の小節を1つ用意しておくか。
        # 既定はオン。打つ場所が見えていないと続きを書き始められない
        # (利用者の指定 2026-10-04)。
        "chart_edit_tail_measure": True,
        # 作譜ペインの波形の縦の倍率(1.0 = 既定の見え方 = 素の 3倍。
        # 0.25〜8.0)。
        # 右クリック →「波形の高さ」で変える。音が小さい曲だと
        # アタックが見えない、という報告への対応(2026-10-08)。
        "chart_edit_wave_gain": 1.0,
        # 選んだ音符を動かすときの基準(note_edit.MOVE_BASES)。
        "chart_edit_move_basis": "grid",
        # 合作モードで相手に見せる名前。ルームを作る/入るときに
        # 入れたものを覚えておき、次から初期値にする。
        "collab_name": "",
        # 作譜モードで、再生中にペインを塗り直す回数の上限。
        #   -1 … おまかせ(既定)。ゲーム画面が別の窓(gpu_screen_window)なら
        #        上限なし、同じ窓に組み込まれているなら 60。
        #    0 … レーンのフレームごとに塗る
        #  5〜240 … その回数まで
        # ゲーム画面と同じ窓で1枚に組み立てられていると、ここを1回塗るたびに
        # 窓ぜんたいの組み直しが走り、レーンの fps がそのぶん落ちる
        # (chart_edit_widget.REDRAW_FPS_DEFAULT に実測値の表がある)。
        # 別の窓にしてあればその綱引きが無いので、上限なしでレーン 196fps・
        # ペイン 212回/秒 と、上も下も一番良くなる。
        "peepo_edit_redraw_fps": -1,
    }


def _primary_settings_path() -> Path:
    # Resolve next to the frozen exe (PyInstaller) or the project root when
    # running from source, instead of the original's bare-relative-path
    # (process-cwd-dependent) behavior.
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent.parent
    return base / "settings.json"


def _fallback_settings_path() -> Path:
    """exe の隣へ書けなかったときの退避先。%LOCALAPPDATA%\\NeoTJAEditor\\。

    素材キャッシュ(skin_cache.cache_dir())と同じ親を使う — 利用者から見て
    「このアプリの持ち物」が1か所にまとまるほうが、消したいときに分かりやすい。"""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local)
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "NeoTJAEditor" / "settings.json"


def crash_log_path() -> Path:
    """落ちた理由を書き残す先。%LOCALAPPDATA%\\NeoTJAEditor\\crash.log。

    設定や素材キャッシュと同じ親に置く — 利用者から見て「このアプリの
    持ち物」が1か所にまとまるほうが、送ってもらうときに案内しやすい。
    exe の隣にしないのは、Program Files 配下だと書けないため(そこで
    書けないと、いちばん記録が欲しい環境で何も残らないことになる)。"""
    return _fallback_settings_path().parent / "crash.log"


def settings_path() -> Path:
    """設定ファイルの在りか。ふだんは exe の隣。

    **なぜ退避先があるのか**
    exe を Program Files 配下へ入れられていると、その隣には書けない。以前は
    save_settings() が例外を握りつぶして黙って何もしなかったので、起動時に
    System フォルダを選び直しても保存されず、**次の起動でまた同じダイアログ**
    という抜け出せない状態になっていた。

    「保存できませんでした」と伝えるだけにする案もあったが、利用者にできる
    ことが「アプリを別の場所へ入れ直す」しかなく、逃げ道になっていない。
    そこで書ける場所へ退避する方を採った。

    退避先が一度できたら、以降は読み書きともそちらを見る。両方あるときに
    exe の隣を優先すると、書き込みは退避先・読み込みは隣という食い違いが
    起きて、保存したはずの設定が戻らなくなる。"""
    fallback = _fallback_settings_path()
    if fallback.exists():
        return fallback
    return _primary_settings_path()


#: NamePlate.png を置いてもらうフォルダ。settings.json と同じ場所に作る。
#: TNDE のスキンによっては System に NamePlate.png が入っていないので、
#: 利用者が自分で用意できる道を用意しておく。ここにあるものを優先し、
#: 無ければ素材キャッシュ(System から展開したもの)を見る。
NAMEPLATE_DIR_NAME = "NamePlate"
def nameplate_dir() -> Path:
    """NamePlate.png を置いてもらうフォルダ。無ければ作る。

    作れなくても(読み取り専用の場所へ入れられている等)例外は投げない。
    素材が無いだけで演奏はできる。"""
    d = settings_path().parent / NAMEPLATE_DIR_NAME
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return d


def user_nameplate_path() -> Path:
    """利用者が用意した NamePlate.png。存在するとは限らない。"""
    return nameplate_dir() / "NamePlate.png"


#: 称号バーの見た目。値は NamePlate_Parts.png の何番目の帯かで、
#: game_screen.NAMEPLATE_PART_TITLES の並びと同じ。
NAMEPLATE_TITLE_TYPES = (("木", 0), ("金", 1), ("紫", 2))
#: 段位の背景。0 は素材では銀色だが、見た目どおり「白」と呼ぶ。
NAMEPLATE_DAN_TYPES = (("白", 0), ("金", 1), ("虹", 2))
#: 段位の選択肢。空 = 段位を出さない。
NAMEPLATE_DAN_NAMES = (
    "", "五級", "四級", "三級", "二級", "一級",
    "初段", "二段", "三段", "四段", "五段",
    "六段", "七段", "八段", "九段", "十段",
    "玄人", "名人", "超人", "達人",
)
#: 段位の文字色。
NAMEPLATE_DAN_TEXT_COLORS = (("白", "white"), ("金", "gold"))


def _coerce(default, loaded):
    """設定値を default の型に合わせて安全に取り込む。JSON は正しくパースでき
    ても型がずれている(手編集で font_size が "12"、run_config の F2 が文字列
    等)ことがあり、そのまま採用すると起動時に QFont(str,str) や
    run_config[k]['name'] で TypeError になってウィンドウ表示前に落ちる。
    変換できない値は default にフォールバックする。"""
    if isinstance(default, bool):
        return loaded if isinstance(loaded, bool) else default
    if isinstance(default, int):
        if isinstance(loaded, bool):
            return default
        try:
            return int(loaded)
        except (TypeError, ValueError):
            return default
    if isinstance(default, float):
        if isinstance(loaded, bool):
            return default
        try:
            return float(loaded)
        except (TypeError, ValueError):
            return default
    if isinstance(default, str):
        return loaded if isinstance(loaded, str) else default
    if isinstance(default, dict):
        if not isinstance(loaded, dict):
            return default
        # default の各キーは型を検証しつつ取り込み、既知キーの構造(run_config
        # の各エントリが name/path を持つ dict であること等)を保証する。未知の
        # 追加キーはそのまま通す。
        merged = dict(default)
        for k, v in loaded.items():
            merged[k] = _coerce(default[k], v) if k in default else v
        return merged
    if isinstance(default, list):
        return loaded if isinstance(loaded, list) else default
    return loaded


#: いまファイルに載っていると思っている値。save_settings が「自分が変えた
#: のか、よそが変えたのか」を見分けるのに使う(_merge_for_save 参照)。
#: 最初の load_settings で1回だけ取り、以降は save_settings が更新する。
#: **2回目以降の load_settings では取り直さない** — 譜面プレビューは値を1つ
#: 読むだけのために毎コマ load_settings() を呼ぶので、そのたびに取り直すと
#: 「よそが変えた」の判定材料が消えてしまう。
_BASELINE = None

#: ジャケットの位置の既定(recorder.ART_POS_DEFAULT と同じ。変えるときは両方)。
#: (0, 0) = ゲーム画面の下背景(レーンより下)の真ん中。
ART_POS_DEFAULT = (0, 0)
#: いまの位置の決まりの印(rec_bg_art_pos)。決まりを変えたらここも変える。
ART_POS_MARK = "lower_center"


def _migrate_art_pos(data: dict, loaded: dict) -> None:
    """ジャケットの位置を今の決まり(下背景の真ん中が 0)へ移す。印が今の
    ものでないときだけ、一度だけ。

    古い値は原点が違う(印なし = 左上が 0、"center" = 画面の真ん中が 0)
    ので、今の決まりで読むと利用者が置いた場所にならない。換算は書き出しの
    大きさで変わるので正しく直せず、**既定 (0, 0) へ戻す**(利用者の指定
    2026-11-14「下側の背景の所の真ん中を0,0にしたい」— そこが新しい既定)。
    「既定にする」で覚えた見た目(rec_bg_default)の中の位置も同じく戻す。"""
    if loaded.get("rec_bg_art_pos") == ART_POS_MARK:
        return
    dx, dy = ART_POS_DEFAULT
    data["rec_bg_art_x"] = dx
    data["rec_bg_art_y"] = dy
    saved = data.get("rec_bg_default")
    if isinstance(saved, dict) and ("art_x" in saved or "art_y" in saved):
        saved = dict(saved)            # 控え(_BASELINE)と同じ物を触らない
        saved["art_x"] = dx
        saved["art_y"] = dy
        data["rec_bg_default"] = saved
    data["rec_bg_art_pos"] = ART_POS_MARK


def load_settings() -> dict:
    global _BASELINE
    data = default_settings()
    path = settings_path()
    loaded = None
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                for key in _SETTINGS_KEYS:
                    if key in loaded:
                        data[key] = _coerce(data[key], loaded[key])
        except Exception:
            pass
    if _BASELINE is None:
        # **深いコピー。** run_config と custom_shortcuts は入れ子の辞書で、
        # 浅いコピーだと控えと本体が同じ物を指す。F2 のパスを入れると控えも
        # 一緒に変わり、_merge_for_save が「自分では変えていない」と見て
        # ファイル側(古い空のパス)を書き戻していた(利用者の報告 2026-11-05
        # 「一回保存して戻ると消える」)。
        _BASELINE = copy.deepcopy(data)
    # 位置の移し替えは**控えを取ったあと**。控えがファイルと同じ古い値の
    # ままなら、保存のとき _merge_for_save が「自分で変えた」と見て新しい
    # 値を書く。先に移すと「よそが変えた」と見てファイルの古い値へ戻して
    # しまい、印だけが付いて位置が古いまま残る。
    if isinstance(loaded, dict):
        _migrate_art_pos(data, loaded)
    # ネームプレートの一覧も控えを取ったあとで整える(理由は上と同じ)。この機能より
    # 前の設定には一覧が無いので、いまのネームプレートを1枚目として取っておく。
    try:
        from neotja import nameplate_profiles
        nameplate_profiles.ensure_profiles(data)
    except Exception:  # noqa: BLE001
        pass   # 一覧が作れなくても、いま使っているネームプレートは平らなキーで残る
    return data


def _merge_for_save(config_data: dict) -> dict:
    """書き込む中身を作る。**よそが変えた値を巻き添えで戻さない。**

    Editor と Player は同じファイルを共有していて、Editor は音量を動かす
    たびに自分の辞書を丸ごと書く。読み直さないので、その間に Player が
    変えた値(出力デバイスなど)は Editor の古い値で上書きされて消えていた。
    実際に audio_output_device が空へ戻り、音が内蔵スピーカーから出る、
    という報告につながっている。

    そこで3つを突き合わせる:
      いま渡された値 / 最後にファイルへ載せたと思っている値(_BASELINE) /
      たったいまファイルに載っている値
    **自分は変えていない(渡された値 = BASELINE)のに、ファイル側が違う**
    ものだけ、ファイル側を採る。それ以外は渡された値をそのまま使う
    (消したい・変えたいという意思なので尊重する)。
    """
    merged = dict(config_data)
    base = _BASELINE
    if not base:
        return merged
    disk = {}
    try:
        path = settings_path()
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                disk = loaded
    except Exception:  # noqa: BLE001
        return merged
    for key in _SETTINGS_KEYS:
        if key not in disk or key not in base:
            continue
        if key in merged and merged[key] != base[key]:
            continue                      # 自分で変えた。こちらを優先
        if disk[key] != base[key]:
            merged[key] = _coerce(base[key], disk[key])   # よそが変えた
    return merged


def _write_settings(path: Path, config_data: dict) -> bool:
    """1か所へ書く。一時ファイルに書いてから置き換えるので、書き込みの途中で
    失敗しても settings.json が空や壊れた状態にはならない(そうなると次回起動で
    設定が全部初期値へ戻ってしまう)。保存は音量スライダー等からも頻繁に
    呼ばれるぶん、当たる機会も多い。"""
    tmp = None
    try:
        import tempfile
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".neotja_cfg_", suffix=".tmp",
                                   dir=str(path.parent))
        os.close(fd)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        tmp = None
        return True
    except Exception:  # noqa: BLE001 — 呼び出し側へは戻り値で伝える。
        return False
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def save_settings(config_data: dict) -> bool:
    """設定を保存する。書けたかどうかを返す。

    ふだんの置き場(exe の隣)へ書けなかったときは %LOCALAPPDATA% 側へ退避する
    — 理由は settings_path() の説明のとおり。退避が起きたあとは
    settings_path() もそちらを返すので、読み書きが食い違うことはない。

    戻り値を見ない呼び出しがほとんどだが(音量を動かすたびに知らせても
    仕方がない)、起動時の System フォルダの選び直しのように「保存できないと
    利用者が同じところで足止めされる」場面だけは確かめている。"""
    global _BASELINE
    merged = _merge_for_save(config_data)
    # **呼び出し側の辞書にも書き戻す。** ここでローカル名を差し替えるだけだと、
    # Editor のメモリ上は古い値のまま残る。次の保存では「BASELINE と違う =
    # 自分で変えた」と誤判定して堂々と上書きしてしまい、音量スライダーを
    # 2回動かしただけで元の症状に戻る(実際そうなっていた)。
    try:
        config_data.update(merged)
    except Exception:  # noqa: BLE001
        pass
    config_data = merged
    ok = _write_settings(settings_path(), config_data)
    if not ok:
        fallback = _fallback_settings_path()
        if fallback == settings_path():
            return False  # 退避先そのものが書けなかった。もう行き先が無い。
        ok = _write_settings(fallback, config_data)
    if ok:
        # 書けたぶんが「いまファイルに載っている値」になる。
        _BASELINE = copy.deepcopy(config_data)
    return ok


def notes_png_path() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent.parent
    return base / "notes.png"


def icon_path(player: bool = False) -> Path:
    """窓に付けるアイコン。Editor は E、Player は P。

    見分けが付かないと、並んで開いているときにどちらの窓か分からない
    (どちらも同じ青い丸だった)。

    frozen では **exe の隣ではなく _MEIPASS** を見る。datas に入れた
    ファイルはそこへ展開されるので、exe の隣を見ても見つからず、
    setWindowIcon が黙って飛ばされていた。"""
    name = "app_icon_player.ico" if player else "app_icon.ico"
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", None) or Path(sys.executable).parent)
    else:
        base = Path(__file__).resolve().parent.parent
    return base / name


def skin_dir() -> Path:
    """素材(音符・背景・打音・フォント)を読むフォルダ。

    中身は TNDE の素材そのもので再配布できないため、アプリには一切同梱せず、
    **利用者が用意した System フォルダから起動時に取り出したキャッシュ**を
    ここで返す(展開は neotja/skin_cache.py、実体は
    %LOCALAPPDATA%\\NeoTJAEditor\\skin_cache)。中の並びは以前 exe の隣に
    置いてもらっていた skin/ とまったく同じなので、これを読む側
    (game_screen.py / chart_preview_widget.py / chara.py)は何も変わらない。

    ファイルが欠けていても描画側は自前の本家風の絵と合成音へ落ちるので、
    1枚足りないだけで落ちることはない。"""
    from neotja import skin_cache
    return skin_cache.cache_dir()


def skin_notes_path() -> Path:
    """プレビューが使う音符の絵(Notes.png)。画像書き出しが読む素の
    `notes.png` とは別物で、大文字小文字を区別しない Windows でぶつからない
    ようキャッシュ側に置いてある。"""
    return skin_dir() / "Notes.png"


def _first_existing(directory: Path, names) -> str:
    for n in names:
        p = directory / n
        if p.exists():
            return str(p)
    return ""


def skin_sound_paths():
    """キャッシュから取れる打音 (don, ka) のパス。無ければ ("", "")。

    System の ogg をデコードしたものが入る想定だが、ffmpeg が使えない等で
    展開できていないこともあるので、存在しない場合は空を返して呼び出し側の
    合成音へ落とす。名前は数通り許す(以前 exe の隣に置いてもらっていた
    skin/ の流儀をそのまま残してある)。"""
    d = skin_dir()
    don = _first_existing(d, ("don.wav", "dong.wav", "Don.wav", "Dong.wav"))
    ka = _first_existing(d, ("ka.wav", "katsu.wav", "Ka.wav", "Katsu.wav"))
    return don, ka


#: System の打音の置き場所。番号は TNDE-R/Sounds/Taiko/NeiroList.txt の
#: 並びで、0 が先頭(既定の音色「太鼓」)。
SYSTEM_HIT_SOUND_DIR = "TNDE-R/Sounds/Taiko"
SYSTEM_HIT_SOUND_SET = "0"


def system_hit_sound_paths(cfg=None):
    """System の中の打音 (dong, ka)。見つからなければ ("", "")。

    TNDE-R/Sounds/Taiko/<音色>/dong.ogg・ka.ogg。ogg のまま返す — 読む側
    (mixer_engine._load_sfx_or_none)が ffmpeg でデコードして読む。"""
    try:
        from neotja import skin_cache
        sysdir, _s, _u = skin_cache.find_system_dir(cfg or {})
    except Exception:  # noqa: BLE001
        return "", ""
    if not sysdir:
        return "", ""
    base = os.path.join(str(sysdir), *SYSTEM_HIT_SOUND_DIR.split("/"),
                        SYSTEM_HIT_SOUND_SET)
    don = os.path.join(base, "dong.ogg")
    ka = os.path.join(base, "ka.ogg")
    if os.path.exists(don) and os.path.exists(ka):
        return don, ka
    return "", ""


def effective_hit_sound_paths(cfg):
    """実際に鳴らす打音 (don, ka)。選ぶ順は:

      1. 環境設定で「自分で選んだ WAV を使う」(hit_sound_use_custom)がオンで、
         指定の WAV が両方とも実在する → それ
      2. System(TNDE-R/Sounds/Taiko の dong.ogg / ka.ogg をキャッシュへ
         デコードしたもの)→ **既定はこれ**
      3. どちらも無い → ("", "") = 内蔵の音(assets/hit)

    打音は System から取る(利用者の指定)。以前は太鼓さん次郎のインストール
    先を自動で探して設定に書いており、System の音があってもそちらが鳴って
    いた。自動で探すのはやめ、設定に残っている指定のファイルも「自分で
    選んだ WAV を使う」がオンのときにしか使わない。

    再生と動画書き出しはここで足並みを揃える必要がある。設定だけを見ると、
    音がキャッシュ由来のときに録画だけ合成音になってしまい、編集中に
    聞こえている音と違うものが書き出される。"""
    cfg = cfg or {}
    cfg_don = cfg.get("hit_sound_don_path", "") or ""
    cfg_ka = cfg.get("hit_sound_ka_path", "") or ""
    have_cfg = bool(cfg_don and cfg_ka and os.path.exists(cfg_don) and os.path.exists(cfg_ka))
    if cfg.get("hit_sound_use_custom", False) and have_cfg:
        return cfg_don, cfg_ka
    skin_don, skin_ka = skin_sound_paths()
    if skin_don and skin_ka:
        return skin_don, skin_ka
    # 展開キャッシュに wav が無くても、System の ogg を直に指す。
    # System をスキンとして読んでいるなら、打音だけ別に用意する必要は無い
    # (利用者の指摘 2026-10-02)。読む側は ogg も扱える。
    return system_hit_sound_paths(cfg)
