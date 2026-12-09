import os
import shutil
import tempfile
import unittest
import zipfile
from datetime import datetime
from unittest import mock

from kiwami import docinfo, folderstats, mediainfo
from kiwami.fileops import History, bulk_set_mtimes
from kiwami.typesdb import TypeDB

HERE = os.path.dirname(__file__)

CORE = """<?xml version="1.0" encoding="UTF-8"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:title>登記の書類</dc:title><dc:creator>飯田顕治</dc:creator><cp:lastModifiedBy>兄</cp:lastModifiedBy>
<cp:revision>3</cp:revision>
<dcterms:created xsi:type="dcterms:W3CDTF">2026-11-03T01:15:00Z</dcterms:created>
<dcterms:modified xsi:type="dcterms:W3CDTF">2026-11-04T01:15:00Z</dcterms:modified>
</cp:coreProperties>"""

APP = """<?xml version="1.0" encoding="UTF-8"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">
<Application>Microsoft Office Word</Application><AppVersion>16.0000</AppVersion>
<Pages>12</Pages><Words>3400</Words><Company>飯田事務所</Company><TotalTime>95</TotalTime>
</Properties>"""

WORKBOOK = """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheets><sheet name="見積" sheetId="1"/><sheet name="請求" sheetId="2"/></sheets></workbook>"""

META = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<office:meta><meta:initial-creator>飯田顕治</meta:initial-creator><dc:creator>兄</dc:creator>
<meta:creation-date>2026-11-03T10:15:00</meta:creation-date><dc:date>2026-11-05T09:00:00.5</dc:date>
<meta:generator>LibreOffice/24.2.7.2$Linux_X86_64 LibreOffice_project/abc</meta:generator>
<meta:editing-duration>PT1H5M</meta:editing-duration>
<meta:document-statistic meta:page-count="4" meta:word-count="120"/></office:meta></office:document-meta>"""


class DocInfoTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def _zip(self, name, files):
        path = os.path.join(self.dir, name)
        with zipfile.ZipFile(path, "w") as z:
            for n, data in files.items():
                z.writestr(n, data)
        return path

    def test_docx(self):
        path = self._zip("a.docx", {"[Content_Types].xml": "<Types/>", "word/document.xml": "<w/>",
                                    "docProps/core.xml": CORE, "docProps/app.xml": APP})
        info = docinfo.read(path)
        self.assertEqual(info.kind, "Word 文書")
        self.assertEqual(info.author, "飯田顕治")
        self.assertEqual(info.last_author, "兄")
        self.assertEqual(info.pages, 12)
        self.assertEqual(info.company, "飯田事務所")
        self.assertEqual(info.app, "Microsoft Office Word 2016 以降")
        self.assertEqual(info.edit_minutes, 95)
        # UTC の 01:15 は、この PC の時刻に直す
        expected = datetime(2026, 11, 3, 1, 15).replace(tzinfo=__import__("datetime").timezone.utc)
        self.assertEqual(info.created, expected.astimezone().replace(tzinfo=None))
        self.assertIn("12ページ", info.summary())
        self.assertFalse(info.has_macro)

    def test_xlsm_sheets_and_macro(self):
        path = self._zip("b.xlsm", {"[Content_Types].xml": "<Types/>", "xl/workbook.xml": WORKBOOK,
                                    "xl/vbaProject.bin": b"x", "docProps/core.xml": CORE})
        info = docinfo.read(path)
        self.assertEqual(info.sheets, ["見積", "請求"])
        self.assertTrue(info.has_macro)
        self.assertIn("マクロ入り", info.summary())

    def test_odt(self):
        path = self._zip("c.odt", {"mimetype": "application/vnd.oasis.opendocument.text", "meta.xml": META,
                                   "META-INF/manifest.xml": "<manifest/>"})
        info = docinfo.read(path)
        self.assertEqual(info.author, "飯田顕治")
        self.assertEqual(info.last_author, "兄")
        self.assertEqual(info.pages, 4)
        self.assertEqual(info.created, datetime(2026, 11, 3, 10, 15))
        self.assertEqual(info.modified, datetime(2026, 11, 5, 9, 0))
        self.assertEqual(info.edit_minutes, 65)
        self.assertTrue(info.app.startswith("LibreOffice 24.2.7.2"))
        self.assertFalse(info.encrypted)

    def test_odt_encrypted(self):
        path = self._zip("d.odt", {"mimetype": "application/vnd.oasis.opendocument.text", "meta.xml": META,
                                   "META-INF/manifest.xml": "<manifest:encryption-data/>"})
        self.assertTrue(docinfo.read(path).encrypted)

    def test_plain_zip_is_not_document(self):
        self.assertIsNone(docinfo.read(self._zip("e.zip", {"a.txt": "x"})))

    def test_pdf_raw(self):
        pdf = (b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
               b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n"
               b"3 0 obj << /Type /Page /Parent 2 0 R >> endobj\n4 0 obj << /Type /Page /Parent 2 0 R >> endobj\n"
               b"5 0 obj << /Title (\\376\\377\\0\\201\\0a) /Author <FEFF98EF7530> "
               b"/CreationDate (D:20261103101500+09'00') >> endobj\ntrailer << /Info 5 0 R >>\n%%EOF")
        path = os.path.join(self.dir, "f.pdf")
        with open(path, "wb") as f:
            f.write(pdf)
        with mock.patch.object(docinfo.shutil, "which", return_value=None):
            info = docinfo.read(path)
        self.assertEqual(info.pages, 2)
        self.assertEqual(info.author, "飯田")
        self.assertEqual(info.version, "PDF 1.4")
        self.assertIsNotNone(info.created)

    def test_pdf_encrypted_without_pdfinfo(self):
        path = os.path.join(self.dir, "g.pdf")
        with open(path, "wb") as f:
            f.write(b"%PDF-1.7\n<< /Author (garbage) >>\ntrailer << /Encrypt 9 0 R >>\n%%EOF")
        with mock.patch.object(docinfo.shutil, "which", return_value=None):
            info = docinfo.read(path)
        self.assertTrue(info.encrypted_maybe)
        self.assertEqual(info.author, "")  # 暗号化された文字は出さない
        self.assertIn("暗号化", info.summary())

    def test_paper(self):
        self.assertEqual(docinfo._paper(595.28, 841.89), "A4 縦")
        self.assertEqual(docinfo._paper(841.89, 595.28), "A4 横")

    def test_old_xls(self):
        info = docinfo.read(os.path.join(HERE, "data", "sample.xls"))
        self.assertEqual(info.kind, "Excel ブック（古い形式 .xls）")
        self.assertEqual(info.author, "飯田")
        self.assertFalse(info.encrypted)
        self.assertIsNotNone(info.created)

    def test_not_a_document(self):
        path = os.path.join(self.dir, "h.bin")
        with open(path, "wb") as f:
            f.write(b"\x00" * 100)
        self.assertIsNone(docinfo.read(path))


class TakenTimesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_plan_and_undo(self):
        a = os.path.join(self.dir, "a.jpg")
        b = os.path.join(self.dir, "b.jpg")
        for p in (a, b):
            open(p, "wb").close()
        taken = {a: datetime(2025, 8, 15, 9, 30), b: None}
        plan = mediainfo.plan_file_times([a, b], when=taken.get)
        self.assertEqual([p[2] for p in plan], [taken[a], None])
        before = os.stat(a).st_mtime_ns
        group, failed = bulk_set_mtimes([(a, mediainfo.mtime_ns(taken[a]))])
        self.assertEqual(failed, [])
        self.assertEqual(datetime.fromtimestamp(os.stat(a).st_mtime), taken[a])
        history = History()
        history.push(group)
        history.undo()
        self.assertEqual(os.stat(a).st_mtime_ns, before)

    def test_capture_time_ignores_fallback_date(self):
        info = mediainfo.MediaInfo("photo", taken=datetime(2020, 1, 1), taken_label="日時（変更日時）")
        with mock.patch.object(mediainfo, "read", return_value=info):
            self.assertIsNone(mediainfo.capture_time("x.jpg"))
        info.taken_label = "撮影日時"
        with mock.patch.object(mediainfo, "read", return_value=info):
            self.assertEqual(mediainfo.capture_time("x.jpg"), datetime(2020, 1, 1))


class FolderStatsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "sub"))
        png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
               b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00"
               b"\x00IEND\xaeB`\x82")
        with open(os.path.join(self.dir, "ok.png"), "wb") as f:
            f.write(png)
        with open(os.path.join(self.dir, "sub", "wrong.jpg"), "wb") as f:
            f.write(png)
        with open(os.path.join(self.dir, "sub", "noext"), "wb") as f:
            f.write(png)
        with open(os.path.join(self.dir, "memo.txt"), "w") as f:
            f.write("こんにちは\n" * 100)
        open(os.path.join(self.dir, "empty.dat"), "w").close()
        os.symlink(os.path.join(self.dir, "ok.png"), os.path.join(self.dir, "link.png"))

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_scan(self):
        s = folderstats.scan(self.dir, TypeDB())
        self.assertEqual(s.files, 5)
        self.assertEqual(s.dirs, 1)
        self.assertEqual(s.links, 1)
        self.assertEqual(s.cats["image"][0], 3)
        self.assertEqual(s.cats["text"][0], 1)
        self.assertEqual(s.cats["empty"][0], 1)
        self.assertEqual(s.mismatches, [os.path.join(self.dir, "sub", "wrong.jpg")])
        self.assertEqual(s.noext, [os.path.join(self.dir, "sub", "noext")])
        self.assertEqual(s.largest[0][1], os.path.join(self.dir, "memo.txt"))
        self.assertEqual(s.rows()[0][0], "text")  # 容量の大きい順
        self.assertEqual(len(s.paths_of("image")), 3)
        text = folderstats.report_text(s, lambda n: f"{n} B")
        self.assertIn("拡張子が中身と違うもの：1 個", text)

    def test_limit(self):
        s = folderstats.scan(self.dir, TypeDB(), limit=2)
        self.assertTrue(s.stopped)
        self.assertEqual(s.files, 2)


if __name__ == "__main__":
    unittest.main()
