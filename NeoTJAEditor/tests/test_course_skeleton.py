"""難易度を追加: 元のコースから BPM・拍子などの命令だけを写す(2026-12-10)。"""
import unittest

from neotja.course_skeleton import skeleton_lines


class SkeletonTest(unittest.TestCase):
    def test_notes_become_zero_and_commands_kept(self):
        body = ("1111,\n"
                "#BPMCHANGE 180\n"
                "#MEASURE 3/4\n"
                "#SCROLL 1.5\n"
                "#GOGOSTART\n"
                "500000008000,\n"
                "#GOGOEND\n"
                "#BARLINEOFF\n"
                "2222,\n")
        self.assertEqual(skeleton_lines(body),
                         ["0,", "#BPMCHANGE 180", "#MEASURE 3/4", "0,", "0,"])

    def test_scroll_is_optional(self):
        body = "#SCROLL 2\n1111,\n"
        self.assertEqual(skeleton_lines(body), ["0,"])
        self.assertEqual(skeleton_lines(body, include_scroll=True),
                         ["#SCROLL 2", "0,"])

    def test_gogo_and_barline_are_optional(self):
        body = "#BARLINEOFF\n#GOGOSTART\n11\n#GOGOEND\n11,\n#BARLINEON\n1,\n"
        self.assertEqual(skeleton_lines(body), ["0,", "0,"])
        self.assertEqual(
            skeleton_lines(body, include_gogo=True, include_barline=True),
            ["#BARLINEOFF", "#GOGOSTART", "00", "#GOGOEND", "00,", "#BARLINEON", "0,"])
        self.assertEqual(skeleton_lines(body, include_gogo=True),
                         ["#GOGOSTART", "00", "#GOGOEND", "00,", "0,"])

    def test_mid_measure_command_keeps_position(self):
        body = "1010\n#BPMCHANGE 200\n10201010,\n#DELAY 0.5\n1,\n"
        self.assertEqual(skeleton_lines(body),
                         ["0000", "#BPMCHANGE 200", "00000000,", "#DELAY 0.5", "0,"])

    def test_command_after_last_note_before_comma(self):
        body = "1111\n#BPMCHANGE 150\n,\n"
        self.assertEqual(skeleton_lines(body), ["0000", "#BPMCHANGE 150", ","])

    def test_empty_measure_and_several_measures_per_line(self):
        body = ",\n1,2,0000,\n"
        self.assertEqual(skeleton_lines(body), [",", "0,", "0,", "0,"])

    def test_comments_are_ignored(self):
        body = "11 // 1,1,\n#BPMCHANGE 90 // メモ\n22,\n"
        # // の後ろ(1,1,)は数えない。
        self.assertEqual(skeleton_lines(body), ["00", "#BPMCHANGE 90", "00,"])

    def test_branch_takes_master_path(self):
        body = ("1111,\n"
                "#BRANCHSTART p,80,90\n"
                "#N\n#BPMCHANGE 100\n1,\n"
                "#E\n#BPMCHANGE 120\n1,1,\n"
                "#M\n#BPMCHANGE 140\n1,1,1,\n"
                "#BRANCHEND\n"
                "1,\n")
        self.assertEqual(skeleton_lines(body),
                         ["0,", "#BPMCHANGE 140", "0,", "0,", "0,", "0,"])
        self.assertEqual(skeleton_lines(body, branch="N"),
                         ["0,", "#BPMCHANGE 100", "0,", "0,"])


if __name__ == "__main__":
    unittest.main()
