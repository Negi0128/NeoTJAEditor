"""小節の複製・削除・挿入・入れ替えと、TJA校正が分岐の手前を動かさないこと。"""
import unittest

from gui_support import editor_session, open_test_chart
from neotja import measure_edit as me, note_edit
from neotja.tja_tidy import same_sound, tidy_text


def chart(body, balloon=''):
    return 'BPM:120\nCOURSE:oni\nBALLOON:%s\n#START\n%s\n#END\n' % (balloon, body)


def run(text, op, mark, arg=None):
    """mark の文字列がある所で op をした後の (本文, BALLOON の値)。"""
    pos = text.index(mark)
    f = {'dup': me.op_duplicate, 'del': me.op_delete, 'ins': me.op_insert_after}
    r = me.op_move(text, pos, arg) if op == 'move' else f[op](text, pos)
    if r is None:
        return None
    b = me.balloon_change(text, op, pos, arg)
    a, z, rep, _c = r
    new = text[:a] + rep + text[z:]
    if b is not None:
        new = note_edit.set_balloon_values(new, *b)
    head, rest = new.split('\n#START\n', 1)
    return rest.split('\n#END', 1)[0], head.split('BALLOON:', 1)[1]


class CommaTests(unittest.TestCase):
    BODY = '1111,\n#BRANCHSTART p,60,80\n#N\n1000,\n#E\n2000,\n#M\n3000,\n#BRANCHEND\n4444,'

    def test_branch_arguments_are_not_bars(self):
        self.assertEqual(run(chart(self.BODY), 'del', '1000')[0],
                         '1111,\n#E\n2000,\n#M\n3000,\n#BRANCHEND\n4444,')
        self.assertEqual(run(chart(self.BODY), 'dup', '2000')[0],
                         self.BODY.replace('#E\n2000,', '#E\n2000,\n#E\n2000,'))

    def test_comma_in_comment(self):
        body = '1111, // a, b\n2222,\n3333,'
        self.assertEqual(run(chart(body), 'dup', '1111')[0],
                         '1111, // a, b\n1111, // a, b\n2222,\n3333,')
        self.assertEqual(run(chart(body), 'del', 'a, b')[0], '2222,\n3333,')
        self.assertEqual(run(chart(body), 'move', '2222', 'up')[0],
                         '2222,\n1111, // a, b\n3333,')

    def test_plain(self):
        body = '1111,\n2222,\n3333,'
        self.assertEqual(run(chart(body), 'dup', '2222')[0], '1111,\n2222,\n2222,\n3333,')
        self.assertEqual(run(chart(body), 'del', '3333')[0], '1111,\n2222,')
        self.assertEqual(run(chart(body), 'ins', '1111')[0], '1111,\n0000,\n2222,\n3333,')
        self.assertEqual(run(chart(body), 'move', '1111', 'down')[0], '2222,\n1111,\n3333,')
        self.assertIsNone(run(chart(body), 'move', '1111', 'up'))
        self.assertIsNone(run(chart(body), 'move', '3333', 'down'))


class BalloonTests(unittest.TestCase):
    BODY = '7008,\n1111,\n7898,\n9008,'

    def go(self, op, mark, arg=None, vals='5,6,7,8'):
        return run(chart(self.BODY, vals), op, mark, arg)[1]

    def test_values_follow_the_bar(self):
        self.assertEqual(self.go('dup', '7898'), '5,6,7,6,7,8')
        self.assertEqual(self.go('del', '7898'), '5,8')
        self.assertEqual(self.go('del', '7008'), '6,7,8')
        self.assertEqual(self.go('move', '7898', 'down'), '5,8,6,7')
        self.assertEqual(self.go('move', '9008', 'up'), '5,8,6,7')

    def test_untouched_when_no_balloon(self):
        self.assertEqual(self.go('del', '1111'), '5,6,7,8')
        self.assertEqual(self.go('ins', '7008'), '5,6,7,8')
        self.assertEqual(self.go('move', '1111', 'up'), '5,6,7,8')

    def test_missing_values(self):
        self.assertEqual(self.go('dup', '9008', vals='5'), '5')
        self.assertEqual(self.go('dup', '7898', vals='5,6'), '5,6,0,6,0')
        self.assertEqual(self.go('del', '7898', vals='5,6'), '5')

    def test_undo_once(self):
        with editor_session() as (win, root):
            open_test_chart(win, root, self.BODY)
            ed = win.editor
            ed.setPlainText(chart(self.BODY, '5,6,7,8'))
            old = ed.toPlainText()
            win._measure_op('dup', pos=old.index('7898'))
            new = ed.toPlainText()
            self.assertIn('BALLOON:5,6,7,6,7,8\n', new)
            self.assertEqual(new.count('7898,'), 2)
            at = ed.textCursor().position()
            self.assertTrue(new[at:].startswith('9008,'), new[at:at + 8])
            ed.undo()
            self.assertEqual(ed.toPlainText(), old)


class TidyBranchTests(unittest.TestCase):
    def test_commands_stay_before_the_branch(self):
        body = ('1000100010001000,\n#SECTION\n#BRANCHSTART p,60,80\n#N\n1000,\n#E\n2000,\n'
                '#M\n3000,\n#BRANCHEND\n10000000,')
        new = tidy_text(chart(body))[0]
        self.assertIn('#SECTION\n#BRANCHSTART', new)
        self.assertEqual(new.count('#SECTION'), 1)
        self.assertEqual(new.count(','), chart(body).count(','))
        self.assertTrue(same_sound(chart(body), new)[0])


if __name__ == '__main__':
    unittest.main()
