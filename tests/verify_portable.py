# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只读核对自建 Windows 候选。检查 ZIP 和已解压目录中的每个文件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

from build_windows import APP_TITLE, ARCHIVE, GUIDES, ROOT, assets, sha256
from drawing.millwork.fields import template
from drawing.millwork.form import WORD_TEMPLATE, load_form


def require(condition, subject):
    if not condition:
        raise ValueError(f"候选核对未通过，检查项目为 {subject}")


def verify(root):
    from PyInstaller.archive.readers import CArchiveReader

    app = (root / "dist" / APP_TITLE) if (root / "dist").is_dir() else root / APP_TITLE
    sums = {}
    for line in (root / "SHA256SUMS.txt").read_text(encoding="utf-8-sig").splitlines():
        digest, name = line.split("  ", 1)
        require(re.fullmatch(r"[0-9a-f]{64}", digest) and re.fullmatch(r"[A-Za-z0-9_.-]+", name), "清单格式")
        require(name not in sums and sha256(root / name) == digest, name)
        sums[name] = digest
    require(ARCHIVE in sums and "Millwork-Brief-zh-CN.docx" in sums, "便携包与模板校验值")
    require(load_form(app / WORD_TEMPLATE) == template(), "空白模板")
    require(sums["Millwork-Brief-zh-CN.docx"] == sha256(app / WORD_TEMPLATE), "包外模板")
    checks = {}
    for path in app.rglob("*"):
        require(not path.is_junction() and not path.is_symlink(), path.name)
        if path.is_file():
            checks[path.relative_to(app.parent).as_posix()] = sha256(path)
    with ZipFile(root / ARCHIVE) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        require(
            len(members) == len(checks) == len({m.filename.casefold() for m in members}), "文件数量及重名"
        )
        require(set(checks) == {m.filename for m in members}, "完整文件清单")
        for item in members:
            with archive.open(item) as stream:
                require(
                    hashlib.file_digest(stream, "sha256").hexdigest() == checks[item.filename], item.filename
                )
            name = Path(item.filename).name.lower()
            require(
                not name.endswith((".dxf", ".dwg", ".pdf", ".xlsx", ".csv", ".xls", ".env", ".token", ".key"))
                and not name.startswith((".env.", ".git"))
                and name not in {"company.json", "quote_config.json", "设计知识.json", "review.json"},
                name,
            )
    for guide in GUIDES:
        require(guide.read(ROOT, packaged=False) == guide.read(app, packaged=True), guide.title)
    for filename, digest in assets.CHECKSUMS.items():
        require(sha256(app / "_internal" / "ocr_models" / filename) == digest, filename)
    for name in ("LICENSE", "NOTICE"):
        require(sha256(app / name) == sha256(ROOT / name), name)
    required = {
        "httpx2",
        "socksio",
        "httpcore2",
        "httpcore2._backends.anyio",
        "anyio._backends._asyncio",
        "drawing.assistant.model",
        "drawing.ui.studio",
        "drawing.ai_transport",
        "drawing.mcp.server",
    }
    entries = {}
    for name in (APP_TITLE + ".exe", APP_TITLE + "MCP.exe"):
        archive = CArchiveReader(str(app / name)).open_embedded_archive("PYZ.pyz")
        require(required.issubset(archive.toc), name + " 运行库")
        entries[name] = {"modules": len(archive.toc), "sha256": sha256(app / name)}
    licenses = [d for d in (app / "第三方许可").iterdir() if d.is_dir()]
    require(licenses and all(any(d.rglob("*")) for d in licenses), "第三方许可")
    return {
        "archive": sums,
        "verified_files": len(checks),
        "files_digest": hashlib.sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest(),
        "guides": len(GUIDES),
        "licenses": len(licenses),
        "ocr_models": len(assets.CHECKSUMS),
        "entries": entries,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="构建或解压根目录，包含 ZIP、清单和独立模板")
    print(json.dumps(verify(parser.parse_args().directory), ensure_ascii=False, indent=2))
