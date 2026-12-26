# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""仅在构建阶段从固定的 RapidOCR wheel 提取模型和许可，支持本地离线包。"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from drawing.scans.assets import CHECKSUMS, EDITION, LICENSES, WHEEL, WHEEL_SHA256, model_dir


def extract(wheel: Path, dest: Path) -> None:
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA256:
        raise ValueError(f"{WHEEL} 完整性校验失败")
    with ZipFile(wheel) as archive:
        files = {name: archive.read("rapidocr/models/" + name) for name in CHECKSUMS}
        for name, digest in CHECKSUMS.items():
            if hashlib.sha256(files[name]).hexdigest() != digest:
                raise ValueError(f"模型 {name} 校验失败")
        for filename, digest in LICENSES.items():
            files[filename] = archive.read(f"rapidocr-{EDITION}.dist-info/licenses/{filename}")
            if hashlib.sha256(files[filename]).hexdigest() != digest:
                raise ValueError(f"授权文件 {filename} 校验失败")
    dest.mkdir(parents=True, exist_ok=True)
    for filename, data in files.items():
        (dest / filename).write_bytes(data)
    print(f"已校验并准备 {len(CHECKSUMS)} 个离线 OCR 模型和授权文件 · {dest}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, help="已下载的 " + WHEEL)
    parser.add_argument("--dest", type=Path, default=model_dir(), help="模型目录")
    args = parser.parse_args()
    if args.wheel:
        extract(args.wheel, args.dest)
    else:
        with tempfile.TemporaryDirectory() as build:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "download",
                    "--no-deps",
                    "--only-binary=:all:",
                    "--dest",
                    build,
                    "--index-url",
                    "https://pypi.org/simple",
                    f"rapidocr=={EDITION}",
                ],
                check=True,
            )
            extract(Path(build) / WHEEL, args.dest)


if __name__ == "__main__":
    main()
