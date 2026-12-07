"""大きなファイルの分割と結合。

分割すると「名前.001」「名前.002」… ができる（7-Zip や HJSplit と同じ形なので、
Windows の人にもそのまま渡せる）。あわせて「名前.sha256」（元のファイルのチェック用の値）
を作り、結合したときに元どおりに戻ったかを確かめる。
"""

import hashlib
import os
import re
import secrets
from dataclasses import dataclass, field

from .fileops import rename_no_replace

CHUNK = 1024 * 1024
MB = 1024 * 1024

PRESETS = [
    ("10mb", "10 MB（小さめのメール添付）", 10 * MB),
    ("25mb", "25 MB（Gmail の添付）", 25 * MB),
    ("100mb", "100 MB", 100 * MB),
    ("700mb", "700 MB（CD-R）", 700 * MB),
    ("fat32", "4 GB 弱（FAT32 の USB メモリ）", 4 * 1024 * MB - 1),
    ("dvd", "4.37 GB（DVD-R）", 4_700_000_000 - 12 * MB),
    ("custom", "大きさを指定（MB）", None),
    ("count", "個数で分ける", None),
]

_PIECE = re.compile(r"^(?P<stem>.+)\.(?P<num>\d{3,})$")


class SplitError(Exception):
    pass


class Cancelled(Exception):
    pass


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def piece_name(name, n, width=3):
    return f"{name}.{n:0{width}d}"


def split_file(path, piece_size, dest=None, progress=None, cancel=None, write_checksum=True):
    """path を piece_size バイトごとに分ける。作ったファイルのパスの一覧を返す。

    同じ名前の分割ファイルがすでにあるときは、何も作らずに SplitError にする。
    途中で失敗・中止したら、作りかけのものは全部消す。
    """
    progress = progress or (lambda *a: None)
    size = os.path.getsize(path)
    if piece_size <= 0:
        raise SplitError("分ける大きさが正しくありません")
    count = max(1, -(-size // piece_size))
    if count < 2:
        raise SplitError("この大きさなら分ける必要はありません（1つに収まります）")
    if count > 9999:
        raise SplitError("分ける数が多すぎます（9999 個まで）。もっと大きな単位にしてください")
    width = max(3, len(str(count)))
    dest = dest or os.path.dirname(os.path.abspath(path))
    name = os.path.basename(path)
    targets = [os.path.join(dest, piece_name(name, i, width)) for i in range(1, count + 1)]
    checksum_path = os.path.join(dest, f"{name}.sha256")
    taken = [t for t in targets + ([checksum_path] if write_checksum else []) if os.path.lexists(t)]
    if taken:
        raise SplitError(f"「{os.path.basename(taken[0])}」がすでにあるため、分けませんでした")

    token = secrets.token_hex(3)
    temps = []
    made = []
    digest = hashlib.sha256()
    done = 0
    try:
        with open(path, "rb") as src:
            for i, target in enumerate(targets):
                temp = os.path.join(dest, f".{os.path.basename(target)}.kiwami-{token}.part")
                temps.append(temp)
                left = piece_size
                with open(temp, "xb") as out:
                    while left > 0:
                        _check(cancel)
                        chunk = src.read(min(CHUNK, left))
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        left -= len(chunk)
                        done += len(chunk)
                        progress(done / size if size else 1.0, os.path.basename(target))
        for temp, target in zip(temps, targets):
            rename_no_replace(temp, target)
            made.append(target)
        if write_checksum:
            with open(checksum_path, "x", encoding="utf-8") as f:
                f.write(f"{digest.hexdigest()}  {name}\n")
            made.append(checksum_path)
    except BaseException:
        for p in temps + made:
            try:
                os.remove(p)
            except OSError:
                pass
        raise
    return made


@dataclass
class Series:
    """結合する分割ファイルのそろい。"""
    folder: str
    name: str  # 結合したあとの名前（.001 を除いたもの）
    pieces: list = field(default_factory=list)
    missing: list = field(default_factory=list)  # 足りない番号
    checksum: str = ""  # 名前.sha256 に書かれた値（なければ ""）

    @property
    def total_size(self):
        return sum(os.path.getsize(p) for p in self.pieces)


def is_piece(path):
    return bool(_PIECE.match(os.path.basename(path)))


def find_series(path):
    """分割ファイルの1つから、そろい全体を探す。"""
    m = _PIECE.match(os.path.basename(path))
    if not m:
        raise SplitError("「名前.001」のような分割ファイルではありません")
    stem = m.group("stem")
    folder = os.path.dirname(os.path.abspath(path))
    numbers = {}
    for entry in os.listdir(folder):
        m2 = _PIECE.match(entry)
        if m2 and m2.group("stem") == stem:
            numbers[int(m2.group("num"))] = os.path.join(folder, entry)
    if not numbers:
        raise SplitError("分割ファイルが見つかりません")
    last = max(numbers)
    missing = [n for n in range(1, last + 1) if n not in numbers]
    series = Series(folder, stem, [numbers[n] for n in sorted(numbers)], missing)
    checksum_file = os.path.join(folder, f"{stem}.sha256")
    try:
        with open(checksum_file, encoding="utf-8") as f:
            first = f.read().split()
        if first and len(first[0]) == 64:
            series.checksum = first[0].lower()
    except (OSError, UnicodeDecodeError):
        pass
    return series


def join_series(series, dest=None, progress=None, cancel=None):
    """分割ファイルをつないで元に戻す。(作ったパス, チェック結果) を返す。

    チェック結果は True（元どおり）、False（違う）、None（チェック用の値がない）。
    """
    progress = progress or (lambda *a: None)
    if series.missing:
        shown = "、".join(f"{n:03d}" for n in series.missing[:10])
        raise SplitError(f"足りない番号があります：{shown}")
    from .packer import unique_path  # 循環を避けるため

    dest = dest or series.folder
    total = series.total_size or 1
    temp = os.path.join(dest, f".{series.name}.kiwami-{secrets.token_hex(3)}.part")
    digest = hashlib.sha256()
    done = 0
    try:
        with open(temp, "xb") as out:
            for piece in series.pieces:
                with open(piece, "rb") as src:
                    while True:
                        _check(cancel)
                        chunk = src.read(CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        progress(done / total, os.path.basename(piece))
        verified = None
        if series.checksum:
            verified = digest.hexdigest() == series.checksum
        while True:
            final = unique_path(dest, series.name, False)
            try:
                rename_no_replace(temp, final)
                break
            except FileExistsError:
                continue
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise
    return final, verified
