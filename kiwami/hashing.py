"""ハッシュ値・2つのファイルの比較・同じ中身のファイル探し。

どれも大きなファイルを少しずつ読むので、メモリを使いすぎない。
progress(割合, 説明) と cancel（threading.Event）を受け取り、途中で止められる。
"""

import hashlib
import os
import stat
from dataclasses import dataclass, field

CHUNK = 1024 * 1024
ALGORITHMS = ["sha256", "sha1", "md5", "sha512"]
DISPLAY = {"sha256": "SHA-256", "sha1": "SHA-1", "md5": "MD5", "sha512": "SHA-512"}
HEX_LENGTH = {"md5": 32, "sha1": 40, "sha256": 64, "sha512": 128}


class Cancelled(Exception):
    pass


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _noop(*_):
    pass


# ------------------------------------------------------------------ ハッシュ値

def hash_file(path, algorithms=ALGORITHMS, progress=_noop, cancel=None, done=0, total=0):
    """1回読むだけで、いくつかのハッシュ値をまとめて計算する。{名前: 16進} を返す。"""
    hashers = {a: hashlib.new(a) for a in algorithms}
    with open(path, "rb") as f:
        while True:
            _check(cancel)
            chunk = f.read(CHUNK)
            if not chunk:
                break
            for h in hashers.values():
                h.update(chunk)
            done += len(chunk)
            if total:
                progress(min(done / total, 1.0), os.path.basename(path))
    return {a: h.hexdigest() for a, h in hashers.items()}


def hash_files(paths, progress=_noop, cancel=None):
    """[(パス, {名前: 16進} または エラーの文), ...] を返す。"""
    sizes = {}
    for p in paths:
        try:
            sizes[p] = os.path.getsize(p)
        except OSError:
            sizes[p] = 0
    total = sum(sizes.values()) or 1
    done = 0
    results = []
    for p in paths:
        try:
            results.append((p, hash_file(p, progress=progress, cancel=cancel, done=done, total=total)))
        except OSError as e:
            results.append((p, e.strerror or str(e)))
        done += sizes[p]
    return results


def normalize_hash(text):
    """貼り付けた値から空白や「sha256:」などを取り除き、小文字の16進だけにする。"""
    text = text.strip().lower()
    for prefix in ("sha256:", "sha1:", "md5:", "sha512:"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    # 「ハッシュ値  ファイル名」（sha256sum の形）なら先頭だけ使う
    text = text.split()[0] if text.split() else ""
    return text if all(c in "0123456789abcdef" for c in text) else ""


def match_hash(expected, hashes):
    """貼り付けた値と合う方式の名前を返す。合わなければ ""（長さから方式も推し量る）。"""
    value = normalize_hash(expected)
    if not value:
        return ""
    for name, hexdigest in hashes.items():
        if value == hexdigest:
            return name
    return ""


def guess_algorithm(expected):
    value = normalize_hash(expected)
    for name, length in HEX_LENGTH.items():
        if len(value) == length:
            return name
    return ""


# ------------------------------------------------------------------ 2つのファイルの比較

@dataclass
class Comparison:
    same: bool
    size_a: int
    size_b: int
    first_diff: int | None = None  # 最初に違う位置（バイト）。同じなら None


def compare_files(a, b, progress=_noop, cancel=None):
    size_a, size_b = os.path.getsize(a), os.path.getsize(b)
    total = max(size_a, size_b) or 1
    pos = 0
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            _check(cancel)
            ca, cb = fa.read(CHUNK), fb.read(CHUNK)
            if ca != cb:
                n = min(len(ca), len(cb))
                for i in range(n):
                    if ca[i] != cb[i]:
                        return Comparison(False, size_a, size_b, pos + i)
                return Comparison(False, size_a, size_b, pos + n)  # 片方が先に終わった
            if not ca:
                return Comparison(True, size_a, size_b)
            pos += len(ca)
            progress(min(pos / total, 1.0), "")


# ------------------------------------------------------------------ 同じ中身のファイル探し

@dataclass
class DuplicateGroup:
    size: int
    sha256: str
    paths: list = field(default_factory=list)

    @property
    def wasted(self):
        """1つ残して消したときに空く大きさ。"""
        return self.size * (len(self.paths) - 1)


def collect_files(roots, limit=200000, cancel=None):
    """フォルダー（サブフォルダーも）とファイルから、ふつうのファイルを集める。リンクはたどらない。"""
    found = []
    seen = set()
    for root in roots:
        try:
            st = os.lstat(root)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            if root not in seen:
                seen.add(root)
                found.append(root)
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            _check(cancel)
            dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
            for name in filenames:
                full = os.path.join(dirpath, name)
                if full in seen or os.path.islink(full):
                    continue
                seen.add(full)
                found.append(full)
                if len(found) >= limit:
                    return found
    return found


def _head_hash(path, size=64 * 1024):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read(size)).hexdigest()


def find_duplicates(paths, progress=_noop, cancel=None, min_size=1):
    """中身がまったく同じファイルの組を探す。

    1. 大きさが同じものだけを候補にする（ほとんどのファイルはここで外れる）
    2. 先頭 64KB のハッシュが同じものに絞る
    3. 全体の SHA-256 が同じものを「同じ中身」とする
    同じファイルへの別名（ハードリンク）は1つとして数える。空のファイルは含めない。
    """
    by_size = {}
    inodes = set()
    for i, p in enumerate(paths):
        if i % 500 == 0:
            _check(cancel)
            progress(0.05 * i / max(len(paths), 1), "大きさを比べています")
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size < min_size:
            continue
        key = (st.st_dev, st.st_ino)
        if key in inodes:
            continue  # ハードリンク（同じファイル）
        inodes.add(key)
        by_size.setdefault(st.st_size, []).append(p)
    candidates = [g for g in by_size.values() if len(g) > 1]

    by_head = []
    count = sum(len(g) for g in candidates) or 1
    n = 0
    for group in candidates:
        heads = {}
        for p in group:
            _check(cancel)
            n += 1
            progress(0.05 + 0.25 * n / count, "先頭を比べています")
            try:
                heads.setdefault(_head_hash(p), []).append(p)
            except OSError:
                continue
        by_head.extend(g for g in heads.values() if len(g) > 1)

    total_bytes = sum(os.path.getsize(g[0]) * len(g) for g in by_head) or 1
    done = 0
    result = []
    for group in by_head:
        full = {}
        size = os.path.getsize(group[0])
        for p in group:
            _check(cancel)
            try:
                digest = hash_file(p, ["sha256"], cancel=cancel)["sha256"]
            except OSError:
                continue
            full.setdefault(digest, []).append(p)
            done += size
            progress(0.30 + 0.70 * done / total_bytes, os.path.basename(p))
        for digest, same in full.items():
            if len(same) > 1:
                result.append(DuplicateGroup(size, digest, sorted(same)))
    result.sort(key=lambda g: (-g.wasted, g.paths[0]))
    return result
