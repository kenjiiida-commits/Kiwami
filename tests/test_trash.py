import os
import tempfile
import unittest
import urllib.parse

from kiwami import trash
from kiwami.fileops import GroupOp, History, UndoError


class TrashTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "data")
        os.makedirs(self.home)
        self.saved = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = self.home  # 本物のゴミ箱は使わない
        self.dir = os.path.join(self.tmp.name, "work")
        os.makedirs(self.dir)

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("XDG_DATA_HOME", None)
        else:
            os.environ["XDG_DATA_HOME"] = self.saved
        self.tmp.cleanup()

    def touch(self, name, data="x"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(data)
        return path

    def test_move_and_info(self):
        path = self.touch("日本語 メモ.txt", "中身")
        op = trash.move_to_trash(path)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(op.trashed, os.path.join(self.home, "Trash", "files", "日本語 メモ.txt"))
        with open(op.info, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("[Trash Info]\n"))
        recorded = [line[5:] for line in text.splitlines() if line.startswith("Path=")][0]
        self.assertEqual(urllib.parse.unquote(recorded), path)
        self.assertIn("DeletionDate=", text)

    def test_same_name_twice(self):
        first = trash.move_to_trash(self.touch("a.txt", "1"))
        second = trash.move_to_trash(self.touch("a.txt", "2"))
        self.assertNotEqual(first.trashed, second.trashed)
        self.assertTrue(second.trashed.endswith("a.txt.2"))

    def test_undo_restores(self):
        path = self.touch("b.txt", "keep")
        h = History()
        op = trash.move_to_trash(path)
        h.push(GroupOp("ゴミ箱へ移す", [op]))
        h.undo()
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep")
        self.assertFalse(os.path.exists(op.info))
        self.assertFalse(os.path.exists(op.trashed))

    def test_undo_refuses_when_name_taken(self):
        path = self.touch("c.txt", "old")
        op = trash.move_to_trash(path)
        self.touch("c.txt", "new")
        with self.assertRaises(UndoError):
            op.undo()
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "new")

    def test_folder(self):
        folder = os.path.join(self.dir, "資料")
        os.makedirs(os.path.join(folder, "中"))
        op = trash.move_to_trash(folder)
        self.assertTrue(os.path.isdir(os.path.join(op.trashed, "中")))
        op.undo()
        self.assertTrue(os.path.isdir(os.path.join(folder, "中")))


if __name__ == "__main__":
    unittest.main()
