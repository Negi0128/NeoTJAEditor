"""お手本: 選んだ範囲のドン/カッを入れ替える。

プラグインは setup(neo) を1つ書けば動く。neo でできることは
neotja/plugins.py の PluginAPI を参照。
"""

SWAP = str.maketrans("1234", "2143")


def swap_lines(text):
    out = []
    for line in text.split("\n"):
        s = line.lstrip()
        body = line.split("//")[0]
        if s.startswith("#") or (":" in body and not s[:1].isdigit()):
            out.append(line)            # 命令とヘッダはそのまま
        else:
            out.append(line.translate(SWAP))
    return "\n".join(out)


def setup(neo):
    def run():
        text = neo.get_selection()
        if text is None:
            neo.message("入れ替える範囲を選んでください。")
            return
        neo.replace_selection(swap_lines(text))

    neo.add_command("ドン/カッ入れ替え", run)
