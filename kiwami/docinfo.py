"""PDF・Office 文書の詳しい情報（ページ数・作成者・作成ソフト・日時・パスワードの有無など）。

- PDF：pdfinfo（poppler-utils）があれば使い、なければ自前で読めるところだけ読む
- Word・Excel・PowerPoint（docx・xlsx・pptx）：zip の中の docProps を読む
- LibreOffice（odt・ods・odp・odg）：zip の中の meta.xml を読む
- 古い Office（doc・xls・ppt）とパスワード付きの docx など：複合ファイル（OLE）の SummaryInformation を読む
"""

import os
import re
import shutil
import struct
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)


@dataclass
class DocInfo:
    kind: str  # 「PDF」「Word 文書」など
    title: str = ""
    subject: str = ""
    author: str = ""
    last_author: str = ""
    company: str = ""
    app: str = ""  # 作成ソフト
    producer: str = ""  # PDF を作ったしくみ
    created: datetime | None = None
    modified: datetime | None = None
    pages: int | None = None
    words: int | None = None
    slides: int | None = None
    sheets: list = field(default_factory=list)
    encrypted: bool = False  # パスワード付き（開くのに必要）
    protected: bool = False  # 編集・印刷の制限など（開くのは自由）
    encrypted_maybe: bool = False  # 暗号化されているが、パスワードが要るかどうか分からない
    has_macro: bool = False
    version: str = ""
    page_size: str = ""
    revision: str = ""
    edit_minutes: int | None = None
    note: str = ""

    def summary(self):
        parts = [self.kind]
        if self.pages:
            parts.append(f"{self.pages:,}ページ")
        if self.slides:
            parts.append(f"スライド{self.slides:,}枚")
        if self.sheets:
            parts.append(f"シート{len(self.sheets)}枚")
        if self.author:
            parts.append(f"作成 {self.author}")
        when = self.created or self.modified
        if when:
            parts.append(when.strftime("%Y-%m-%d"))
        if self.app:
            parts.append(_short_app(self.app))
        if self.encrypted:
            parts.append("パスワード付き")
        elif self.encrypted_maybe:
            parts.append("暗号化")
        elif self.protected:
            parts.append("制限付き")
        if self.has_macro:
            parts.append("マクロ入り")
        return "・".join(parts)

    def rows(self):
        rows = [("種類", self.kind + (f"（{self.version}）" if self.version else ""))]

        def add(label, value):
            if value not in (None, "", []):
                rows.append((label, value))

        add("題名", self.title)
        add("件名", self.subject)
        add("作成者", self.author)
        add("最後に保存した人", self.last_author if self.last_author != self.author else "")
        add("会社", self.company)
        add("作成日時", _fmt(self.created))
        add("更新日時", _fmt(self.modified))
        add("作成ソフト", self.app)
        add("PDF 変換", self.producer if self.producer != self.app else "")
        add("ページ数", f"{self.pages:,}" if self.pages else "")
        add("スライド数", f"{self.slides:,}" if self.slides else "")
        add("シート", "、".join(self.sheets[:20]) + ("…" if len(self.sheets) > 20 else ""))
        add("単語数", f"{self.words:,}" if self.words else "")
        add("用紙", self.page_size)
        add("版（保存回数）", self.revision)
        add("編集時間", f"{self.edit_minutes:,} 分" if self.edit_minutes else "")
        if self.encrypted:
            rows.append(("パスワード", "あり（開くのにパスワードが要ります）"))
        elif self.encrypted_maybe:
            rows.append(("暗号化", "あり"))
        elif self.protected:
            rows.append(("制限", "あり（開けますが、編集・印刷・コピーなどが制限されている場合があります）"))
        if self.has_macro:
            rows.append(("マクロ", "あり（知らない人から届いたものは、マクロを動かさずに開いてください）"))
        add("メモ", self.note)
        return rows


def _fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _short_app(app):
    app = app.strip()
    return app if len(app) <= 30 else app[:29] + "…"


def _local(dt):
    """タイムゾーン付きならこの PC の時刻に直し、付いていないものはそのまま。"""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    if not (1980 <= dt.year < 2100):
        return None
    return dt


def _iso(text):
    """2026-11-03T01:15:00Z / 2026-11-03T10:15:00+09 / 2026-11-03T10:15:00.12 など。"""
    if not text:
        return None
    text = text.strip()
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d)(?::(\d\d))?(?:\.\d+)?)?\s*(Z|[+-]\d\d(?::?\d\d)?)?$", text)
    if not m:
        return None
    y, mo, d, h, mi, s, tz = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None
    if tz:
        if tz == "Z":
            offset = timedelta(0)
        else:
            sign = -1 if tz[0] == "-" else 1
            digits = tz[1:].replace(":", "")
            offset = sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
        dt = dt.replace(tzinfo=timezone(offset))
    return _local(dt)


def read(path):
    """文書なら DocInfo、そうでなければ（読めなければ）None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    try:
        if head[:5] == b"%PDF-":
            return read_pdf(path)
        if head[:4] == b"PK\x03\x04":
            return _read_zip_doc(path)
        if head == OLE_MAGIC:
            return read_ole(path)
    except (OSError, ValueError, struct.error, IndexError, KeyError, zipfile.BadZipFile, ET.ParseError, EOFError):
        return None
    return None


# ------------------------------------------------------------------ PDF

def _pdf_date(text):
    """D:20261103101500+09'00' の形。"""
    m = re.match(r"(?:D:)?(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?(\d\d)?\s*(Z|[+-]\d\d'?\d\d'?)?", text or "")
    if not m:
        return None
    y, mo, d, h, mi, s, tz = m.groups()
    iso = f"{y}-{mo or '01'}-{d or '01'}T{h or '00'}:{mi or '00'}:{s or '00'}"
    if tz:
        iso += "Z" if tz == "Z" else tz.replace("'", "")[:3] + ":" + (tz.replace("'", "")[3:5] or "00")
    return _iso(iso)


def _paper(w, h):
    """pt の大きさ → 「A4 縦」など。"""
    sizes = {"A3": (842, 1191), "A4": (595, 842), "A5": (420, 595), "B4": (729, 1032), "B5": (516, 729),
             "レター": (612, 792), "リーガル": (612, 1008)}
    for name, (sw, sh) in sizes.items():
        for (a, b), way in (((sw, sh), "縦"), ((sh, sw), "横")):
            if abs(w - a) <= 3 and abs(h - b) <= 3:
                return f"{name} {way}"
    return f"{w * 25.4 / 72:.0f}×{h * 25.4 / 72:.0f} mm"


def read_pdf(path):
    info = DocInfo("PDF")
    if shutil.which("pdfinfo") and _read_pdfinfo(path, info):
        return info
    _read_pdf_raw(path, info)
    return info


def _read_pdfinfo(path, info):
    try:
        r = subprocess.run(["pdfinfo", "-isodates", "-enc", "UTF-8", path], capture_output=True,
                           timeout=15, env={**os.environ, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
    except (OSError, subprocess.SubprocessError):
        return False
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0:
        if "password" in err.lower():
            info.encrypted = True
            _read_pdf_raw(path, info)
            info.encrypted = True
            return True
        return False
    values = {}
    for line in out.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            values[key.strip()] = value.strip()
    info.title = values.get("Title", "")
    info.subject = values.get("Subject", "")
    info.author = values.get("Author", "")
    info.app = values.get("Creator", "")
    info.producer = values.get("Producer", "")
    info.created = _iso(values.get("CreationDate", ""))
    info.modified = _iso(values.get("ModDate", ""))
    if values.get("Pages", "").isdigit():
        info.pages = int(values["Pages"])
    if values.get("PDF version"):
        info.version = "PDF " + values["PDF version"]
    enc = values.get("Encrypted", "no")
    if enc.startswith("yes"):
        # 開けたのでパスワードは要らない。印刷・コピーなどの制限がかかっている
        info.protected = True
    m = re.match(r"([\d.]+) x ([\d.]+) pts", values.get("Page size", ""))
    if m:
        info.page_size = _paper(float(m.group(1)), float(m.group(2)))
    return True


def _pdf_string(raw):
    """PDF の文字列（(...) か <...>）を文字にする。"""
    if raw.startswith(b"<"):
        try:
            data = bytes.fromhex(raw[1:-1].decode("ascii", "ignore"))
        except ValueError:
            return ""
    else:
        body = raw[1:-1]
        out = bytearray()
        i = 0
        while i < len(body):
            c = body[i]
            if c == 0x5C and i + 1 < len(body):  # バックスラッシュ
                n = body[i + 1]
                esc = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
                if n in esc:
                    out.append(esc[n]); i += 2; continue
                if 0x30 <= n <= 0x37:
                    j = i + 1
                    digits = b""
                    while j < len(body) and len(digits) < 3 and 0x30 <= body[j] <= 0x37:
                        digits += bytes([body[j]]); j += 1
                    out.append(int(digits, 8) & 0xFF); i = j; continue
                if n in (10, 13):
                    i += 2; continue
                out.append(n); i += 2; continue
            out.append(c)
            i += 1
        data = bytes(out)
    if data[:2] == b"\xfe\xff":
        return data[2:].decode("utf-16-be", "replace").strip("\x00").strip()
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace").strip()
    return data.decode("latin-1").strip()


_PDF_STR = rb"(\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>)"


def _read_pdf_raw(path, info):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(1024)
        m = re.match(rb"%PDF-(\d\.\d)", head)
        if m:
            info.version = "PDF " + m.group(1).decode()
        if size <= 64 * 1024 * 1024:
            f.seek(0)
            data = f.read()
        else:
            f.seek(max(0, size - 4 * 1024 * 1024))
            data = head + f.read()
    encrypted = bool(re.search(rb"/Encrypt\s+\d+\s+\d+\s+R", data))
    if info.encrypted:
        info.note = "パスワードが必要なため、題名や作成者は読めません。"
        return
    if encrypted:
        # pdfinfo がないと、パスワードが要るのか制限だけなのかは分からない。文字も暗号化されている
        info.encrypted_maybe = True
        info.note = ("暗号化されています（開くのにパスワードが要るか、印刷・コピーなどの制限）。"
                     "詳しく見るには poppler-utils を入れてください。")
    else:
        _read_pdf_strings(data, info)
    _count_pdf_pages(data, size, info)


def _read_pdf_strings(data, info):
    for key, attr in ((b"Title", "title"), (b"Author", "author"), (b"Subject", "subject"),
                      (b"Creator", "app"), (b"Producer", "producer")):
        m = re.search(rb"/" + key + rb"\s*" + _PDF_STR, data)
        if m and not getattr(info, attr):
            setattr(info, attr, _pdf_string(m.group(1)))
    for key, attr in ((b"CreationDate", "created"), (b"ModDate", "modified")):
        m = re.search(rb"/" + key + rb"\s*" + _PDF_STR, data)
        if m:
            setattr(info, attr, _pdf_date(_pdf_string(m.group(1))))


def _count_pdf_pages(data, size, info):
    if size <= 64 * 1024 * 1024:
        counts = [int(c) for c in re.findall(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", data)]
        counts += [int(c) for c in re.findall(rb"/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", data)]
        if counts:
            info.pages = max(counts)
        else:
            n = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))
            info.pages = n or None


# ------------------------------------------------------------------ zip の文書

_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "manifest": "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}

_XML_LIMIT = 4 * 1024 * 1024


def _xml(z, name):
    try:
        item = z.getinfo(name)
    except KeyError:
        return None
    if item.file_size > _XML_LIMIT:
        return None
    return ET.fromstring(z.read(name))


def _text(root, path):
    if root is None:
        return ""
    el = root.find(path, _NS)
    return (el.text or "").strip() if el is not None else ""


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _read_zip_doc(path):
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "[Content_Types].xml" in names:
            return _read_ooxml(z, names)
        if "mimetype" in names:
            mt = z.read("mimetype")[:100].decode("ascii", "ignore")
            if mt.startswith("application/vnd.oasis.opendocument"):
                return _read_odf(z, names, mt)
    return None


def _read_ooxml(z, names):
    if "word/document.xml" in names:
        kind = "Word 文書"
    elif "xl/workbook.xml" in names:
        kind = "Excel ブック"
    elif "ppt/presentation.xml" in names:
        kind = "PowerPoint プレゼンテーション"
    elif "visio/document.xml" in names:
        kind = "Visio 図面"
    else:
        return None
    info = DocInfo(kind)
    core = _xml(z, "docProps/core.xml")
    info.title = _text(core, "dc:title")
    info.subject = _text(core, "dc:subject")
    info.author = _text(core, "dc:creator")
    info.last_author = _text(core, "cp:lastModifiedBy")
    info.revision = _text(core, "cp:revision")
    info.created = _iso(_text(core, "dcterms:created"))
    info.modified = _iso(_text(core, "dcterms:modified"))
    app = _xml(z, "docProps/app.xml")
    name = _text(app, "ep:Application")
    ver = _text(app, "ep:AppVersion")
    info.app = f"{name} {_app_version(name, ver)}".strip() if name else ""
    info.company = _text(app, "ep:Company")
    info.edit_minutes = _int(_text(app, "ep:TotalTime")) or None
    if kind == "Word 文書":
        info.pages = _int(_text(app, "ep:Pages")) or None
        info.words = _int(_text(app, "ep:Words")) or None
    elif kind.startswith("PowerPoint"):
        info.slides = _int(_text(app, "ep:Slides")) or None
    elif kind == "Excel ブック":
        wb = _xml(z, "xl/workbook.xml")
        if wb is not None:
            info.sheets = [s.get("name", "") for s in wb.iterfind("s:sheets/s:sheet", _NS)]
    info.has_macro = any(n.endswith("vbaProject.bin") for n in names)
    if any(n.startswith("xl/protection") for n in names):
        info.protected = True
    return info


def _app_version(app, ver):
    """16.0000 → 2016 以降 など（Microsoft Office のとき）。"""
    if "Microsoft" not in app or not ver:
        return ""
    major = ver.split(".")[0]
    return {"12": "2007", "14": "2010", "15": "2013", "16": "2016 以降"}.get(major, ver)


def _read_odf(z, names, mimetype):
    sub = mimetype.rsplit(".", 1)[-1].split("-")[0]
    kind = {"text": "LibreOffice 文書（Writer）", "spreadsheet": "LibreOffice 表計算（Calc）",
            "presentation": "LibreOffice プレゼンテーション（Impress）",
            "graphics": "LibreOffice 図形描画（Draw）"}.get(sub, "OpenDocument 文書")
    info = DocInfo(kind)
    manifest = z.read("META-INF/manifest.xml") if "META-INF/manifest.xml" in names else b""
    if b"encryption-data" in manifest:
        info.encrypted = True
    meta = _xml(z, "meta.xml")
    if meta is not None:
        m = meta.find("office:meta", _NS)
        if m is not None:
            info.title = _text(m, "dc:title")
            info.subject = _text(m, "dc:subject")
            info.author = _text(m, "meta:initial-creator")
            info.last_author = _text(m, "dc:creator")
            info.created = _iso(_text(m, "meta:creation-date"))
            info.modified = _iso(_text(m, "dc:date"))
            gen = _text(m, "meta:generator")
            info.app = gen.split("$")[0].replace("/", " ") + (" " + gen.split("$")[1].split()[0]
                                                               if "$" in gen and gen.split("$")[1].split() else "")
            info.app = info.app.strip()
            info.revision = _text(m, "meta:editing-cycles")
            stat = m.find("meta:document-statistic", _NS)
            if stat is not None:
                ns = "{" + _NS["meta"] + "}"
                info.pages = _int(stat.get(ns + "page-count")) or None
                info.words = _int(stat.get(ns + "word-count")) or None
            dur = _text(m, "meta:editing-duration")
            mm = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", dur)
            if mm and any(mm.groups()):
                d, h, mi = (int(x or 0) for x in mm.groups())
                info.edit_minutes = (d * 24 + h) * 60 + mi or None
    if sub == "spreadsheet" and not info.encrypted:
        info.sheets = _odf_sheet_names(z)
    if sub == "presentation" and info.pages:
        info.slides, info.pages = info.pages, None
    if info.encrypted:
        info.note = "パスワード付きのため、ページ数などは読めないことがあります。"
    return info


def _odf_sheet_names(z):
    try:
        if z.getinfo("content.xml").file_size > 64 * 1024 * 1024:
            return []
    except KeyError:
        return []
    tag = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}table"
    name_attr = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}name"
    names = []
    with z.open("content.xml") as f:
        for event, el in ET.iterparse(f, events=("start",)):
            if el.tag == tag:
                names.append(el.get(name_attr, ""))
                if len(names) >= 200:
                    break
    return names


# ------------------------------------------------------------------ 複合ファイル（OLE）

class _Ole:
    """複合ファイル（Compound File Binary）の簡単な読み手。"""

    def __init__(self, f, size):
        self.f = f
        h = self._at(0, 512)
        if h[:8] != OLE_MAGIC:
            raise ValueError("not OLE")
        self.shift = struct.unpack_from("<H", h, 0x1E)[0]
        self.ssize = 1 << self.shift
        self.mini_size = 1 << struct.unpack_from("<H", h, 0x20)[0]
        nfat, self.dir_start = struct.unpack_from("<II", h, 0x2C)
        self.cutoff, mf_start, n_mf, difat_start, n_difat = struct.unpack_from("<IIIII", h, 0x38)
        if self.shift not in (9, 12) or nfat > size // self.ssize + 2:
            raise ValueError("bad header")
        fat_sectors = [s for s in struct.unpack_from("<109I", h, 0x4C) if s < 0xFFFFFFFA]
        sec = difat_start
        seen = 0
        while sec < 0xFFFFFFFA and seen < n_difat and seen < 10000:
            data = self._sector(sec)
            vals = struct.unpack(f"<{self.ssize // 4}I", data)
            fat_sectors += [s for s in vals[:-1] if s < 0xFFFFFFFA]
            sec = vals[-1]
            seen += 1
        fat_sectors = fat_sectors[:nfat]
        self.fat = []
        for s in fat_sectors:
            self.fat.extend(struct.unpack(f"<{self.ssize // 4}I", self._sector(s)))
        self.minifat = []
        if n_mf and mf_start < 0xFFFFFFFA:
            data = self._chain(mf_start)
            self.minifat = list(struct.unpack(f"<{len(data) // 4}I", data[: len(data) // 4 * 4]))
        self.entries = []
        dirdata = self._chain(self.dir_start)
        for i in range(0, len(dirdata) - 127, 128):
            e = dirdata[i:i + 128]
            nlen = struct.unpack_from("<H", e, 0x40)[0]
            name = e[: max(0, nlen - 2)].decode("utf-16-le", "replace")
            etype = e[0x42]
            start, sz = struct.unpack_from("<II", e, 0x74)
            self.entries.append((name, etype, start, sz))
        root = self.entries[0] if self.entries else None
        self.ministream = self._chain(root[2], root[3]) if root and root[1] == 5 and root[3] else b""

    def _at(self, pos, n):
        self.f.seek(pos)
        return self.f.read(n)

    def _sector(self, sec):
        return self._at((sec + 1) * self.ssize, self.ssize)

    def _chain(self, start, limit=None):
        out = []
        sec = start
        total = 0
        guard = 0
        while sec < 0xFFFFFFFA and sec < len(self.fat) + 1 and guard < 200000:
            out.append(self._sector(sec))
            total += self.ssize
            if limit is not None and total >= limit:
                break
            if sec >= len(self.fat):
                break
            sec = self.fat[sec]
            guard += 1
        data = b"".join(out)
        return data[:limit] if limit is not None else data

    def names(self):
        return {e[0] for e in self.entries if e[1] in (1, 2)}

    def stream(self, name, limit=1024 * 1024):
        for ename, etype, start, size in self.entries:
            if ename == name and etype == 2:
                size = min(size, limit)
                if size < self.cutoff:
                    out = bytearray()
                    sec = start
                    guard = 0
                    while sec < 0xFFFFFFFA and len(out) < size and sec < len(self.minifat) and guard < 100000:
                        pos = sec * self.mini_size
                        out += self.ministream[pos:pos + self.mini_size]
                        sec = self.minifat[sec]
                        guard += 1
                    return bytes(out[:size])
                return self._chain(start, size)
        return None


def _filetime(v):
    if not v:
        return None
    try:
        return _local(_FILETIME_EPOCH + timedelta(microseconds=v // 10))
    except OverflowError:
        return None


def parse_property_set(data):
    """SummaryInformation などの中身 → {番号: 値}。"""
    props = {}
    if not data or len(data) < 48:
        return props
    nsets = struct.unpack_from("<I", data, 24)[0]
    if nsets < 1:
        return props
    offset = struct.unpack_from("<I", data, 44)[0]
    count = struct.unpack_from("<I", data, offset + 4)[0]
    pairs = [struct.unpack_from("<II", data, offset + 8 + 8 * i) for i in range(min(count, 200))]
    codepage = "cp1252"
    raw = {}
    for pid, poff in pairs:
        pos = offset + poff
        vtype = struct.unpack_from("<I", data, pos)[0] & 0xFFFF
        raw[pid] = (vtype, pos + 4)
    if 1 in raw and raw[1][0] == 2:
        cp = struct.unpack_from("<h", data, raw[1][1])[0] & 0xFFFF
        codepage = {1200: "utf-16-le", 65001: "utf-8"}.get(cp, f"cp{cp}")
    for pid, (vtype, pos) in raw.items():
        try:
            if vtype == 0x1E:  # 文字（コードページ）
                n = struct.unpack_from("<I", data, pos)[0]
                b = data[pos + 4: pos + 4 + n]
                try:
                    props[pid] = b.decode(codepage).split("\x00")[0].strip()
                except (LookupError, UnicodeDecodeError):
                    props[pid] = b.decode("cp932", "replace").split("\x00")[0].strip()
            elif vtype == 0x1F:  # 文字（UTF-16）
                n = struct.unpack_from("<I", data, pos)[0]
                props[pid] = data[pos + 4: pos + 4 + 2 * n].decode("utf-16-le", "replace").split("\x00")[0].strip()
            elif vtype == 0x40:  # 日時
                props[pid] = struct.unpack_from("<Q", data, pos)[0]
            elif vtype in (0x03, 0x16):
                props[pid] = struct.unpack_from("<i", data, pos)[0]
            elif vtype == 0x02:
                props[pid] = struct.unpack_from("<h", data, pos)[0]
            elif vtype == 0x0B:
                props[pid] = bool(struct.unpack_from("<h", data, pos)[0])
        except struct.error:
            continue
    return props


def read_ole(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        ole = _Ole(f, size)
        names = ole.names()
        if "EncryptionInfo" in names and "EncryptedPackage" in names:
            info = DocInfo("Office 文書（docx・xlsx・pptx）", encrypted=True)
            info.note = "パスワードが必要なため、中身の情報は読めません。"
            return info
        if "WordDocument" in names:
            kind = "Word 文書（古い形式 .doc）"
        elif "Workbook" in names or "Book" in names:
            kind = "Excel ブック（古い形式 .xls）"
        elif "PowerPoint Document" in names:
            kind = "PowerPoint（古い形式 .ppt）"
        elif "\x05SummaryInformation" in names:
            kind = "Office などの複合ファイル"
        else:
            return None
        info = DocInfo(kind)
        s = parse_property_set(ole.stream("\x05SummaryInformation"))
        info.title = s.get(2, "") if isinstance(s.get(2), str) else ""
        info.subject = s.get(3, "") if isinstance(s.get(3), str) else ""
        info.author = s.get(4, "") if isinstance(s.get(4), str) else ""
        info.last_author = s.get(8, "") if isinstance(s.get(8), str) else ""
        info.revision = s.get(9, "") if isinstance(s.get(9), str) else ""
        info.app = s.get(18, "") if isinstance(s.get(18), str) else ""
        info.created = _filetime(s.get(12)) if isinstance(s.get(12), int) else None
        info.modified = _filetime(s.get(13)) if isinstance(s.get(13), int) else None
        if isinstance(s.get(10), int) and s.get(10):
            info.edit_minutes = s[10] // 10_000_000 // 60 or None
        if kind.startswith("Word"):
            info.pages = s.get(14) if isinstance(s.get(14), int) and s.get(14) > 0 else None
            info.words = s.get(15) if isinstance(s.get(15), int) and s.get(15) > 0 else None
        sec = s.get(19)
        if isinstance(sec, int) and sec & 1:
            info.encrypted = True
        d = parse_property_set(ole.stream("\x05DocumentSummaryInformation"))
        if isinstance(d.get(15), str):
            info.company = d[15]
        if kind.startswith("PowerPoint") and isinstance(d.get(7), int) and d[7] > 0:
            info.slides = d[7]
        info.has_macro = any(n in names for n in ("_VBA_PROJECT_CUR", "Macros", "_VBA_PROJECT", "VBA"))
        if kind.startswith("Word"):
            wd = ole.stream("WordDocument", 64)
            if wd and len(wd) >= 12 and struct.unpack_from("<H", wd, 0x0A)[0] & 0x0100:
                info.encrypted = True
        elif kind.startswith("Excel"):
            wb = ole.stream("Workbook" if "Workbook" in names else "Book", 8192)
            if wb and _xls_has_filepass(wb):
                info.encrypted = True
        if info.encrypted and not info.note:
            info.note = "パスワード付きです。"
        return info


def _xls_has_filepass(data):
    pos = 0
    for _ in range(200):
        if pos + 4 > len(data):
            break
        rtype, length = struct.unpack_from("<HH", data, pos)
        if rtype == 0x002F:
            return True
        if rtype == 0x0085:  # シートの記録まで来たらパスワードなし
            return False
        pos += 4 + length
    return False
