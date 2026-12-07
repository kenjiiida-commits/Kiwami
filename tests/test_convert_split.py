import hashlib
import os
import stat
import tempfile
import threading
import unittest

from kiwami import convert, splitjoin
from kiwami.fileops import GroupOp, History, UndoConflict

JA = "司法書士試験の勉強メモ\r\n民法：代理と時効\r\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.saved = os.environ.get("XDG_CACHE_HOME")
        os.environ["XDG_CACHE_HOME"] = os.path.join(self.dir, ".cache")

    def tearDown(self):
        convert.remove_session_backups()
        if self.saved is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = self.saved
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()


class ConvertTest(Base):
    def test_sjis_to_utf8_lf_and_undo(self):
        path = self.write("メモ.txt", JA.encode("cp932") * 3)
        os.chmod(path, 0o640)
        items = convert.plan([path], "utf-8", "lf")
        self.assertEqual(items[0].source, "cp932")
        self.assertIn("CRLF", items[0].source_newline)
        ops, written, failed = convert.apply(items)
        self.assertEqual(failed, [])
        self.assertEqual(self.read(path), JA.replace("\r\n", "\n").encode("utf-8") * 3)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)  # 属性は元のまま
        h = History()
        h.push(GroupOp("文字コードの変換", ops))
        h.undo()
        self.assertEqual(self.read(path), JA.encode("cp932") * 3)

    def test_undo_conflict_when_edited_later(self):
        path = self.write("a.txt", JA.encode("cp932"))
        ops, _, _ = convert.apply(convert.plan([path], "utf-8"))
        with open(path, "ab") as f:
            f.write(b"more")
        with self.assertRaises(UndoConflict):
            ops[0].undo()

    def test_character_not_in_sjis(self):
        path = self.write("emoji.txt", "こんにちは😀\n".encode("utf-8"))
        items = convert.plan([path], "cp932")
        self.assertIn("😀", items[0].problem)
        ops, _, _ = convert.apply(items)
        self.assertEqual(ops, [])
        self.assertEqual(self.read(path), "こんにちは😀\n".encode("utf-8"))

    def test_save_as_new(self):
        path = self.write("報告.txt", JA.encode("cp932"))
        items = convert.plan([path], "utf-8", save_as_new=True)
        self.assertEqual(items[0].new_name, "報告_utf8.txt")
        ops, written, _ = convert.apply(items)
        self.assertEqual(self.read(written[path]), JA.encode("utf-8"))
        self.assertEqual(self.read(path), JA.encode("cp932"))  # 元はそのまま
        ops[0].undo()
        self.assertFalse(os.path.exists(written[path]))
        # もう一度：同じ名前があれば作らない
        self.write("報告_utf8.txt", b"x")
        _, _, failed = convert.apply(convert.plan([path], "utf-8", save_as_new=True))
        self.assertEqual(len(failed), 1)

    def test_bom_and_binary(self):
        path = self.write("bom.txt", b"\xef\xbb\xbfabc\n")
        items = convert.plan([path], "utf-8")
        self.assertEqual(items[0].data, b"abc\n")
        binary = self.write("pic.bin", b"\x89PNG\r\n\x1a\n" + b"\0" * 100)
        self.assertTrue(convert.plan([binary], "utf-8")[0].problem)

    def test_unchanged(self):
        path = self.write("u.txt", "そのまま\n".encode("utf-8"))
        items = convert.plan([path], "utf-8")
        self.assertEqual(items[0].note, "変わりません")
        ops, _, _ = convert.apply(items)
        self.assertEqual(ops, [])

    def test_wrong_source_given(self):
        path = self.write("e.txt", JA.encode("cp932"))
        items = convert.plan([path], "utf-8", source="utf-8")
        self.assertTrue(items[0].problem)


class SplitJoinTest(Base):
    def test_split_and_join(self):
        data = os.urandom(2_500_000)
        path = self.write("動画.mp4", data)
        made = splitjoin.split_file(path, 1_000_000)
        names = sorted(os.path.basename(p) for p in made)
        self.assertEqual(names, ["動画.mp4.001", "動画.mp4.002", "動画.mp4.003", "動画.mp4.sha256"])
        self.assertEqual(os.path.getsize(made[0]), 1_000_000)
        os.remove(path)
        series = splitjoin.find_series(os.path.join(self.dir, "動画.mp4.002"))
        self.assertEqual(series.missing, [])
        self.assertEqual(series.checksum, hashlib.sha256(data).hexdigest())
        out, verified = splitjoin.join_series(series)
        self.assertEqual(os.path.basename(out), "動画.mp4")
        self.assertTrue(verified)
        self.assertEqual(self.read(out), data)
        # 元のファイルがあれば別の名前で作る（上書きしない）
        out2, _ = splitjoin.join_series(series)
        self.assertEqual(os.path.basename(out2), "動画 (2).mp4")

    def test_missing_piece(self):
        path = self.write("a.bin", os.urandom(3000))
        splitjoin.split_file(path, 1000)
        os.remove(os.path.join(self.dir, "a.bin.002"))
        series = splitjoin.find_series(os.path.join(self.dir, "a.bin.001"))
        self.assertEqual(series.missing, [2])
        with self.assertRaises(splitjoin.SplitError):
            splitjoin.join_series(series)

    def test_corrupted_piece_detected(self):
        path = self.write("b.bin", os.urandom(3000))
        splitjoin.split_file(path, 1000)
        piece = os.path.join(self.dir, "b.bin.002")
        data = bytearray(self.read(piece))
        data[10] ^= 0xFF
        self.write("b.bin.002", bytes(data))
        _, verified = splitjoin.join_series(splitjoin.find_series(piece))
        self.assertFalse(verified)

    def test_no_overwrite_and_too_small(self):
        path = self.write("c.bin", os.urandom(3000))
        self.write("c.bin.002", b"already")
        with self.assertRaises(splitjoin.SplitError):
            splitjoin.split_file(path, 1000)
        self.assertEqual(self.read(os.path.join(self.dir, "c.bin.002")), b"already")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "c.bin.001")))
        with self.assertRaises(splitjoin.SplitError):
            splitjoin.split_file(path, 10_000)  # 1つに収まる

    def test_cancel_cleans_up(self):
        path = self.write("d.bin", os.urandom(3_000_000))
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(splitjoin.Cancelled):
            splitjoin.split_file(path, 1_000_000, cancel=cancel)
        self.assertEqual(sorted(os.listdir(self.dir)), ["d.bin"])

    def test_not_a_piece(self):
        with self.assertRaises(splitjoin.SplitError):
            splitjoin.find_series(self.write("x.txt", b"x"))
        self.assertTrue(splitjoin.is_piece("x.zip.001"))
        self.assertFalse(splitjoin.is_piece("x.zip"))


if __name__ == "__main__":
    unittest.main()
