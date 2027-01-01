import unittest
from unittest import mock

from neotja import skin_share


class _Screen:
    pass


class SkinShareTest(unittest.TestCase):
    def test_only_while_alive_and_same_skin(self):
        with mock.patch.dict(skin_share._last, clear=True), \
                mock.patch.object(skin_share, "stamp", return_value="a") as stamp:
            self.assertIsNone(skin_share.donor("screen"))
            w = _Screen()
            skin_share.loaded("screen", w)
            self.assertIs(skin_share.donor("screen"), w)
            stamp.return_value = "b"            # 素材を取り出し直した
            self.assertIsNone(skin_share.donor("screen"))
            stamp.return_value = "a"
            del w                               # 画面が片付いた
            self.assertIsNone(skin_share.donor("screen"))


if __name__ == "__main__":
    unittest.main()
