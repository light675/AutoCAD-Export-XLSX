# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""随程序提供的用户手册。开发和发布共用同一份正文。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Guide:
    title: str
    source: str
    output: str

    def read(self, folder: Path, *, packaged: bool) -> str:
        path = folder / (self.output if packaged else self.source)
        try:
            return path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return f"本地缺少可读取的《{self.title}》。请重新解压完整便携包，或在项目主页查看 {self.source}。"


GUIDES = (
    Guide("快速上手", "windows/guide.txt", "使用说明.txt"),
    Guide("识别、核查与报价", "docs/WORKBENCH.md", "指南/识别核查与报价.txt"),
    Guide("全屋木作与试画", "docs/WOODWORK.md", "指南/全屋出图指南.txt"),
    Guide("连接 AI 与 MCP", "docs/MCP.md", "指南/AI 与 MCP 指南.txt"),
    Guide("开发者接口", "docs/API.md", "指南/API 指南.txt"),
    Guide("设计对话与知识库", "docs/STUDIO.md", "指南/设计对话与知识库.txt"),
)
