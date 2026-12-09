"""写真・動画の詳しい情報（撮影日時・カメラ・露出・撮影場所・長さ・解像度）を読む。

- JPEG・TIFF 系：EXIF
- HEIC・HEIF・AVIF（iPhone の写真など）：中に入っている EXIF
- MP4・MOV（スマホの動画など）：mvhd・tkhd と、iPhone の作成日時・位置
- それ以外の動画（MKV・WebM・AVI など）：ffprobe があればそれで読む

追加のライブラリは使わず、必要なところだけを自分で読む。読めないときは None を返す。
"""

import json
import os
import shutil
import struct
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

READ_LIMIT = 512 * 1024
_EPOCH_1904 = datetime(1904, 1, 1, tzinfo=timezone.utc)


@dataclass
class MediaInfo:
    kind: str  # "photo" / "video"
    taken: datetime | None = None
    taken_label: str = "撮影日時"
    make: str = ""
    model: str = ""
    lens: str = ""
    software: str = ""
    width: int = 0
    height: int = 0
    orientation: int = 0
    exposure: str = ""
    fnumber: str = ""
    iso: str = ""
    focal: str = ""
    lat: float | None = None
    lon: float | None = None
    altitude: float | None = None
    duration: float | None = None  # 秒
    source: str = ""  # どこから読んだか（説明用）

    @property
    def camera(self):
        if self.model and self.make and self.model.lower().startswith(self.make.lower().split()[0]):
            return self.model
        return " ".join(x for x in (self.make, self.model) if x)

    @property
    def has_location(self):
        return self.lat is not None and self.lon is not None

    def summary(self):
        parts = []
        if self.taken:
            parts.append(self.taken.strftime("%Y-%m-%d %H:%M"))
        if self.kind == "video" and self.duration:
            parts.append(format_duration(self.duration))
        if self.camera:
            parts.append(self.camera)
        if self.width and self.height:
            parts.append(f"{self.width}×{self.height}")
        if self.has_location:
            parts.append("場所の記録あり")
        return "・".join(parts)

    def rows(self):
        """詳しい情報の窓に出す（見出し, 値）の並び。"""
        rows = []
        if self.taken:
            rows.append((self.taken_label, self.taken.strftime("%Y-%m-%d %H:%M:%S")))
        if self.kind == "video" and self.duration:
            rows.append(("長さ", format_duration(self.duration)))
        if self.width and self.height:
            rows.append(("大きさ（画素）", f"{self.width} × {self.height}"))
        if self.camera:
            rows.append(("カメラ", self.camera))
        if self.lens:
            rows.append(("レンズ", self.lens))
        if self.exposure:
            rows.append(("シャッター速度", self.exposure))
        if self.fnumber:
            rows.append(("絞り", self.fnumber))
        if self.iso:
            rows.append(("ISO 感度", self.iso))
        if self.focal:
            rows.append(("焦点距離", self.focal))
        if self.has_location:
            text = f"北緯 {self.lat:.6f}" if self.lat >= 0 else f"南緯 {-self.lat:.6f}"
            text += f"　東経 {self.lon:.6f}" if self.lon >= 0 else f"　西経 {-self.lon:.6f}"
            if self.altitude is not None:
                text += f"　高さ {self.altitude:.0f} m"
            rows.append(("撮影場所", text))
        if self.software:
            rows.append(("ソフト", self.software))
        return rows

    def map_url(self):
        if not self.has_location:
            return ""
        return f"https://maps.gsi.go.jp/#16/{self.lat:.6f}/{self.lon:.6f}/"


def format_duration(seconds):
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def taken_at(path):
    """撮影日時（写真）または作成日時（動画）。分からなければ None。"""
    info = read(path)
    return info.taken if info else None


def capture_time(path):
    """ファイルの日時合わせに使う撮影日時（写真）・作成日時（動画）。
    写真の「変更日時」しか記録がないものや、ありえない日時は None。"""
    info = read(path)
    if info is None or info.taken is None or info.taken_label == "日時（変更日時）":
        return None
    if not (1970 < info.taken.year < 2100):
        return None
    return info.taken


def plan_file_times(paths, when=capture_time):
    """[(パス, 今の更新日時, 撮影日時 or None)]。撮影日時がないものは None のまま返す。"""
    plan = []
    for path in paths:
        try:
            current = datetime.fromtimestamp(os.lstat(path).st_mtime)
        except (OSError, ValueError, OverflowError):
            continue
        plan.append((path, current, when(path)))
    return plan


def mtime_ns(dt):
    """日時（この PC の時刻として）→ ナノ秒。秒より細かいところは 0。"""
    return int(dt.timestamp()) * 1_000_000_000


def read(path):
    try:
        with open(path, "rb") as f:
            head = f.read(64)
    except OSError:
        return None
    try:
        if head[:2] == b"\xff\xd8" or head[:4] in (b"II*\x00", b"MM\x00*"):
            return _read_exif_file(path)
        if head[4:8] == b"ftyp":
            brand = head[8:12]
            if brand in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis"):
                return _read_heif(path)
            return _read_mp4(path) or _read_ffprobe(path)
        if head[4:8] in (b"moov", b"mdat", b"wide", b"free"):  # 古い QuickTime
            return _read_mp4(path) or _read_ffprobe(path)
        if head[:4] == b"\x1a\x45\xdf\xa3" or (head[:4] == b"RIFF" and head[8:12] == b"AVI "):
            return _read_ffprobe(path)  # MKV・WebM・AVI
    except (struct.error, IndexError, ValueError, OSError):
        return None
    return None


# ------------------------------------------------------------------ EXIF（TIFF の形）

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 11: 4, 12: 8}


class _Tiff:
    def __init__(self, data):
        self.t = data
        self.e = "<" if data[:2] == b"II" else ">"

    def ifd(self, offset):
        t, e = self.t, self.e
        if offset <= 0 or offset + 2 > len(t):
            return {}
        count = struct.unpack(e + "H", t[offset:offset + 2])[0]
        tags = {}
        for i in range(min(count, 512)):
            entry = offset + 2 + i * 12
            if entry + 12 > len(t):
                break
            tag, typ, n = struct.unpack(e + "HHI", t[entry:entry + 8])
            tags[tag] = (typ, n, entry + 8)
        return tags

    def raw(self, item):
        typ, n, where = item
        size = _TYPE_SIZE.get(typ, 1) * n
        if size <= 4:
            return self.t[where:where + size]
        offset = struct.unpack(self.e + "I", self.t[where:where + 4])[0]
        return self.t[offset:offset + size]

    def value(self, item):
        typ, n, _ = item
        raw = self.raw(item)
        e = self.e
        if typ == 2:
            return raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        if typ in (1, 7):
            return list(raw)
        if typ == 3:
            return list(struct.unpack(e + f"{len(raw) // 2}H", raw[:len(raw) // 2 * 2]))
        if typ in (4, 9):
            fmt = "I" if typ == 4 else "i"
            return list(struct.unpack(e + f"{len(raw) // 4}{fmt}", raw[:len(raw) // 4 * 4]))
        if typ in (5, 10):
            fmt = "I" if typ == 5 else "i"
            nums = struct.unpack(e + f"{len(raw) // 4}{fmt}", raw[:len(raw) // 8 * 8])
            return [(nums[i], nums[i + 1]) for i in range(0, len(nums), 2)]
        if typ in (11, 12):  # 小数（カメラではなくソフトが書いたもの）
            size = 4 if typ == 11 else 8
            fmt = "f" if typ == 11 else "d"
            nums = struct.unpack(e + f"{len(raw) // size}{fmt}", raw[:len(raw) // size * size])
            return [(x, 1.0) for x in nums]  # 分数と同じ形にそろえる
        return None


def _rational(v):
    if not v:
        return None
    num, den = v[0]
    return num / den if den else None


def _parse_exif_date(text):
    if not text or text.startswith("0000"):
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _gps(t, ifd):
    def coord(ref_tag, val_tag):
        if val_tag not in ifd:
            return None
        parts = t.value(ifd[val_tag])
        if not parts or len(parts) < 3 or any(d == 0 for _, d in parts):
            return None
        deg = parts[0][0] / parts[0][1] + parts[1][0] / parts[1][1] / 60 + parts[2][0] / parts[2][1] / 3600
        ref = t.value(ifd[ref_tag]) if ref_tag in ifd else ""
        return -deg if ref in ("S", "W") else deg

    lat, lon = coord(1, 2), coord(3, 4)
    alt = _rational(t.value(ifd[6])) if 6 in ifd else None
    if alt is not None and 5 in ifd and (t.value(ifd[5]) or [0])[0] == 1:
        alt = -alt
    if lat == 0 and lon == 0:
        return None, None, None  # 0,0 は記録がないのと同じ
    return lat, lon, alt


def parse_exif(tiff_bytes, info):
    """TIFF の形の EXIF から info を埋める。"""
    t = _Tiff(tiff_bytes)
    ifd0 = t.ifd(struct.unpack(t.e + "I", tiff_bytes[4:8])[0])
    exif = t.ifd(t.value(ifd0[0x8769])[0]) if 0x8769 in ifd0 else {}
    gps = t.ifd(t.value(ifd0[0x8825])[0]) if 0x8825 in ifd0 else {}

    def text(ifd, tag):
        return t.value(ifd[tag]) if tag in ifd else ""

    for tag in (0x9003, 0x9004):
        when = _parse_exif_date(text(exif, tag))
        if when:
            info.taken = when
            break
    if info.taken is None:
        info.taken = _parse_exif_date(text(ifd0, 0x0132))
        if info.taken:
            info.taken_label = "日時（変更日時）"
    info.make = text(ifd0, 0x010F)
    info.model = text(ifd0, 0x0110)
    info.software = text(ifd0, 0x0131)
    info.lens = text(exif, 0xA434)
    if 0x0112 in ifd0:
        info.orientation = (t.value(ifd0[0x0112]) or [0])[0]
    for tag_w, tag_h, ifd in ((0xA002, 0xA003, exif), (0x0100, 0x0101, ifd0)):
        if tag_w in ifd and tag_h in ifd and not info.width:
            info.width = (t.value(ifd[tag_w]) or [0])[0]
            info.height = (t.value(ifd[tag_h]) or [0])[0]
    if 0x829A in exif:
        v = (t.value(exif[0x829A]) or [(0, 0)])[0]
        if v[1]:
            sec = v[0] / v[1]
            info.exposure = f"1/{round(1 / sec)} 秒" if 0 < sec < 1 else f"{sec:g} 秒"
    if 0x829D in exif:
        f = _rational(t.value(exif[0x829D]))
        if f:
            info.fnumber = f"F{f:.1f}".replace(".0", "")
    if 0x8827 in exif:
        info.iso = str((t.value(exif[0x8827]) or [""])[0])
    if 0x920A in exif:
        mm = _rational(t.value(exif[0x920A]))
        if mm:
            info.focal = f"{mm:g} mm"
            if 0xA405 in exif:
                eq = (t.value(exif[0xA405]) or [0])[0]
                if eq:
                    info.focal += f"（35mm 換算 {eq} mm）"
    if gps:
        info.lat, info.lon, info.altitude = _gps(t, gps)
    if info.orientation in (5, 6, 7, 8) and info.width and info.height:
        info.width, info.height = info.height, info.width  # 縦向きの写真
    return info


def _read_exif_file(path):
    from .exifdate import _tiff_block

    with open(path, "rb") as f:
        head = f.read(READ_LIMIT)
    tiff = _tiff_block(head)
    info = MediaInfo("photo", source="EXIF")
    if tiff is None:
        return info
    return parse_exif(tiff, info)


# ------------------------------------------------------------------ ISO の箱（HEIC・MP4）

def _boxes(f, start, end):
    """箱（box）を順に (種類, 中身の始まり, 終わり) で返す。"""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(16)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head[:8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", head[8:16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            return
        yield kind, pos + header, min(pos + size, end)
        pos += size


def _find(f, start, end, kind):
    for k, s, e in _boxes(f, start, end):
        if k == kind:
            return s, e
    return None


def _read_heif(path):
    info = MediaInfo("photo", source="HEIF")
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        meta = _find(f, 0, size, b"meta")
        if meta is None:
            return info
        ms, me = meta[0] + 4, meta[1]  # meta は版・フラグの 4 バイトがある
        exif_id = None
        iinf = _find(f, ms, me, b"iinf")
        if iinf:
            f.seek(iinf[0])
            version = f.read(1)[0]
            count_size = 2 if version == 0 else 4
            first = iinf[0] + 4 + count_size
            for kind, s, e in _boxes(f, first, iinf[1]):
                if kind != b"infe":
                    continue
                f.seek(s)
                v = f.read(1)[0]
                f.seek(s + 4)
                if v >= 2:
                    item_id = struct.unpack(">H" if v == 2 else ">I", f.read(2 if v == 2 else 4))[0]
                    f.read(2)  # protection index
                    if f.read(4) == b"Exif":
                        exif_id = item_id
        info.width, info.height = _heif_size(f, ms, me)
        if exif_id is None:
            return info
        iloc = _find(f, ms, me, b"iloc")
        if not iloc:
            return info
        f.seek(iloc[0])
        version = f.read(1)[0]
        f.read(3)
        b1, b2 = f.read(2)
        offset_size, length_size = b1 >> 4, b1 & 15
        base_size, index_size = b2 >> 4, (b2 & 15) if version in (1, 2) else 0
        count = struct.unpack(">H" if version < 2 else ">I", f.read(2 if version < 2 else 4))[0]

        def num(n):
            return int.from_bytes(f.read(n), "big") if n else 0

        for _ in range(count):
            item_id = num(2 if version < 2 else 4)
            if version in (1, 2):
                num(2)  # construction method
            num(2)  # data reference index
            base = num(base_size)
            extents = num(2)
            found = None
            for _e in range(extents):
                if version in (1, 2) and index_size:
                    num(index_size)
                off, length = num(offset_size), num(length_size)
                if found is None:
                    found = (base + off, length)
            if item_id == exif_id and found:
                f.seek(found[0])
                data = f.read(min(found[1], READ_LIMIT))
                skip = struct.unpack(">I", data[:4])[0]
                tiff = data[4 + skip:]
                if tiff[:4] not in (b"II*\x00", b"MM\x00*"):
                    at = data.find(b"Exif\x00\x00")
                    tiff = data[at + 6:] if at >= 0 else b""
                if tiff:
                    w, h = info.width, info.height
                    parse_exif(tiff, info)
                    if w and h:  # HEIF の大きさ（回転済み）の方が確か
                        info.width, info.height = w, h
                break
    return info


def _heif_size(f, ms, me):
    """主な写真（pitm）の大きさ。切り抜き（clap）と回転（irot）も考える。"""
    primary = None
    pitm = _find(f, ms, me, b"pitm")
    if pitm:
        f.seek(pitm[0])
        v = f.read(1)[0]
        f.read(3)
        primary = struct.unpack(">H" if v == 0 else ">I", f.read(2 if v == 0 else 4))[0]
    iprp = _find(f, ms, me, b"iprp")
    if not iprp:
        return 0, 0
    ipco = _find(f, iprp[0], iprp[1], b"ipco")
    if not ipco:
        return 0, 0
    props = list(_boxes(f, ipco[0], ipco[1]))  # 番号は 1 から
    wanted = None
    ipma = _find(f, iprp[0], iprp[1], b"ipma")
    if ipma and primary is not None:
        f.seek(ipma[0])
        v = f.read(1)[0]
        flags = int.from_bytes(f.read(3), "big")
        count = struct.unpack(">I", f.read(4))[0]
        for _ in range(min(count, 10000)):
            item = struct.unpack(">H" if v < 1 else ">I", f.read(2 if v < 1 else 4))[0]
            n = f.read(1)[0]
            indexes = []
            for _a in range(n):
                if flags & 1:
                    indexes.append(struct.unpack(">H", f.read(2))[0] & 0x7FFF)
                else:
                    indexes.append(f.read(1)[0] & 0x7F)
            if item == primary:
                wanted = indexes
                break
    width = height = 0
    rotate = False
    chosen = [props[i - 1] for i in wanted if 0 < i <= len(props)] if wanted else props
    for kind, s, e in chosen:
        f.seek(s)
        if kind == b"ispe":
            f.read(4)
            w, h = struct.unpack(">II", f.read(8))
            if wanted or w * h > width * height:
                width, height = w, h
    for kind, s, e in chosen if wanted else []:
        f.seek(s)
        if kind == b"clap":
            wn, wd, hn, hd = struct.unpack(">IIII", f.read(16))
            if wd and hd:
                width, height = round(wn / wd), round(hn / hd)
        elif kind == b"irot":
            rotate = bool(f.read(1)[0] & 1)
    return (height, width) if rotate else (width, height)


def _parse_iso6709(text):
    """"+34.6513+135.5065+010.000/" → (34.6513, 135.5065, 10.0)"""
    import re

    m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?", text.strip())
    if not m:
        return None, None, None
    lat, lon = float(m.group(1)), float(m.group(2))
    alt = float(m.group(3)) if m.group(3) else None
    return lat, lon, alt


def _read_mp4(path):
    info = MediaInfo("video", taken_label="作成日時", source="MP4")
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        moov = _find(f, 0, size, b"moov")
        if moov is None:
            return None
        s, e = moov
        mvhd = _find(f, s, e, b"mvhd")
        if mvhd:
            f.seek(mvhd[0])
            version = f.read(1)[0]
            f.read(3)
            if version == 1:
                created, _mod = struct.unpack(">QQ", f.read(16))
                timescale, duration = struct.unpack(">IQ", f.read(12))
            else:
                created, _mod, timescale, duration = struct.unpack(">IIII", f.read(16))
            if created:
                # mvhd は世界標準時（UTC）。このパソコンの時刻に直す
                info.taken = (_EPOCH_1904 + timedelta(seconds=created)).astimezone().replace(tzinfo=None)
            if timescale:
                info.duration = duration / timescale
        for kind, ts, te in _boxes(f, s, e):
            if kind != b"trak":
                continue
            tkhd = _find(f, ts, te, b"tkhd")
            if tkhd:
                f.seek(tkhd[1] - 8)
                w, h = struct.unpack(">II", f.read(8))
                w, h = w >> 16, h >> 16
                if w * h > info.width * info.height:
                    info.width, info.height = w, h
        _read_apple_meta(f, s, e, info)
        udta = _find(f, s, e, b"udta")
        if udta:
            _read_apple_meta(f, udta[0], udta[1], info)  # ffmpeg などは udta の中に置く
        if udta:
            for kind, us, ue in _boxes(f, udta[0], udta[1]):
                if kind == b"\xa9xyz" and not info.has_location:
                    f.seek(us + 4)  # 長さ・言語の 4 バイト
                    lat, lon, alt = _parse_iso6709(f.read(ue - us - 4).decode("ascii", "replace"))
                    if lat is not None:
                        info.lat, info.lon, info.altitude = lat, lon, alt
    if info.taken is None and info.duration is None:
        return None
    return info


def _read_apple_meta(f, s, e, info):
    """iPhone の動画の「作成日時」（撮った場所の時刻）と位置を読む。"""
    meta = _find(f, s, e, b"meta")
    if meta is None:
        return
    ms, me = meta
    f.seek(ms)
    peek = f.read(12)
    if peek[8:12] == b"hdlr" or peek[8:12] == b"keys":
        ms += 4  # ISO の形（版・フラグあり）
    keys_box = _find(f, ms, me, b"keys")
    ilst = _find(f, ms, me, b"ilst")
    if not keys_box or not ilst:
        return
    f.seek(keys_box[0] + 4)
    count = struct.unpack(">I", f.read(4))[0]
    names = {}
    for i in range(1, min(count, 200) + 1):
        ksize = struct.unpack(">I", f.read(4))[0]
        f.read(4)  # 名前空間（mdta）
        names[i] = f.read(max(0, ksize - 8)).decode("utf-8", "replace")
    for kind, s2, e2 in _boxes(f, ilst[0], ilst[1]):
        index = struct.unpack(">I", kind)[0]
        name = names.get(index, "")
        data = _find(f, s2, e2, b"data")
        if not data:
            continue
        f.seek(data[0] + 8)  # 種類・地域の 8 バイト
        value = f.read(min(data[1] - data[0] - 8, 4096)).decode("utf-8", "replace")
        if name == "com.apple.quicktime.creationdate":
            try:
                when = datetime.strptime(value.strip()[:19], "%Y-%m-%dT%H:%M:%S")
                info.taken = when  # 撮った場所の時刻のまま
            except ValueError:
                pass
        elif name == "com.apple.quicktime.location.ISO6709":
            lat, lon, alt = _parse_iso6709(value)
            if lat is not None:
                info.lat, info.lon, info.altitude = lat, lon, alt
        elif name == "com.apple.quicktime.model":
            info.model = value.strip()
        elif name == "com.apple.quicktime.make":
            info.make = value.strip()


# ------------------------------------------------------------------ ffprobe（あれば）

def _read_ffprobe(path):
    exe = shutil.which("ffprobe")
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
                             capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
        data = json.loads(out.stdout or b"{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((st for st in streams if st.get("codec_type") == "video"), None)
    if not fmt and not streams:
        return None
    info = MediaInfo("video" if video else "audio", taken_label="作成日時", source="ffprobe")
    try:
        info.duration = float(fmt.get("duration")) if fmt.get("duration") else None
    except ValueError:
        pass
    if video:
        info.width, info.height = int(video.get("width") or 0), int(video.get("height") or 0)
    created = (fmt.get("tags") or {}).get("creation_time") or ((video or {}).get("tags") or {}).get("creation_time")
    if created:
        try:
            when = datetime.fromisoformat(created.replace("Z", "+00:00"))
            info.taken = when.astimezone().replace(tzinfo=None) if when.tzinfo else when
        except ValueError:
            pass
    return info
