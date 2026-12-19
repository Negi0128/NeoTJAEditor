"""命令を消した跡の行つなぎと、右クリック「音符の行を整理」(2026-12-19)。"""
import unittest
from fractions import Fraction

from neotja import note_edit as edit
from neotja.measure_math import wraps_from_config
from neotja.tja_tidy import same_sound, tidy_rows


def chart(body):
    return 'BPM:120\nCOURSE:oni\n#START\n%s\n#END\n' % body


def body_of(text):
    return text.split('#START\n', 1)[1].split('\n#END', 1)[0]


def bounds(text):
    lines = text.splitlines()
    return lines.index('#START') + 1, lines.index('#END') + 1


def delete(body, names, wraps=(16, 24)):
    text = chart(body)
    rng = bounds(text)
    items = [{'kind': 'cmd', 'name': n, 'pos': (p.numerator, p.denominator)}
             for p, n, _v in edit.command_items(text, edit.course_body_span(text, rng))
             if n in names]
    return body_of(edit.run_op(text, rng, {'kind': 'delete_items', 'items': items,
                                           'wraps': wraps})['text'])


class DeleteJoinTests(unittest.TestCase):
    def test_joins_only_where_the_command_was(self):
        self.assertEqual(
            delete('10\n#SCROLL 2\n20\n#BPMCHANGE 160\n30\n#SCROLL 3\n40,\n0,', ['SCROLL']),
            '1020\n#BPMCHANGE 160\n3040,\n0,')

    def test_all_deletable_commands(self):
        for cmd in ('SCROLL 2', 'BPMCHANGE 90', 'LYRIC a', 'GOGOSTART', 'GOGOEND',
                    'BARLINEOFF', 'BARLINEON'):
            self.assertEqual(delete('10\n#%s\n20,' % cmd, [cmd.split()[0]]), '1020,')

    def test_wrap_position_is_kept(self):
        row = '1000100010001000'
        self.assertEqual(delete(row + '\n#SCROLL 2\n' + row + ',', ['SCROLL']),
                         row + '\n' + row + ',')

    def test_setting_decides_the_width(self):
        a, b = '1' + '0' * 11, '2' + '0' * 11
        src = '%s\n#SCROLL 2\n%s\n#SCROLL 3\n%s\n#SCROLL 4\n%s,' % (a, b, a, b)
        self.assertEqual(delete(src, ['SCROLL']), '%s\n%s,' % (a + b, a + b))
        self.assertEqual(delete(src, ['SCROLL'], (16, 12)),
                         '\n'.join((a, b, a, b)) + ',')
        self.assertEqual(delete(src, ['SCROLL'], (0, 0)), a + b + a + b + ',')

    def test_own_wraps_win_over_the_setting(self):
        r = '100000000000'
        src = '%s\n%s\n#SCROLL 2\n%s\n%s,' % (r, r, r, r)
        self.assertEqual(delete(src, ['SCROLL']), '\n'.join([r] * 4) + ',')

    def test_rejoins_inside_a_wrapped_measure(self):
        self.assertEqual(
            delete('1000\n#SCROLL 2\n100010001000\n2000200020002000,', ['SCROLL']),
            '1000100010001000\n2000200020002000,')

    def test_comment_stays_as_a_break(self):
        self.assertEqual(delete('10\n#SCROLL 2\n// x\n20,', ['SCROLL']), '10\n// x\n20,')

    def test_delete_at_cursor_and_marker(self):
        t = chart('10\n#SCROLL 2\n20,')
        r = edit.run_op(t, bounds(t), {'kind': 'command', 'a': (0, 8), 'grid': 16,
                                       'name': 'SCROLL', 'value': None})
        self.assertEqual(body_of(r['text']), '1020,')
        t = chart('10\n#GOGOSTART\n20,')
        r = edit.run_op(t, bounds(t), {'kind': 'marker', 'a': (0, 8), 'grid': 16,
                                       'region': 'GOGO', 'which': 'on', 'present': False})
        self.assertEqual(body_of(r['text']), '1020,')

    def test_measure_removal_still_works(self):
        t = chart('#MEASURE 3/4\n100\n#SCROLL 2\n200,\n100200,')
        got = delete('#MEASURE 3/4\n100\n#SCROLL 2\n200,\n100200,', ['MEASURE', 'SCROLL'])
        self.assertNotIn('#', got)
        self.assertEqual(got.replace('0', '').replace('\n', '').replace(',', ''), '1212')

    def test_settings_value(self):
        self.assertEqual(wraps_from_config({}), (16, 24))
        self.assertEqual(wraps_from_config({'resize_wrap_16': 32,
                                            'resize_wrap_12': '改行なし'}), (32, 0))


class TidyRowsTests(unittest.TestCase):
    def tidy(self, body, first=0, last=None, wraps=(16, 24)):
        text = chart(body)
        last = body.count('\n') if last is None else last
        new = tidy_rows(text, 3 + first, 3 + last, wraps)
        self.assertEqual(same_sound(text, new), (True, ''))
        again = tidy_rows(new, 3, 3 + body_of(new).count('\n'), wraps)
        if first == 0 and last == body.count('\n'):
            self.assertEqual(again, new)
        return body_of(new)

    def test_joins_and_drops_zeros(self):
        self.assertEqual(self.tidy('1000\n2000\n1000\n2000,'), '1000200010002000,')
        self.assertEqual(self.tidy('10' * 16 + ','), '1' * 16 + ',')

    def test_commands_and_comments_keep_their_place(self):
        self.assertEqual(
            self.tidy('1' + '0' * 15 + '\n#SCROLL 2\n#SCROLL 2\n// x\n2' + '0' * 15 + ','),
            '10000000\n#SCROLL 2\n#SCROLL 2\n// x\n20000000,')

    def test_never_grows(self):
        self.assertEqual(self.tidy('1\n0\n2\n0,'), '1020,')

    def test_wrap_uses_the_setting(self):
        notes = '1' * 48
        self.assertEqual(self.tidy(notes + ','), '1' * 24 + '\n' + '1' * 24 + ',')
        self.assertEqual(self.tidy(notes + ',', wraps=(16, 0)), notes + ',')

    def test_only_the_chosen_measure(self):
        self.assertEqual(self.tidy('1\n1,\n2\n2,\n1\n1,', 2, 2), '1\n1,\n22,\n1\n1,')

    def test_unknown_rows_are_left_alone(self):
        for body in ('1A\n20,', '10 // 12\n20,', '10\n20'):
            self.assertEqual(self.tidy(body), body)

    def test_trailing_comment_after_comma(self):
        self.assertEqual(self.tidy('1\n1, // 12\n2\n2,'), '11, // 12\n22,')

    def test_measure_command_and_branch(self):
        self.assertEqual(self.tidy('#MEASURE 3/4\n' + '10' * 12 + ',\n1\n1\n1,'),
                         '#MEASURE 3/4\n' + '1' * 12 + ',\n111,')
        b = '#BRANCHSTART p,50,80\n#N\n1\n1,\n#E\n2\n2,\n#M\n1\n2,\n#BRANCHEND\n1\n1,'
        self.assertEqual(self.tidy(b), b.replace('1\n1,', '11,').replace(
            '2\n2,', '22,').replace('1\n2,', '12,'))


if __name__ == '__main__':
    unittest.main()
