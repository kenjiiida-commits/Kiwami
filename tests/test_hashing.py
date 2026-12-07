import hashlib
import os
import tempfile
import threading
import unittest

from kiwami import hashing


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, data):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class HashTest(Base):
    def test_known_values(self):
        path = self.write("abc.txt", b"abc")
        h = hashing.hash_file(path)
        self.assertEqual(h["sha256"], "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertEqual(h["md5"], "900150983cd24fb0d6963f7d28e17f72")
        self.assertEqual(h["sha1"], "a9993e364706816aba3e25717850c26c9cd0d89d")

    def test_big_file_matches_hashlib(self):
        data = os.urandom(3 * 1024 * 1024 + 17)
        path = self.write("big.bin", data)
        self.assertEqual(hashing.hash_file(path, ["sha512"])["sha512"], hashlib.sha512(data).hexdigest())

    def test_match_pasted_value(self):
        h = hashing.hash_file(self.write("abc.txt", b"abc"))
        self.assertEqual(hashing.match_hash("  BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD ", h),
                         "sha256")
        self.assertEqual(hashing.match_hash("sha256:" + h["sha256"], h), "sha256")
        self.assertEqual(hashing.match_hash(h["md5"] + "  abc.txt", h), "md5")  # md5sum の形
        self.assertEqual(hashing.match_hash("0" * 64, h), "")
        self.assertEqual(hashing.match_hash("これは違う", h), "")
        self.assertEqual(hashing.guess_algorithm("0" * 40), "sha1")

    def test_hash_files_reports_errors(self):
        ok = self.write("a.txt", b"x")
        results = hashing.hash_files([ok, os.path.join(self.dir, "ない.txt")])
        self.assertIsInstance(results[0][1], dict)
        self.assertIsInstance(results[1][1], str)

    def test_cancel(self):
        path = self.write("big.bin", b"x" * (3 * 1024 * 1024))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(hashing.Cancelled):
            hashing.hash_file(path, cancel=cancel)


class CompareTest(Base):
    def test_same(self):
        a = self.write("a.bin", b"hello" * 1000)
        b = self.write("b.bin", b"hello" * 1000)
        r = hashing.compare_files(a, b)
        self.assertTrue(r.same)
        self.assertIsNone(r.first_diff)

    def test_first_difference(self):
        data = bytearray(os.urandom(2 * 1024 * 1024 + 100))
        a = self.write("a.bin", bytes(data))
        data[1_500_000] ^= 0xFF
        b = self.write("b.bin", bytes(data))
        r = hashing.compare_files(a, b)
        self.assertFalse(r.same)
        self.assertEqual(r.first_diff, 1_500_000)

    def test_one_is_longer(self):
        a = self.write("a.bin", b"abc")
        b = self.write("b.bin", b"abcdef")
        r = hashing.compare_files(a, b)
        self.assertEqual((r.same, r.first_diff, r.size_a, r.size_b), (False, 3, 3, 6))


class DuplicateTest(Base):
    def test_groups(self):
        same = os.urandom(200_000)
        paths = [
            self.write("a/写真.jpg", same),
            self.write("b/写真のコピー.jpg", same),
            self.write("c/deep/同じ.jpg", same),
            self.write("d/別.jpg", same[:-1] + b"X"),  # 同じ大きさで最後だけ違う
            self.write("e/小さい.txt", b"1"),
            self.write("e/小さい2.txt", b"1"),
            self.write("e/空1", b""),
            self.write("e/空2", b""),
        ]
        groups = hashing.find_duplicates(hashing.collect_files([self.dir]))
        self.assertEqual(len(groups), 2)
        self.assertEqual(sorted(groups[0].paths), sorted(paths[:3]))  # 大きい無駄が先
        self.assertEqual(groups[0].wasted, 400_000)
        self.assertEqual(sorted(groups[1].paths), sorted(paths[4:6]))

    def test_hardlink_is_not_a_duplicate(self):
        a = self.write("a.bin", b"data" * 100)
        os.link(a, os.path.join(self.dir, "link.bin"))
        self.assertEqual(hashing.find_duplicates(hashing.collect_files([self.dir])), [])

    def test_symlinks_are_ignored(self):
        a = self.write("a.bin", b"data" * 100)
        os.symlink(a, os.path.join(self.dir, "sym.bin"))
        self.assertEqual(hashing.collect_files([self.dir]), [a])


if __name__ == "__main__":
    unittest.main()
