# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按原始明细顺序分配行号，输出包含问题、名称依据和报价行号的可序列化结果。"""

from drawing.documents import analyze, export_document, trial_assembly

__all__ = ["analyze", "export_document", "trial_assembly"]
