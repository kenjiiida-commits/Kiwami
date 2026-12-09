"""フォルダーの中身の集計（種類ごとの数と容量、拡張子の食い違い、大きいファイル）。"""

import heapq
import os
from dataclasses import dataclass, field

from . import archive
from .detect import MISMATCH, NOEXT, OK_TEXT, inspect

CATEGORIES = [
    ("image", "写真・画像"),
    ("video", "動画"),
    ("audio", "音楽・音声"),
    ("document", "文書（PDF・Office など）"),
    ("text", "テキスト"),
    ("archive", "圧縮ファイル"),
    ("program", "プログラム・インストーラー"),
    ("empty", "空のファイル"),
    ("other", "その他"),
]
CATEGORY_NAMES = dict(CATEGORIES)

_DOC_WORDS = ("pdf", "msword", "ms-excel", "ms-powerpoint", "officedocument", "opendocument", "rtf",
              "epub", "ms-office", "encrypted", "vnd.visio", "x-hwp", "postscript")
_PROGRAM_WORDS = ("x-executable", "x-sharedlib", "x-pie-executable", "x-dosexec", "x-msdownload",
                  "debian.binary-package", "x-msi", "x-rpm", "x-iso9660-appimage", "x-ms-installer",
                  "vnd.microsoft.portable-executable", "x-mach-binary", "java-archive")


def classify(info):
    mime = info.mime or ""
    if info.size == 0 or mime == "inode/x-empty":
        return "empty"
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if any(w in mime for w in _PROGRAM_WORDS):
        return "program"
    if any(w in mime for w in _DOC_WORDS):
        return "document"
    if mime.startswith("text/") or info.status == OK_TEXT:
        return "text"
    if archive.is_archive(mime) or mime in ("application/x-rar", "application/vnd.rar", "application/x-lzh-compressed",
                                            "application/x-cpio", "application/vnd.ms-cab-compressed"):
        return "archive"
    return "other"


def is_mismatch(info):
    return info.status == MISMATCH and bool(info.suggestions) and info.suggestions[0] != ""


def is_noext_fixable(info):
    return info.status == NOEXT and bool(info.suggestions) and info.suggestions[0] != ""


@dataclass
class FolderStats:
    folder: str
    files: int = 0
    dirs: int = 0
    total: int = 0
    cats: dict = field(default_factory=dict)  # 種類 → [個数, 容量, [パス…]]
    mismatches: list = field(default_factory=list)
    noext: list = field(default_factory=list)
    largest: list = field(default_factory=list)  # [(大きさ, パス)] 大きい順
    oldest: tuple | None = None  # (日時, パス)
    newest: tuple | None = None
    unreadable: int = 0
    links: int = 0
    stopped: bool = False  # 途中でやめた・上限に達した

    def rows(self):
        """[(種類キー, 名前, 個数, 容量, 割合)] 容量の大きい順。"""
        out = []
        for key, name in CATEGORIES:
            if key in self.cats:
                count, size, _ = self.cats[key]
                share = size / self.total if self.total else 0
                out.append((key, name, count, size, share))
        out.sort(key=lambda r: (-r[3], -r[2]))
        return out

    def paths_of(self, key):
        return list(self.cats.get(key, (0, 0, []))[2])


def scan(folder, db=None, progress=None, cancel=None, limit=200000, top=20):
    stats = FolderStats(folder=os.path.abspath(folder))
    heap = []
    for root, dirs, files in os.walk(folder, onerror=lambda e: _count_error(stats)):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(root, d)))
        stats.dirs += len(dirs)
        for name in sorted(files):
            if cancel is not None and cancel.is_set():
                stats.stopped = True
                return _finish(stats, heap)
            if stats.files >= limit:
                stats.stopped = True
                return _finish(stats, heap)
            path = os.path.join(root, name)
            if os.path.islink(path):
                stats.links += 1
                continue
            info = inspect(path, db)
            if info.error or info.kind != "file":
                stats.unreadable += 1
                continue
            stats.files += 1
            stats.total += info.size
            key = classify(info)
            entry = stats.cats.setdefault(key, [0, 0, []])
            entry[0] += 1
            entry[1] += info.size
            entry[2].append(path)
            if is_mismatch(info):
                stats.mismatches.append(path)
            elif is_noext_fixable(info):
                stats.noext.append(path)
            if len(heap) < top:
                heapq.heappush(heap, (info.size, path))
            elif info.size > heap[0][0]:
                heapq.heapreplace(heap, (info.size, path))
            if info.mtime:
                if stats.oldest is None or info.mtime < stats.oldest[0]:
                    stats.oldest = (info.mtime, path)
                if stats.newest is None or info.mtime > stats.newest[0]:
                    stats.newest = (info.mtime, path)
            if progress is not None and stats.files % 50 == 0:
                progress(None, f"{stats.files:,} 個目：{name}")
    return _finish(stats, heap)


def _count_error(stats):
    stats.unreadable += 1


def _finish(stats, heap):
    stats.largest = sorted(heap, reverse=True)
    return stats


def report_text(stats, size_fmt):
    """コピー用の文章。"""
    lines = [f"フォルダー：{stats.folder}",
             f"ファイル {stats.files:,} 個・フォルダー {stats.dirs:,} 個・合計 {size_fmt(stats.total)}"]
    if stats.stopped:
        lines.append("（途中までの集計です）")
    lines.append("")
    for _, name, count, size, share in stats.rows():
        lines.append(f"{name}\t{count:,} 個\t{size_fmt(size)}\t{share * 100:.1f}%")
    lines.append("")
    lines.append(f"拡張子が中身と違うもの：{len(stats.mismatches):,} 個")
    lines.append(f"拡張子がないもの（付けられるもの）：{len(stats.noext):,} 個")
    if stats.oldest:
        lines.append(f"いちばん古い更新日時：{stats.oldest[0]:%Y-%m-%d}（{os.path.basename(stats.oldest[1])}）")
    if stats.newest:
        lines.append(f"いちばん新しい更新日時：{stats.newest[0]:%Y-%m-%d}（{os.path.basename(stats.newest[1])}）")
    if stats.largest:
        lines.append("")
        lines.append("大きいファイル：")
        for size, path in stats.largest[:10]:
            lines.append(f"  {size_fmt(size)}\t{os.path.relpath(path, stats.folder)}")
    return "\n".join(lines)


