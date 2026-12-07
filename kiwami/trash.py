"""Ubuntu のゴミ箱へ移す（freedesktop.org のゴミ箱の決まりに沿う）。

ファイル画面（Nautilus）のゴミ箱にそのまま並び、そこから「復元」もできる。
極み窓の「元に戻す」でも戻せるよう、どこへ移したかを TrashOp に記録する。
"""

import errno
import os
import stat
import time
import urllib.parse
from dataclasses import dataclass

from .fileops import UndoConflict, UndoError, _check_identity, _relocated, rename_no_replace


def home_trash():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Trash")


def _mount_point(path):
    path = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    while not os.path.ismount(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def _ensure_dir(path, mode=0o700):
    os.makedirs(path, mode=mode, exist_ok=True)


def _trash_dir_for(path):
    """(ゴミ箱のフォルダー, info に書く Path の基準) を返す。"""
    st = os.lstat(path)
    home = home_trash()
    _ensure_dir(home)
    if os.stat(home).st_dev == st.st_dev:
        return home, None  # 絶対パスで書く
    # 別のドライブ（USB メモリなど）にあるときは、そのドライブのゴミ箱を使う
    top = _mount_point(path)
    uid = os.getuid()
    shared = os.path.join(top, ".Trash")
    try:
        sst = os.lstat(shared)
        if stat.S_ISDIR(sst.st_mode) and not stat.S_ISLNK(sst.st_mode) and sst.st_mode & stat.S_ISVTX:
            d = os.path.join(shared, str(uid))
            _ensure_dir(d)
            return d, top
    except OSError:
        pass
    d = os.path.join(top, f".Trash-{uid}")
    try:
        _ensure_dir(d)
    except OSError as e:
        raise OSError(e.errno, "このドライブにはゴミ箱を作れません（読み取り専用などのため）", path)
    return d, top


@dataclass
class TrashOp:
    path: str  # 元の場所
    trashed: str  # ゴミ箱の中の場所
    info: str  # ゴミ箱の情報ファイル
    ident: tuple

    def describe(self):
        return f"ゴミ箱へ移す（{os.path.basename(self.path)}）"

    def check(self, force=False):
        _check_identity(self.trashed, self.ident)
        if os.path.lexists(self.path):
            raise UndoError(f"元の場所に「{os.path.basename(self.path)}」が別にできているため戻せません")
        if not os.path.isdir(os.path.dirname(self.path)):
            raise UndoError(f"元のフォルダーが見つかりません：{os.path.dirname(self.path)}")

    def undo(self, force=False):
        self.check(force)
        return self.apply_undo()

    def apply_undo(self):
        rename_no_replace(self.trashed, self.path)
        try:
            os.remove(self.info)
        except OSError:
            pass
        return self.path

    def relocate(self, old, new):
        self.path = _relocated(self.path, old, new)


def move_to_trash(path):
    """ゴミ箱へ移し、TrashOp を返す。"""
    path = os.path.abspath(path)
    st = os.lstat(path)
    trash, top = _trash_dir_for(path)
    files_dir = os.path.join(trash, "files")
    info_dir = os.path.join(trash, "info")
    _ensure_dir(files_dir)
    _ensure_dir(info_dir)
    if top is None:
        recorded = path
    else:
        recorded = os.path.relpath(path, top)
    quoted = urllib.parse.quote(recorded, safe="/")
    date = time.strftime("%Y-%m-%dT%H:%M:%S")
    base = os.path.basename(path.rstrip("/"))
    # 情報ファイルを「同じ名前がなければ作る」で先に確保してから移す（決まりどおり）
    n = 1
    while True:
        name = base if n == 1 else f"{base}.{n}"
        info = os.path.join(info_dir, name + ".trashinfo")
        target = os.path.join(files_dir, name)
        try:
            fd = os.open(info, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            n += 1
            continue
        if os.path.lexists(target):
            os.close(fd)
            os.remove(info)
            n += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"[Trash Info]\nPath={quoted}\nDeletionDate={date}\n")
        break
    try:
        os.rename(path, target)
    except OSError as e:
        os.remove(info)
        if e.errno == errno.EXDEV:
            raise OSError(e.errno, "ゴミ箱が別のドライブにあるため移せません", path)
        raise
    return TrashOp(path, target, info, (st.st_dev, st.st_ino))


__all__ = ["move_to_trash", "TrashOp", "UndoConflict", "UndoError"]
