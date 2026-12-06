"""写真に記録された撮影日時（EXIF）を読む。JPEG と TIFF 系（DNG など）に対応。

追加のライブラリを使わず、必要なところだけを自分で読む。
読めないとき・記録がないときは None を返す（エラーにはしない）。
"""

import struct
from datetime import datetime

READ_LIMIT = 512 * 1024  # 先頭からこれだけ読めば、ほとんどの写真で足りる

TAG_EXIF_IFD = 0x8769
TAG_DATETIME = 0x0132  # ファイルを変更した日時（撮影日時がないときの代わり）
TAG_DATETIME_ORIGINAL = 0x9003  # 撮影日時
TAG_DATETIME_DIGITIZED = 0x9004


def taken_at(path):
    try:
        with open(path, "rb") as f:
            head = f.read(READ_LIMIT)
    except OSError:
        return None
    tiff = _tiff_block(head)
    if tiff is None:
        return None
    try:
        return _datetime_from_tiff(tiff)
    except (struct.error, IndexError, ValueError):
        return None


def _tiff_block(data):
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return data  # TIFF そのもの
    if data[:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker in (0xD9, 0xDA):  # 画像の終わり・画像データの始まり
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if marker == 0xE1 and data[pos + 4:pos + 10] == b"Exif\x00\x00":
            return data[pos + 10:pos + 2 + length]
        pos += 2 + length
    return None


def _datetime_from_tiff(t):
    endian = "<" if t[:2] == b"II" else ">"
    ifd0 = struct.unpack(endian + "I", t[4:8])[0]
    tags0 = _read_ifd(t, ifd0, endian)
    found = {}
    if TAG_EXIF_IFD in tags0:
        exif_offset = _int_value(t, tags0[TAG_EXIF_IFD], endian)
        if exif_offset:
            found.update(_read_ifd(t, exif_offset, endian))
    for tag in (TAG_DATETIME_ORIGINAL, TAG_DATETIME_DIGITIZED):
        if tag in found:
            value = _parse(_ascii_value(t, found[tag], endian))
            if value:
                return value
    if TAG_DATETIME in tags0:
        return _parse(_ascii_value(t, tags0[TAG_DATETIME], endian))
    return None


def _read_ifd(t, offset, endian):
    """IFD（項目の一覧）を {タグ: (型, 個数, 値の場所)} にする。"""
    if offset <= 0 or offset + 2 > len(t):
        return {}
    count = struct.unpack(endian + "H", t[offset:offset + 2])[0]
    tags = {}
    for i in range(min(count, 512)):
        entry = offset + 2 + i * 12
        if entry + 12 > len(t):
            break
        tag, typ, n = struct.unpack(endian + "HHI", t[entry:entry + 8])
        tags[tag] = (typ, n, entry + 8)
    return tags


def _int_value(t, item, endian):
    typ, n, where = item
    if typ == 4:  # LONG
        return struct.unpack(endian + "I", t[where:where + 4])[0]
    if typ == 3:  # SHORT
        return struct.unpack(endian + "H", t[where:where + 2])[0]
    return 0


def _ascii_value(t, item, endian):
    typ, n, where = item
    if typ != 2 or n == 0:
        return ""
    if n <= 4:
        raw = t[where:where + n]
    else:
        offset = struct.unpack(endian + "I", t[where:where + 4])[0]
        raw = t[offset:offset + n]
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


def _parse(text):
    """"2026:12:06 14:30:12" → datetime。0 埋めだけの日時などは None。"""
    if not text or text.startswith("0000"):
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None
