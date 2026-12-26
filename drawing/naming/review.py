# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""保留每一路证据，分歧留给用户裁决。导出与界面使用相同的判断。"""

from __future__ import annotations

from dataclasses import dataclass

from .suggest import Plan
from .types import Suggestion


@dataclass(frozen=True)
class Review:
    local: Suggestion | None
    model: Suggestion | None
    options: tuple[str, ...]
    choice: Suggestion | None

    @property
    def conflict(self):
        return len(self.options) > 1

    @property
    def agreed(self):
        return bool(self.model and self.local and self.local.name == self.model.name)

    def state(self, accepted: bool):
        if accepted:
            return "已采纳"
        if self.conflict:
            return "有分歧"
        if self.agreed:
            return "建议一致"
        if self.choice:
            return "待确认"
        if self.options:
            return "待辨别"
        return "缺依据"


def compare(plan: Plan, key: str, model: Suggestion | None = None, manual: str = "") -> Review:
    """不同名称一律并列，避免模型高分掩盖原始标注或覆盖人工修改。"""
    local = plan.suggestions.get(key)
    alternatives = plan.alternatives.get(key, [])
    choices = [item.name for item in (local, model) if item]
    options = tuple(dict.fromkeys([*choices, *alternatives]))
    if manual:
        choice = Suggestion(key, manual, 1.0, "人工填写", "经人工修改或从候选中选择。")
    elif alternatives or len(options) > 1:
        choice = None
    else:
        choice = local or model
    return Review(local, model, options, choice)
