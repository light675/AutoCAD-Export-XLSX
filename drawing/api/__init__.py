# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""无需 Qt 的公共 Python 接口。所有网络能力均需显式启用。"""

from desktop_models import VERSION, Project, Result
from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.exchange import from_payload, read_model, to_payload
from drawing.cabinet.layout import Design, build
from drawing.cabinet.report import export_workbook as export_cabinet
from drawing.cad_query import CadReader
from drawing.correction.plan import create as plan_corrections
from drawing.correction.write import store_copy as save_corrected_copy
from drawing.millwork.amendments import propose_changes
from drawing.millwork.fields import field_guide
from drawing.millwork.fields import template as brief_template
from drawing.millwork.form import load_form, save_form
from drawing.millwork.interview import local_notes, request_notes
from drawing.millwork.knowledge import (
    Knowledge,
    Rule,
    learn_brief,
    learn_layers,
    load_knowledge,
    save_knowledge,
)
from drawing.millwork.paired_solids import compare_solids
from drawing.millwork.plan import plan_house
from drawing.millwork.questions import questions as brief_questions
from drawing.millwork.results import read_checks
from drawing.millwork.sample_review import review_sample_dxf
from drawing.millwork.sources import preview_design_sources
from drawing.millwork.stock import StockOptions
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
from drawing.sketch.operations import guide as sketch_actions
from drawing.sketch.preview import preview as preview_drawing
from drawing.sketch.service import edit as draw_sketch
from drawing.sketch.service import inspect as review_drawing

from .documents import analyze, export_document, trial_assembly

__all__ = [
    "Project",
    "Result",
    "VERSION",
    "analyze",
    "CadReader",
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
    "plan_corrections",
    "save_corrected_copy",
    "brief_template",
    "field_guide",
    "load_form",
    "save_form",
    "plan_house",
    "brief_questions",
    "read_checks",
    "compare_solids",
    "propose_changes",
    "local_notes",
    "request_notes",
    "Knowledge",
    "Rule",
    "learn_brief",
    "learn_layers",
    "load_knowledge",
    "save_knowledge",
    "preview_design_sources",
    "run_design",
    "DesignRequest",
    "approve_design",
    "sketch_actions",
    "draw_sketch",
    "preview_drawing",
    "review_drawing",
    "draw_design_sample",
    "recheck_design_sample",
    "review_sample_dxf",
    "make_sample",
    "deliver",
    "review_pair",
    "reopen_delivery",
    "quote_delivery",
    "StockOptions",
    "preview_stock",
    "request_review",
    "inspect_pair",
]


def __getattr__(name):
    # 只在调用出图时加载 PDF 引擎，基础 DXF 解析不依赖桌面环境与 MCP。
    if name in {"run_design", "DesignRequest"}:
        from drawing.assistant.session import Request, run_design

        return Request if name == "DesignRequest" else run_design
    if name == "approve_design":
        from drawing.assistant.approval import approve_design

        return approve_design
    if name == "preview_stock":
        from drawing.millwork.stock_job import preview_stock

        return preview_stock
    if name == "quote_delivery":
        from drawing.millwork.quotation import quote_delivery

        return quote_delivery
    if name == "reopen_delivery":
        from drawing.millwork.archive import reopen_delivery

        return reopen_delivery
    if name == "inspect_pair":
        from drawing.millwork.inspection import inspect_pair

        return inspect_pair
    if name == "request_review":
        from drawing.millwork.assistant import request_review

        return request_review
    if name in {"make_sample", "deliver", "review_pair", "draw_design_sample", "recheck_design_sample"}:
        from drawing.millwork import workflow

        return getattr(workflow, name)
    raise AttributeError(name)
