# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""离线 ONNX 推理。检测、方向分类与 CTC 解码各自独立，不依赖联网模型管理器。"""

from __future__ import annotations

import math
import os

import cv2
import numpy as np
import onnxruntime as ort

from .assets import CLASSIFIER, DETECTOR, RECOGNIZER, checked_model
from .imaging import Region, join_edges, rotate, suppress, tiles
from .spacing import merged_quantities, separate
from .types import MAX_BOXES, Progress, Word


def _tensor(img: np.ndarray) -> np.ndarray:
    return img.transpose(2, 0, 1).astype(np.float32) / 127.5 - 1


def _run(session: ort.InferenceSession, images: np.ndarray) -> np.ndarray:
    return session.run(None, {session.get_inputs()[0].name: images})[0]


def _session(name, options):
    return ort.InferenceSession(checked_model(name), sess_options=options, providers=["CPUExecutionProvider"])


def _batch(crops: list[np.ndarray], width: int) -> np.ndarray:
    result = np.zeros((len(crops), 3, 48, width), dtype=np.float32)
    for i, crop in enumerate(crops):
        target = min(width, max(1, math.ceil(crop.shape[1] * 48 / crop.shape[0])))
        result[i, :, :, :target] = _tensor(cv2.resize(crop, (target, 48)))
    return result


def _regions(prob, offset, crop_size, page_size) -> list[Region]:
    """从概率图恢复原页矩形。用轮廓内部的均值过滤线状噪声。"""
    ox, oy = offset
    cw, ch = crop_size
    w, h = page_size
    sx, sy = cw / prob.shape[1], ch / prob.shape[0]
    contours, _ = cv2.findContours((prob > 0.3).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    result = []
    for contour in contours:
        x, y, a, b = cv2.boundingRect(contour)
        if min(a, b) < 3 or max(a, b) < 5:
            continue
        mask = np.zeros((b, a), dtype=np.uint8)
        cv2.drawContours(mask, [contour], -1, 1, -1, offset=(-x, -y))
        score = cv2.mean(prob[y : y + b, x : x + a], mask)[0]
        if score < 0.46:
            continue
        margin = 1.56 * a * b / (2 * (a + b))
        x1 = max(0, math.floor(ox + (x - margin) * sx))
        y1 = max(0, math.floor(oy + (y - margin) * sy))
        x2 = min(w, math.ceil(ox + (x + a + margin) * sx))
        y2 = min(h, math.ceil(oy + (y + b + margin) * sy))
        guard = max(6, margin * 1.3)
        border = (
            (ox and x < guard)
            or (oy and y < guard)
            or (ox + cw < w and x + a > prob.shape[1] - guard)
            or (oy + ch < h and y + b > prob.shape[0] - guard)
        )
        result.append(Region(x1, y1, x2, y2, float(score), bool(border)))
        if len(result) > MAX_BOXES:
            raise ValueError("单页文字框过多，请先分区裁切扫描件。")
    return result


def _decode(prediction: np.ndarray, alphabet: list[str]) -> tuple[str, float]:
    """CTC 先压缩连续重复索引，再去除空白索引，保留被空白隔开的重复字符。"""
    ids = prediction.argmax(axis=1)
    keep = (ids != 0) & np.r_[True, ids[1:] != ids[:-1]]
    if not keep.any():
        return "", 0.0
    symbols = ids[keep]
    text = "".join(alphabet[i] for i in symbols).strip()
    confidence = float(prediction[np.nonzero(keep)[0], symbols].mean())
    return text, round(min(1.0, max(0.0, confidence)), 5)


class OfflineOCR:
    """按工作进程复用会话。每批限制字符总宽度，避免复杂图纸耗尽内存。"""

    def __init__(self, threads: int = 0):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads or max(1, min(4, (os.cpu_count() or 4) // 2))
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.enable_mem_pattern = False
        self.detector = _session(DETECTOR, options)
        self.classifier = _session(CLASSIFIER, options)
        self.recognizer = _session(RECOGNIZER, options)
        chars = self.recognizer.get_modelmeta().custom_metadata_map["character"].split("\n")
        self.alphabet = ["", *chars, " "]
        if self.recognizer.get_outputs()[0].shape[-1] != len(self.alphabet):
            raise ValueError("OCR 字典长度与本地模型不匹配。")

    def detect(self, image, tiled: bool = True, progress: Progress = lambda _: None) -> list[Region]:
        h, w = image.shape[:2]
        boxes = []
        patches = list(tiles(image, tiled))
        for i, (x, y, patch) in enumerate(patches, start=1):
            if len(patches) > 1:
                progress(f"检测文字区域 · 分块 {i}/{len(patches)}")
            ph, pw = patch.shape[:2]
            factor = min(2.0, 1344 / max(ph, pw))
            target = tuple(max(32, round(v * factor / 32) * 32) for v in (pw, ph))
            pixels = _tensor(cv2.resize(patch, target))[None, ...]
            prob = _run(self.detector, pixels)[0, 0]
            boxes.extend(_regions(prob, (x, y), (pw, ph), (w, h)))
            if len(boxes) > MAX_BOXES * 2:
                raise ValueError("文字区域过多，请按图框拆分图片后再试。")
        regions = suppress(join_edges(boxes))
        if len(regions) > MAX_BOXES:
            raise ValueError("单页超过识别上限，请将扫描图分区后导入。")
        return regions

    def orientation(self, img, boxes: list[Region]) -> int:
        """用较长的文字行判断整页方向，排除单个数字及竖向尺寸的干扰。"""
        vectors = [b for b in boxes if max(b.width, b.height) > 1.55 * min(b.width, b.height)]
        # 短刻度线和独立数字不能压倒几行明确的横排或竖排标注。
        labels = [
            b
            for b in vectors
            if max(b.width, b.height) >= 52 and max(b.width, b.height) >= 2.2 * min(b.width, b.height)
        ]
        if len(labels) >= 3:
            vectors = labels
        if not vectors:
            return 0
        vertical = sum(b.height > b.width for b in vectors) > len(vectors) * 0.62
        angle = 90 if vertical else 0
        candidates = [b for b in vectors if (b.height > b.width) == vertical]
        candidates.sort(key=lambda b: -b.score * max(b.width / b.height, b.height / b.width))
        crops = [rotate(b.pixels(img), angle) for b in candidates[:16]]
        votes = _run(self.classifier, _batch(crops, 192))
        if votes[:, 1].mean() > 0.62:
            angle += 180
        return angle

    def _orient_lines(self, pairs):
        """混排图中每个长框分别验向。对短数字、小字和不确定方向维持整页选择。"""
        candidates = [
            (i, crop)
            for i, (_, crop) in enumerate(pairs)
            if crop.shape[1] >= max(52, 2.6 * crop.shape[0]) and crop.shape[0] >= 7
        ]
        for start in range(0, len(candidates), 16):
            batch = candidates[start : start + 16]
            votes = _run(self.classifier, _batch([crop for _, crop in batch], 192))
            for (index, crop), scores in zip(batch, votes):
                if scores[1] > 0.975:
                    pairs[index] = (pairs[index][0], rotate(crop, 180))

    def recognize(self, img, boxes: list[Region], progress: Progress = lambda _: None) -> list[Word]:
        words = self._recognize(img, boxes, progress)
        for index, word in enumerate(words):
            if merged_quantities(word.text):
                words[index] = separate(word, img, self._recognize)
        return words

    def _recognize(self, img, boxes, progress=lambda _: None):
        pairs = []
        for b in boxes:
            crop = b.pixels(img)
            if b.height > 1.55 * b.width:
                crop = rotate(crop, 270)
            pairs.append((b, crop))
        self._orient_lines(pairs)
        pairs.sort(key=lambda item: item[1].shape[1] / item[1].shape[0])
        words = []
        i = 0
        while i < len(pairs):
            chunk = pairs[i : i + 6]
            width = max(96, max(math.ceil(c.shape[1] * 48 / c.shape[0]) for _, c in chunk))
            width = min(1536, math.ceil(width / 32) * 32)
            chunk = chunk[: max(1, 2304 // width)]
            predictions = _run(self.recognizer, _batch([c for _, c in chunk], width))
            for (box, _), prediction in zip(chunk, predictions):
                value, confidence = _decode(prediction, self.alphabet)
                if value:
                    words.append(Word(value, confidence, *box.box))
            i += len(chunk)
            if i % 48 == 0 or i == len(pairs):
                progress(f"识别文字 · {i}/{len(pairs)}")
        return sorted(words, key=lambda b: (b.cy, b.cx))
