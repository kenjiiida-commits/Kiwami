import os
import tempfile
import unittest
from datetime import datetime

from kiwami import exifdate, renamer
from kiwami.fileops import History
from kiwami.renamer import Rule, execute, make_plan

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:  # テスト用の写真を作るときだけ使う
    HAS_PIL = False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, name, data=None):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(data if data is not None else name)
        return path

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def news(self, plan):
        return [it.new for it in plan]

    def names(self):
        return sorted(os.listdir(self.dir))


class PlanTest(Base):
    def test_number(self):
        paths = [self.touch(n) for n in ("b.jpg", "a.jpg", "c.png")]
        plan = make_plan(paths, Rule(mode="number", base="旅行"))
        self.assertEqual(self.news(plan), ["旅行_001.jpg", "旅行_002.jpg", "旅行_003.png"])

    def test_number_options(self):
        paths = [self.touch(n) for n in ("x.txt", "y.txt")]
        plan = make_plan(paths, Rule(mode="number", base="メモ", start=9, digits=2, sep="-", number_first=True))
        self.assertEqual(self.news(plan), ["09-メモ.txt", "10-メモ.txt"])
        plan = make_plan(paths, Rule(mode="number", base=""))
        self.assertEqual(self.news(plan), ["001.txt", "002.txt"])

    def test_natural_name_order(self):
        paths = [self.touch(n) for n in ("写真10.jpg", "写真2.jpg", "写真1.jpg")]
        plan = make_plan(paths, Rule(mode="number", base="p", order="name"))
        self.assertEqual([it.old for it in plan], ["写真1.jpg", "写真2.jpg", "写真10.jpg"])

    def test_mtime_order(self):
        paths = [self.touch(n) for n in ("new.txt", "old.txt")]
        os.utime(paths[0], (2000, 2000))
        os.utime(paths[1], (1000, 1000))
        plan = make_plan(paths, Rule(mode="number", base="n", order="mtime"))
        self.assertEqual([it.old for it in plan], ["old.txt", "new.txt"])

    def test_replace(self):
        paths = [self.touch(n) for n in ("IMG_0001.JPG", "img_0002.jpg", "メモ.txt")]
        plan = make_plan(paths, Rule(mode="replace", find="IMG_", repl="旅行_"))
        self.assertEqual(self.news(plan), ["旅行_0001.JPG", "img_0002.jpg", "メモ.txt"])
        plan = make_plan(paths, Rule(mode="replace", find="img_", repl="旅行_", case_sensitive=False))
        self.assertEqual(self.news(plan), ["旅行_0001.JPG", "旅行_0002.jpg", "メモ.txt"])
        self.assertFalse(plan[2].changes)

    def test_replace_does_not_touch_extension_by_default(self):
        paths = [self.touch("jpg写真.jpg")]
        self.assertEqual(self.news(make_plan(paths, Rule(mode="replace", find="jpg", repl="J"))), ["J写真.jpg"])
        rule = Rule(mode="replace", find="jpg", repl="png", keep_ext=False)
        self.assertEqual(self.news(make_plan(paths, rule)), ["png写真.png"])

    def test_affix(self):
        paths = [self.touch("報告書.docx"), self.touch("backup.tar.gz")]
        plan = make_plan(paths, Rule(mode="affix", prefix="2026_", suffix="_済"))
        self.assertEqual(self.news(plan), ["2026_報告書_済.docx", "2026_backup_済.tar.gz"])

    def test_folder_keeps_whole_name(self):
        folder = os.path.join(self.dir, "資料.2026")
        os.mkdir(folder)
        plan = make_plan([folder], Rule(mode="affix", suffix="_済"))
        self.assertEqual(self.news(plan), ["資料.2026_済"])

    def test_random(self):
        paths = [self.touch(f"{i}.jpg") for i in range(50)]
        plan = make_plan(paths, Rule(mode="random", length=10, charset="lower"), rng=renamer.seeded(1))
        stems = [it.new[:-4] for it in plan]
        self.assertEqual(len(set(stems)), 50)
        self.assertTrue(all(len(s) == 10 and s.isalnum() and s == s.lower() for s in stems))
        self.assertTrue(all(it.new.endswith(".jpg") for it in plan))
        plan = make_plan(paths[:3], Rule(mode="random", length=6, charset="digits"))
        self.assertTrue(all(it.new[:-4].isdigit() for it in plan))

    def test_bad_name_is_a_problem(self):
        paths = [self.touch("a.txt")]
        plan = make_plan(paths, Rule(mode="replace", find="a", repl="x/y"))
        self.assertTrue(plan[0].problem)

    def test_duplicate_in_batch(self):
        paths = [self.touch("a1.txt"), self.touch("a2.txt")]
        plan = make_plan(paths, Rule(mode="replace", find="1", repl="2"))
        # a1 → a2 だが、a2 はそのまま残るのでぶつかる
        self.assertTrue(plan[0].problem)
        self.assertFalse(plan[1].changes)

    def test_existing_file_outside_batch(self):
        self.touch("旅行_001.jpg", "outside")
        paths = [self.touch("x.jpg")]
        plan = make_plan(paths, Rule(mode="number", base="旅行"))
        self.assertIn("すでに", plan[0].problem)

    def test_case_only_change(self):
        paths = [self.touch("photo.JPG")]
        plan = make_plan(paths, Rule(mode="replace", find="photo", repl="Photo"))
        self.assertEqual(plan[0].problem, "")


@unittest.skipUnless(HAS_PIL, "Pillow がありません")
class DateTest(Base):
    def photo(self, name, when=None, ifd0_only=False):
        path = os.path.join(self.dir, name)
        img = Image.new("RGB", (8, 8), (200, 100, 50))
        exif = Image.Exif()
        if when is not None:
            text = when.strftime("%Y:%m:%d %H:%M:%S")
            if ifd0_only:
                exif[0x0132] = text
            else:
                exif[0x0132] = "2000:01:01 00:00:00"
                exif.get_ifd(0x8769)[0x9003] = text
        img.save(path, "JPEG", exif=exif.tobytes())
        return path

    def test_exif_reader(self):
        when = datetime(2026, 12, 6, 14, 30, 12)
        self.assertEqual(exifdate.taken_at(self.photo("a.jpg", when)), when)
        self.assertEqual(exifdate.taken_at(self.photo("b.jpg", when, ifd0_only=True)), when)
        self.assertIsNone(exifdate.taken_at(self.photo("c.jpg")))
        self.assertIsNone(exifdate.taken_at(self.touch("d.txt")))

    def test_tiff_big_endian(self):
        when = datetime(2024, 1, 2, 3, 4, 5)
        path = os.path.join(self.dir, "e.tif")
        exif = Image.Exif()
        exif[0x0132] = when.strftime("%Y:%m:%d %H:%M:%S")
        Image.new("RGB", (4, 4)).save(path, "TIFF", exif=exif.tobytes())
        self.assertEqual(exifdate.taken_at(path), when)

    def test_date_names_and_same_second(self):
        when = datetime(2026, 12, 6, 14, 30, 12)
        paths = [self.photo("IMG_1.jpg", when), self.photo("IMG_2.jpg", when), self.photo("IMG_3.jpg")]
        os.utime(paths[2], (datetime(2025, 5, 5, 5, 5, 5).timestamp(),) * 2)
        plan = make_plan(paths, Rule(mode="date"))
        self.assertEqual(self.news(plan), ["2026-12-06_143012.jpg", "2026-12-06_143012_2.jpg",
                                           "2025-05-05_050505.jpg"])
        self.assertIn("更新日時", plan[2].note)
        plan = make_plan(paths, Rule(mode="date", fallback_mtime=False))
        self.assertTrue(plan[2].problem)

    def test_taken_order(self):
        a = self.photo("a.jpg", datetime(2026, 1, 2))
        b = self.photo("b.jpg", datetime(2025, 1, 2))
        plan = make_plan([a, b], Rule(mode="number", base="p", order="taken"))
        self.assertEqual([it.old for it in plan], ["b.jpg", "a.jpg"])


class ExecuteTest(Base):
    def test_execute_and_undo(self):
        paths = [self.touch(n) for n in ("b.jpg", "a.jpg")]
        plan = make_plan(paths, Rule(mode="number", base="旅行"))
        result = execute(plan)
        self.assertEqual(self.names(), ["旅行_001.jpg", "旅行_002.jpg"])
        self.assertEqual(self.read("旅行_001.jpg"), "b.jpg")
        self.assertEqual(result.failed, [])
        h = History()
        h.push(result.group)
        h.undo()
        self.assertEqual(self.names(), ["a.jpg", "b.jpg"])

    def test_swap_names(self):
        a, b = self.touch("a.txt", "A"), self.touch("b.txt", "B")
        plan = [renamer.PlanItem(a, "a.txt", "b.txt"), renamer.PlanItem(b, "b.txt", "a.txt")]
        result = execute(plan)
        self.assertEqual(self.read("a.txt"), "B")
        self.assertEqual(self.read("b.txt"), "A")
        self.assertEqual(self.names(), ["a.txt", "b.txt"])  # 仮の名前は残らない
        h = History()
        h.push(result.group)
        h.undo()
        self.assertEqual((self.read("a.txt"), self.read("b.txt")), ("A", "B"))

    def test_renumber_shift(self):
        paths = [self.touch(f"写真_{i:03d}.jpg", str(i)) for i in (1, 2, 3)]
        plan = make_plan(paths, Rule(mode="number", base="写真", start=2))
        self.assertTrue(all(it.changes for it in plan), [it.problem for it in plan])
        execute(plan)
        self.assertEqual(self.names(), ["写真_002.jpg", "写真_003.jpg", "写真_004.jpg"])
        self.assertEqual(self.read("写真_004.jpg"), "3")

    def test_problem_items_are_skipped(self):
        self.touch("旅行_001.jpg", "outside")
        paths = [self.touch("x.jpg"), self.touch("y.jpg")]
        plan = make_plan(paths, Rule(mode="number", base="旅行"))
        execute(plan)
        self.assertEqual(self.read("旅行_001.jpg"), "outside")
        self.assertIn("旅行_002.jpg", self.names())
        self.assertIn("x.jpg", self.names())

    def test_file_appears_after_planning(self):
        paths = [self.touch("x.jpg")]
        plan = make_plan(paths, Rule(mode="number", base="新"))
        self.touch("新_001.jpg", "late")  # 計算したあとで同じ名前ができた
        result = execute(plan)
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(self.read("新_001.jpg"), "late")
        self.assertIn("x.jpg", self.names())


if __name__ == "__main__":
    unittest.main()
