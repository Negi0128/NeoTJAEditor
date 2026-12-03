"""同時再生で譜面分岐の 普通/玄人/達人 を並べる(利用者の要望 2026-12-04)。"""
from types import SimpleNamespace
import unittest

TEXT = ('TITLE:x\nBPM:120\nOFFSET:0\nCOURSE:oni\n#START\n1010101010101010,\n'
        '#BRANCHSTART p,0,0\n#N\n1000100010001000,\n#E\n1020102010201020,\n'
        '#M\n1121112111211121,\n#BRANCHEND\n1010101010101010,\n#END\n')


def _dock():
    from neotja.preview_dock import PreviewDock as P
    d = SimpleNamespace(_tja_content=TEXT, _multi_analyzer=None, config_data={},
                        _multi_branch_cache=None, MULTI_BRANCH_SEP=P.MULTI_BRANCH_SEP,
                        _multi_courses=[{"key": "Oni", "label": "おに"}],
                        _MULTI_ORDER=P._MULTI_ORDER, _multi_keys=None)
    d.available_courses = lambda: P.available_courses(d)
    d._branched_courses = lambda: P._branched_courses(d)
    d.multi_entries = lambda: P.multi_entries(d)
    d.split_multi_key = P.split_multi_key
    return P, d


class MultiBranchTest(unittest.TestCase):
    def test_branch_entries_and_default(self):
        P, d = _dock()
        self.assertEqual([e["key"] for e in P.multi_entries(d)],
                         ["Oni", "Oni|N", "Oni|E", "Oni|M"])
        self.assertTrue(P.can_multi(d))
        self.assertEqual(P._default_multi_keys(d), ["Oni|M", "Oni|E", "Oni|N"])

    def test_each_band_is_fixed_to_its_branch(self):
        P, d = _dock()
        d._multi_keys = ["Oni|M", "Oni|E", "Oni|N"]
        out = P._build_multi_previews(d)
        self.assertEqual([x["branch_level"] for x in out], ["M", "E", "N"])
        self.assertEqual([len(x["notes"]) for x in out], [32, 24, 20])

    def test_split_key(self):
        from neotja.preview_dock import PreviewDock as P
        from neotja.tja_analyzer import BRANCH_AUTO
        self.assertEqual(P.split_multi_key("Oni|E"), ("Oni", "E"))
        self.assertEqual(P.split_multi_key("Hard"), ("Hard", BRANCH_AUTO))


if __name__ == "__main__":
    unittest.main()
