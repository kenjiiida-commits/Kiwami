import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone

from kiwami import mediainfo, renamer

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

HAS_HEIC_TOOLS = bool(shutil.which("heif-enc") and shutil.which("exiftool")) and HAS_PIL


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def make_mp4(created_utc=None, duration_s=83, size=(1920, 1080), apple=None, xyz=None, meta_in_udta=False):
    """テスト用の小さな MP4/MOV（中身の映像はない）を作る。"""
    secs = int((created_utc - datetime(1904, 1, 1, tzinfo=timezone.utc)).total_seconds()) if created_utc else 0
    mvhd = box(b"mvhd", b"\0\0\0\0" + struct.pack(">IIII", secs, secs, 1000, duration_s * 1000) + b"\0" * 80)
    tkhd = box(b"tkhd", b"\0\0\0\0" + b"\0" * 72 + struct.pack(">II", size[0] << 16, size[1] << 16))
    trak = box(b"trak", tkhd)
    meta = b""
    if apple:
        keys = b"".join(struct.pack(">I", 8 + len(k.encode())) + b"mdta" + k.encode() for k in apple)
        keys_box = box(b"keys", b"\0\0\0\0" + struct.pack(">I", len(apple)) + keys)
        items = b""
        for i, v in enumerate(apple.values(), 1):
            items += box(struct.pack(">I", i), box(b"data", b"\0\0\0\x01\0\0\0\0" + v.encode()))
        meta = box(b"meta", box(b"hdlr", b"\0" * 24) + keys_box + box(b"ilst", items))
    udta_payload = b""
    if xyz:
        udta_payload += box(b"\xa9xyz", struct.pack(">HH", len(xyz), 0) + xyz.encode())
    if meta_in_udta:
        udta_payload += meta
        meta = b""
    udta = box(b"udta", udta_payload) if udta_payload else b""
    moov = box(b"moov", mvhd + trak + meta + udta)
    return box(b"ftyp", b"qt  \0\0\0\0qt  ") + box(b"mdat", b"\0" * 32) + moov


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path


class VideoTest(Base):
    def test_android_mp4_utc_to_local(self):
        utc = datetime(2026, 11, 5, 1, 20, 30, tzinfo=timezone.utc)
        info = mediainfo.read(self.write("a.mp4", make_mp4(utc)))
        self.assertEqual(info.taken, utc.astimezone().replace(tzinfo=None))
        self.assertEqual((info.width, info.height), (1920, 1080))
        self.assertEqual(mediainfo.format_duration(info.duration), "1:23")

    def test_iphone_mov_local_time_and_location(self):
        apple = {"com.apple.quicktime.creationdate": "2026-11-06T18:45:10+0900",
                 "com.apple.quicktime.location.ISO6709": "+34.6513+135.5065+010.000/",
                 "com.apple.quicktime.model": "iPhone 15"}
        for in_udta in (False, True):
            info = mediainfo.read(self.write("b.mov", make_mp4(datetime(2026, 11, 6, 9, 45, tzinfo=timezone.utc),
                                                               apple=apple, meta_in_udta=in_udta)))
            self.assertEqual(info.taken, datetime(2026, 11, 6, 18, 45, 10))  # 撮った場所の時刻
            self.assertAlmostEqual(info.lat, 34.6513)
            self.assertAlmostEqual(info.lon, 135.5065)
            self.assertEqual(info.model, "iPhone 15")
            self.assertIn("maps.gsi.go.jp/#16/34.651300/135.506500", info.map_url())

    def test_android_location_xyz(self):
        info = mediainfo.read(self.write("c.mp4", make_mp4(None, xyz="+35.0116+135.7681/")))
        self.assertAlmostEqual(info.lat, 35.0116)
        self.assertIsNone(info.taken)

    def test_long_duration(self):
        info = mediainfo.read(self.write("d.mp4", make_mp4(None, duration_s=3725)))
        self.assertEqual(mediainfo.format_duration(info.duration), "1:02:05")

    def test_not_media(self):
        self.assertIsNone(mediainfo.read(self.write("x.txt", b"hello")))
        self.assertIsNone(mediainfo.read(self.write("broken.mp4", b"\0\0\0\x14ftypisom" + b"\xff" * 30)))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg がありません")
    def test_mkv_with_ffprobe(self):
        path = os.path.join(self.dir, "v.mkv")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=320x240:r=10",
                        "-metadata", "creation_time=2026-11-07T03:00:00Z", path, "-y"], check=True)
        info = mediainfo.read(path)
        self.assertEqual((info.width, info.height), (320, 240))
        utc = datetime(2026, 11, 7, 3, 0, tzinfo=timezone.utc)
        self.assertEqual(info.taken, utc.astimezone().replace(tzinfo=None))


@unittest.skipUnless(HAS_PIL, "Pillow がありません")
class PhotoTest(Base):
    def test_jpeg_details(self):
        exif = Image.Exif()
        exif[0x010F] = "Google"
        exif[0x0110] = "Pixel 8"
        exif[0x0112] = 6  # 縦向き
        sub = exif.get_ifd(0x8769)
        sub[0x9003] = "2026:11:03 10:15:00"
        sub[0x829A] = 1 / 125
        sub[0x829D] = 1.7
        sub[0x8827] = 50
        sub[0xA002] = 4032
        sub[0xA003] = 3024
        gps = exif.get_ifd(0x8825)
        gps[1] = "N"
        gps[2] = (34.0, 39.0, 4.68)
        gps[3] = "E"
        gps[4] = (135.0, 30.0, 23.4)
        path = os.path.join(self.dir, "p.jpg")
        Image.new("RGB", (8, 8)).save(path, "JPEG", exif=exif.tobytes())
        info = mediainfo.read(path)
        self.assertEqual(info.taken, datetime(2026, 11, 3, 10, 15))
        self.assertEqual(info.camera, "Google Pixel 8")
        self.assertEqual((info.width, info.height), (3024, 4032))  # 縦向きなので入れ替え
        self.assertEqual(info.exposure, "1/125 秒")
        self.assertEqual(info.fnumber, "F1.7")
        self.assertAlmostEqual(info.lat, 34.6513, places=3)
        self.assertAlmostEqual(info.lon, 135.5065, places=3)

    @unittest.skipUnless(HAS_HEIC_TOOLS, "heif-enc / exiftool がありません")
    def test_heic(self):
        jpg = os.path.join(self.dir, "base.jpg")
        Image.new("RGB", (64, 48), (10, 100, 200)).save(jpg)
        heic = os.path.join(self.dir, "IMG_0001.HEIC")
        subprocess.run(["heif-enc", "-q", "60", "-o", heic, jpg], check=True, capture_output=True)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-Make=Apple", "-Model=iPhone 15",
                        "-DateTimeOriginal=2026:11:04 09:30:12", heic], check=True)
        info = mediainfo.read(heic)
        self.assertEqual(info.taken, datetime(2026, 11, 4, 9, 30, 12))
        self.assertEqual((info.width, info.height), (64, 48))
        self.assertEqual(info.model, "iPhone 15")


class RenameByDateTest(Base):
    def test_videos_and_photos_by_date(self):
        utc = datetime(2026, 11, 5, 1, 20, 30, tzinfo=timezone.utc)
        mp4 = self.write("VID_1.mp4", make_mp4(utc))
        mov = self.write("IMG_2.MOV", make_mp4(None, apple={"com.apple.quicktime.creationdate":
                                                            "2026-11-06T18:45:10+0900"}))
        plan = renamer.make_plan([mp4, mov], renamer.Rule(mode="date"))
        local = utc.astimezone().replace(tzinfo=None)
        self.assertEqual([it.new for it in plan],
                         [local.strftime("%Y-%m-%d_%H%M%S") + ".mp4", "2026-11-06_184510.MOV"])
        self.assertEqual([it.note for it in plan], ["", ""])


if __name__ == "__main__":
    unittest.main()
