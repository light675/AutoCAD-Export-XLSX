# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""模拟设备选择、取消和驱动返回图片。无需接触物理扫描仪。"""

from __future__ import annotations

import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from drawing.scans.acquire import MAXIMIZE_QUALITY, SCANNER, TIFF, _acquire, status, store
from drawing.scans.pages import images
from drawing.scans.stack import merge_images
from drawing.scans.types import ScanSettings


def fixture(kind="TIFF"):
    picture = Image.new("RGB", (350, 171), "white")
    buf = io.BytesIO()
    kw = dict(save_all=True, append_images=[Image.new("RGB", (120, 90), "red")]) if kind == "TIFF" else {}
    picture.save(buf, kind, **kw)
    raw = buf.getvalue()
    return SimpleNamespace(SaveFile=lambda path: Path(path).write_bytes(raw)), raw


class InputScan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "扫描原稿"

    def test_never_select_camera_only_or_start_from_status(self):
        devices = [SimpleNamespace(Type=2), SimpleNamespace(Type=3)]
        factory = Mock(return_value=SimpleNamespace(DeviceInfos=devices))
        with self.assertRaisesRegex(ValueError, "WIA 扫描仪"):
            _acquire(factory, self.folder)
        factory.assert_called_once_with("WIA.DeviceManager")
        self.assertFalse(self.folder.exists())
        with patch("drawing.scans.acquire.sys.platform", "linux"):
            state = status()
        self.assertEqual(state.count, 0)
        self.assertIn("文件导入", state.message)

    def test_cancel_returns_without_file(self):
        factory = Mock()
        factory.return_value.DeviceInfos = [SimpleNamespace(Type=1)]
        ask = factory.return_value.ShowAcquireImage
        ask.return_value = None
        self.assertIsNone(_acquire(factory, self.folder))
        self.assertFalse(list(self.folder.iterdir()))
        ask.assert_called_once_with(SCANNER, 0, MAXIMIZE_QUALITY, TIFF, True, True, False)

    def test_no_replacement_when_scanning_in_one_second(self):
        photo, raw = fixture("PNG")
        with patch("drawing.scans.acquire.datetime") as clock:
            clock.now.return_value = datetime(2026, 1, 20, 11, 2, 31)
            a = store(photo, self.folder)
            b = store(photo, self.folder)
        self.assertNotEqual(a.path, b.path)
        self.assertEqual(a.path.suffix, ".png")
        self.assertEqual(a.path.read_bytes(), raw)
        self.assertEqual(b.path.read_bytes(), raw)
        self.assertEqual((a.width, a.height, a.pages), (350, 171, 1))
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_multipage_goes_to_same_ocr_pipeline(self):
        image, data = fixture()
        factory = Mock()
        factory.return_value.DeviceInfos = [SimpleNamespace(Type=1)]
        factory.return_value.ShowAcquireImage.return_value = image
        out = _acquire(factory, self.folder)
        self.assertEqual(out.path.read_bytes(), data)
        self.assertEqual(out.pages, 2)
        frames = [(n, total, p.size) for n, total, p in images(out.path, ScanSettings())]
        self.assertEqual(frames, [(1, 2, (350, 171)), (2, 2, (120, 90))])

    def test_invalid_transfer_leaves_no_partial_scans(self):
        bad = SimpleNamespace(SaveFile=lambda path: Path(path).write_bytes(b"wrong"))
        with self.assertRaisesRegex(ValueError, "无法完整读取"):
            store(bad, self.folder)
        with patch("drawing.scans.acquire.MAX_INPUT_PIXELS", 42):
            with self.assertRaisesRegex(ValueError, "像素"):
                store(fixture()[0], self.folder)
        self.assertFalse(list(self.folder.iterdir()))

    def test_merge_preserves_chosen_order_pages_and_transparency(self):
        a = store(fixture()[0], self.folder)
        b = self.folder / "透明.png"
        Image.new("RGBA", (317, 63), (30, 40, 80, 0)).save(b)
        c = self.folder / "方向.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (154, 27), "blue").save(c, exif=exif)
        paths = [b, a.path, c]
        originals = [p.read_bytes() for p in paths]
        with patch("sys.unraisablehook") as unhandled:
            merged = merge_images(paths, self.folder)
            unhandled.assert_not_called()
        self.assertEqual([p.read_bytes() for p in paths], originals)
        self.assertEqual(merged.suffix, ".tif")
        result = [(pic.size, pic.getpixel((0, 0))) for _, _, pic in images(merged, ScanSettings())]
        self.assertEqual([r[0] for r in result], [(317, 63), (350, 171), (120, 90), (27, 154)])
        self.assertEqual(result[0][1], (255, 255, 255))
        self.assertEqual(result[2][1], (255, 0, 0))

    def test_merge_checks_limits_and_source_changes(self):
        a = store(fixture()[0], self.folder).path
        b = store(fixture("PNG")[0], self.folder).path
        with self.assertRaisesRegex(ValueError, "不同"):
            merge_images([a, a], self.folder)
        with patch("drawing.scans.stack.MAX_PAGES", 2):
            with self.assertRaisesRegex(ValueError, "超过 2 页"):
                merge_images([a, b], self.folder)
        with patch("drawing.scans.stack.MAX_RAW", 100):
            with self.assertRaisesRegex(ValueError, "过大"):
                merge_images([a, b], self.folder)

        def progress(message):
            if "回读" in message:
                with a.open("ab") as f:
                    f.write(b"changed")

        with self.assertRaisesRegex(ValueError, "原稿有变化"):
            merge_images([a, b], self.folder, progress=progress)
        self.assertEqual(set(self.folder.iterdir()), {a, b})
