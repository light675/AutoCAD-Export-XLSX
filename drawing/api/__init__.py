# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""无需 Qt 的公共 Python 接口。所有网络能力均需显式启用。"""

from desktop_models import VERSION, Project, Result
from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.exchange import from_payload, read_model, to_payload
from drawing.cabinet.layout import Design, build
from drawing.cabinet.report import export_workbook as export_cabinet
from drawing.naming.offline import LocalModel
from drawing.naming.offline import infer as local_suggestions
from drawing.naming.provider import Config as ModelConfig
from drawing.naming.provider import request_names, safe_rows
from drawing.naming.report import write_review
from drawing.naming.save import write_names
from drawing.naming.suggest import plan_names
from drawing.offers.delivery import export_offer, preview_offer
from drawing.revisions.match import compare_documents
from drawing.revisions.report import export_comparison
from drawing.scans.types import ScanSettings

from .documents import analyze, export_document, trial_assembly

__all__ = [
    "Project",
    "Result",
    "VERSION",
    "analyze",
    "export_document",
    "compare_documents",
    "export_comparison",
    "preview_offer",
    "export_offer",
    "trial_assembly",
    "ScanSettings",
    "Options",
    "check_assembly",
    "from_payload",
    "to_payload",
    "read_model",
    "Design",
    "build",
    "export_cabinet",
    "ModelConfig",
    "LocalModel",
    "local_suggestions",
    "request_names",
    "safe_rows",
    "write_names",
    "write_review",
    "plan_names",
]
