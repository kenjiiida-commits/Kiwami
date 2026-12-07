"""テキストの文字コード・改行の変換。

- 変える前に、ファイルごとに「今 → 変換後」と問題（変換できない文字など）を計算する（plan）
- 上書きするときは、元の中身を控え（セッション用のフォルダー）に取っておき、「元に戻す」で戻せる
- 書き込みは一時ファイルに書いてから置き換えるので、途中で失敗しても元のファイルは壊れない
"""

import os
import secrets
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass

from . import textenc
from .detect import split_name
from .fileops import UndoConflict, UndoError, _relocated, rename_no_replace

MAX_SIZE = 50 * 1024 * 1024  # これより大きいテキストは扱わない

TARGETS = [
    ("utf-8", "UTF-8（Ubuntu の標準。おすすめ）"),
    ("utf-8-sig", "UTF-8（BOM付き。Windows のメモ帳向け）"),
    ("cp932", "Shift_JIS（古い Windows 向け）"),
    ("euc_jp", "EUC-JP"),
]
NEWLINES = [
    ("keep", "そのまま"),
    ("lf", "LF（Ubuntu・Mac）"),
    ("crlf", "CRLF（Windows）"),
]


@dataclass
class ConvertItem:
    path: str
    source: str = ""  # 元の文字コード（Python での名前）
    source_newline: str = ""
    new_name: str = ""  # 別名で保存するときの名前
    problem: str = ""
    note: str = ""
    data: bytes = b""  # 変換後の中身（計算した結果）

    @property
    def ok(self):
        return not self.problem


def _convert_newlines(text, mode):
    if mode == "keep":
        return text
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\n", "\r\n") if mode == "crlf" else text


def _suffix_for(target):
    return {"utf-8": "utf8", "utf-8-sig": "utf8bom", "cp932": "sjis", "euc_jp": "eucjp"}[target]


def plan(paths, target, newline="keep", source=None, save_as_new=False):
    """ファイルごとの変換結果を計算する（まだ書き込まない）。"""
    items = []
    for path in paths:
        item = ConvertItem(path)
        items.append(item)
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                item.problem = "ふつうのファイルではありません"
                continue
            if st.st_size > MAX_SIZE:
                item.problem = "大きすぎます（50MB まで）"
                continue
            with open(path, "rb") as f:
                raw = f.read()
        except OSError as e:
            item.problem = f"読めません：{e.strerror or e}"
            continue
        if b"\0" in raw[:8192] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            enc = textenc.detect(raw)
            if not enc.startswith("utf-16"):
                item.problem = "テキストではないようです"
                continue
        enc = source or textenc.detect(raw)
        if enc == "ascii":
            enc = "utf-8"
        item.source = enc
        item.source_newline = textenc.line_ending(raw)
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            item.problem = f"{textenc.display_name(enc)} として読めない部分があります（元の文字コードを指定してください）"
            continue
        if enc == "utf-8-sig" or text.startswith("﻿"):
            text = text.lstrip("﻿")
        text = _convert_newlines(text, newline)
        try:
            item.data = text.encode(target)
        except UnicodeEncodeError as e:
            bad = text[e.start:e.end]
            line = text.count("\n", 0, e.start) + 1
            item.problem = f"「{bad}」（{line} 行目）は {textenc.display_name(target)} にできません"
            continue
        if item.data == raw and not save_as_new:
            item.note = "変わりません"
        if save_as_new:
            stem, ext = split_name(os.path.basename(path))
            name = f"{stem}_{_suffix_for(target)}" + (f".{ext}" if ext else "")
            item.new_name = name
    return items


# ------------------------------------------------------------------ 元に戻すための控え

_session_dir = None


def backup_dir():
    """このソフトを開いている間だけ使う控えのフォルダー（閉じるときに消す）。"""
    global _session_dir
    if _session_dir is None or not os.path.isdir(_session_dir):
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        root = os.path.join(base, "kiwami", "undo")
        os.makedirs(root, mode=0o700, exist_ok=True)
        _cleanup_old(root)
        _session_dir = tempfile.mkdtemp(prefix="session-", dir=root)
    return _session_dir


def _cleanup_old(root, days=7):
    """前に強制終了したときなどに残った古い控えを片付ける。"""
    limit = time.time() - days * 86400
    for name in os.listdir(root):
        path = os.path.join(root, name)
        try:
            if os.path.isdir(path) and os.path.getmtime(path) < limit:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def remove_session_backups():
    global _session_dir
    if _session_dir:
        shutil.rmtree(_session_dir, ignore_errors=True)
        _session_dir = None


@dataclass
class ContentOp:
    """中身を書き換えた記録。元の中身は控えのファイルにある。"""
    path: str
    backup: str
    after: tuple  # 書き換えたあとの (実体の番号, 大きさ, 更新日時)

    def describe(self):
        return f"文字コードの変換（{os.path.basename(self.path)}）"

    def check(self, force=False):
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            raise UndoError(f"「{os.path.basename(self.path)}」が見つかりません")
        if not os.path.exists(self.backup):
            raise UndoError("元の中身の控えが見つかりません")
        if (st.st_ino, st.st_size, st.st_mtime_ns) != self.after and not force:
            raise UndoConflict("変換したあとで、ファイルがさらに書き換えられています")

    def undo(self, force=False):
        self.check(force)
        return self.apply_undo()

    def apply_undo(self):
        _replace_content(self.path, _read(self.backup))
        return self.path

    def relocate(self, old, new):
        self.path = _relocated(self.path, old, new)


@dataclass
class CreatedOp:
    """新しく作ったファイルの記録（元に戻すとゴミ箱ではなく消す。作ったばかりのものなので）。"""
    path: str
    after: tuple

    def describe(self):
        return f"文字コードを変えて保存（{os.path.basename(self.path)}）"

    def check(self, force=False):
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            raise UndoError(f"「{os.path.basename(self.path)}」が見つかりません")
        if (st.st_ino, st.st_size, st.st_mtime_ns) != self.after and not force:
            raise UndoConflict("保存したあとで、ファイルが書き換えられています")

    def undo(self, force=False):
        self.check(force)
        return self.apply_undo()

    def apply_undo(self):
        os.remove(self.path)
        return self.path

    def relocate(self, old, new):
        self.path = _relocated(self.path, old, new)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _identity(path):
    st = os.lstat(path)
    return st.st_ino, st.st_size, st.st_mtime_ns


def _replace_content(path, data):
    """一時ファイルに書いてから置き換える。属性（パーミッション）は元のまま。"""
    st = os.stat(path)
    folder = os.path.dirname(path)
    temp = os.path.join(folder, f".{os.path.basename(path)}.kiwami-{secrets.token_hex(3)}.tmp")
    try:
        with open(temp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, stat.S_IMODE(st.st_mode))
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def apply(items):
    """計算した結果どおりに書き込む。([操作], {元のパス: 書いたパス}, [(パス, 理由)]) を返す。"""
    ops, written, failed = [], {}, []
    for item in items:
        if not item.ok or (item.note == "変わりません" and not item.new_name):
            continue
        try:
            if item.new_name:
                folder = os.path.dirname(item.path)
                target = os.path.join(folder, item.new_name)
                temp = os.path.join(folder, f".{item.new_name}.kiwami-{secrets.token_hex(3)}.tmp")
                with open(temp, "xb") as f:
                    f.write(item.data)
                try:
                    os.chmod(temp, stat.S_IMODE(os.stat(item.path).st_mode))
                    rename_no_replace(temp, target)
                except BaseException:
                    os.remove(temp)
                    raise
                ops.append(CreatedOp(target, _identity(target)))
                written[item.path] = target
            else:
                backup = os.path.join(backup_dir(), secrets.token_hex(8))
                shutil.copyfile(item.path, backup)
                _replace_content(item.path, item.data)
                ops.append(ContentOp(item.path, backup, _identity(item.path)))
                written[item.path] = item.path
        except FileExistsError:
            failed.append((item.path, f"「{item.new_name}」がすでにあります"))
        except OSError as e:
            failed.append((item.path, e.strerror or str(e)))
    return ops, written, failed
