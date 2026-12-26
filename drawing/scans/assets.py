# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""固定模型版本和完整性校验。运行时只查找本机文件，不启动下载。"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

EDITION = "3.10.1"
WHEEL = f"rapidocr-{EDITION}-py3-none-any.whl"
WHEEL_SHA256 = "2ee479ab844a802aaffb22b8dd3ae05b5a5f73094578cfdd533c16bf8431a31d"
DETECTOR = "PP-OCRv6_det_small.onnx"
RECOGNIZER = "PP-OCRv6_rec_small.onnx"
CLASSIFIER = "ch_ppocr_mobile_v2.0_cls_mobile.onnx"
LICENSES = {
    "LICENSE": "3e0af25fdd06aa9586ae97adb00ea927ebe5a3805ac77d2d3a81ce5f55693333",
    "MODEL_LICENSES.md": "7eb62bd5765467f8b6f1b610054b414c0e21cb9e32b1b70fb487b13363e6798a",
}
CHECKSUMS = {
    DETECTOR: "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    RECOGNIZER: "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    CLASSIFIER: "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}


def model_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "ocr_models"
    root = Path(__file__).resolve().parents[2]
    return Path(os.getenv("CAD_EXPORT_OCR_MODELS") or root / "ocr_models")


def checked_model(name: str) -> bytes:
    try:
        data = (model_dir() / name).read_bytes()
    except OSError as exc:
        raise ValueError(
            "缺少离线 OCR 模型。请完整解压程序包，源码运行时请先执行 python prepare_ocr.py。"
        ) from exc
    if hashlib.sha256(data).hexdigest() != CHECKSUMS[name]:
        raise ValueError(f"模型 {name} 校验失败，请重新解压完整的发布包。")
    return data
