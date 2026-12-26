# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""由服务端字段、类型和词表生成 OpenAPI 3.1 文档，避免单独维护第二份词表。"""

from __future__ import annotations

from dataclasses import asdict

from desktop_models import VERSION, Project
from drawing.cabinet.checks import Options
from drawing.cabinet.layout import Design
from drawing.cabinet.model import ROLES
from drawing.cabinet.tryfit import JOINTS
from drawing.naming.terms import ALLOWED_HINTS
from drawing.offers.model import IDENTITY_LIMITS

TEXT = {"type": "string"}
NUMBER = {"type": "number"}
FLAG = {"type": "boolean"}
OPTIONAL_NUMBER = {"type": ["number", "null"]}
TRIPLE = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}


def obj(properties, required=(), *, extra=False):
    return {
        "type": "object",
        "properties": properties,
        "additionalProperties": extra,
        "required": list(required),
    }


def arr(schema):
    return {"type": "array", "items": schema}


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def defaults(instance):
    types = {bool: "boolean", float: "number", int: "integer", str: "string"}
    return {
        key: {"type": types[type(v)], "default": v} for key, v in asdict(instance).items() if type(v) in types
    }


def definitions():
    project = defaults(Project())
    del project["save_csv"]
    project.update(
        prices={"type": "object", "additionalProperties": {"type": "number", "minimum": 0}},
        sheet_size={"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2},
        logo=ref("InputFile"),
        layouts=arr(TEXT),
        frame_layers=arr(TEXT),
        part_layers=arr(TEXT),
        scan=obj(
            {
                "rotation": {"enum": ["auto", "0", "90", "180", "270"]},
                "dpi": {"type": "integer", "minimum": 72, "maximum": 400},
                "first": {"type": "integer", "minimum": 1},
                "last": {"type": ["integer", "null"]},
                "tile": FLAG,
                "pdf_text": FLAG,
                "threshold": {"type": "number", "minimum": 0, "maximum": 1},
            }
        ),
    )
    panel = obj(
        {
            "code": TEXT,
            "name": TEXT,
            "size": TRIPLE,
            "center": TRIPLE,
            "rotation": TRIPLE,
            "group": TEXT,
            "role": {"enum": list(ROLES)},
            "anchor": FLAG,
            "hinge": {"enum": ["", "left", "right"]},
            "source": TEXT,
        },
        ["code", "name", "center", "size"],
    )
    upload = {"filename": TEXT, "data": {"type": "string", "contentEncoding": "base64"}}
    model = obj(
        {
            "version": {"const": 1},
            "unit": {"const": "mm"},
            "panels": arr(panel),
            "inferred": FLAG,
            "origin": TEXT,
            "notes": arr(TEXT),
            "limits": {
                "type": "object",
                "additionalProperties": obj({"low": TRIPLE, "high": TRIPLE}, ["low", "high"]),
            },
        },
        ["panels"],
    )
    return {
        "InputFile": obj(upload, upload.keys()),
        "OutputFile": obj({**upload, "sha256": TEXT}, ["filename", "data", "sha256"]),
        "Project": obj(project),
        "OfferIdentity": obj(
            {key: {"type": "string", "maxLength": limit} for key, limit in IDENTITY_LIMITS.items()}
        ),
        "OfferItem": obj(
            {
                "code": TEXT,
                "name": TEXT,
                "size_mm": TEXT,
                "pieces": {"type": ["integer", "null"]},
                "unit": TEXT,
                "quantity": TEXT,
                "price": TEXT,
                "amount": TEXT,
                "fee": FLAG,
            },
            ["code", "name", "size_mm", "pieces", "unit", "quantity", "price", "amount", "fee"],
        ),
        "OfferPreview": obj(
            {
                "identity": ref("OfferIdentity"),
                "offer_id": TEXT,
                "logo_sha256": {"type": ["string", "null"]},
                "currency": {"const": "CNY"},
                "total": TEXT,
                "items": arr(ref("OfferItem")),
                **{
                    key: {"type": "integer"}
                    for key in ("products", "fees", "pending", "excluded", "zero_amount")
                },
            },
            ["offer_id", "identity", "currency", "total", "items", "pending", "excluded"],
        ),
        "Assembly": model,
        "AIEntry": obj(
            {
                "id": {"type": "string", "pattern": "^S[1-9][0-9]{0,3}R[1-9][0-9]{0,7}$"},
                "mm": {**TRIPLE, "items": OPTIONAL_NUMBER},
                "qty": OPTIONAL_NUMBER,
                "hints": {**arr({"enum": sorted(ALLOWED_HINTS)}), "maxItems": 12},
            },
            ["id", "mm", "qty", "hints"],
        ),
        "Suggestion": obj(
            {"key": TEXT, "name": TEXT, "confidence": NUMBER, "method": TEXT, "reason": TEXT}, ["key", "name"]
        ),
        "Error": obj(
            {"error": obj({"status": {"type": "integer"}, "message": TEXT}, ["status", "message"])}, ["error"]
        ),
        "Changes": {
            "type": "object",
            "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 80},
            "minProperties": 1,
        },
    }


def _response(content):
    return {"description": "JSON", "content": {"application/json": {"schema": content}}}


def _operation(title, operation, schema=None, response=None):
    result = {
        "operationId": operation,
        "summary": title,
        "responses": {"200": _response(response or {"type": "object"}), "default": _response(ref("Error"))},
    }
    if schema:
        result["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema}}}
    return result


def specification(port=8765):
    source = {"file": ref("InputFile")}
    preview = {**source, "reference": ref("InputFile"), "include_evidence": FLAG}
    edits = {"document_id": TEXT, "changes": ref("Changes")}
    project = {"project": ref("Project")}
    output = {"file": ref("OutputFile")}
    rows = {
        "document_id": TEXT,
        "rows": arr(obj({"id": TEXT, "suggestion": ref("Suggestion")}, ["id"], extra=True)),
        "ai_rows": arr(ref("AIEntry")),
    }
    cabinet = obj(
        {
            **source,
            **project,
            "options": obj(defaults(Options())),
            "design": obj(defaults(Design())),
            "assembly": ref("Assembly"),
            "unit": {"enum": ["mm", "cm", "m", "in"]},
            "include_excel": FLAG,
            "include_model": FLAG,
            "trial": obj(
                {
                    "id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    "confirmed": {"const": True},
                    "joint": {"enum": list(JOINTS)},
                    "rear": FLAG,
                },
                ["id", "confirmed"],
            ),
        }
    )
    cabinet["oneOf"] = [{"required": [name]} for name in ("design", "assembly", "file")]
    cabinet["dependentSchemas"] = {"trial": {"required": ["file"], "not": {"required": ["unit"]}}}
    export = obj({**source, **project, **edits}, ["file"])
    export["dependentRequired"] = {"changes": ["document_id"], "document_id": ["changes"]}
    customer = {**source, "identity": ref("OfferIdentity"), "logo": ref("InputFile")}
    operations = {
        "compare": (
            "比较两份板件表或 CAD 目录、材料与设备标注",
            "compareDocuments",
            obj(
                {
                    "before": ref("InputFile"),
                    "after": ref("InputFile"),
                    "before_project": ref("Project"),
                    "after_project": ref("Project"),
                    "include_excel": FLAG,
                    "include_evidence": FLAG,
                    "include_same": FLAG,
                    "actions_only": FLAG,
                    "catalog_only": FLAG,
                },
                ["before", "after"],
            ),
            obj(
                {
                    "mode": {"type": "string", "enum": ["catalog"]},
                    "sections": {"type": "object"},
                    "before_rows": {"type": "integer"},
                    "after_rows": {"type": "integer"},
                    "action_summary": {"type": "object", "additionalProperties": {"type": "integer"}},
                    "counts": {"type": "object", "additionalProperties": {"type": "integer"}},
                    "warnings": arr(TEXT),
                    "rows": arr({"type": "object"}),
                    "truncated": FLAG,
                    **output,
                },
                ["before_rows", "after_rows", "counts", "warnings", "rows", "truncated"],
            ),
        ),
        "offers/preview": (
            "核对客户报价与未计入数量",
            "previewOffer",
            obj(customer, ["file"]),
            ref("OfferPreview"),
        ),
        "offers/export": (
            "确认后输出独立的客户单",
            "exportOffer",
            obj(
                {
                    **customer,
                    "format": {"enum": ["xlsx", "pdf"]},
                    "offer_id": TEXT,
                    "confirmed": {"const": True},
                },
                ["file", "offer_id", "confirmed", "format"],
            ),
            obj({**output, "offer_id": TEXT}, ["file", "offer_id"]),
        ),
        "parse": (
            "解析图纸或表格",
            "parseDocument",
            obj({**preview, **project}, ["file"]),
            obj(
                {
                    **rows,
                    "trial_candidates": arr(
                        obj(
                            {
                                "id": TEXT,
                                "joint": {"enum": list(JOINTS)},
                                "quote_rows": arr({"type": "integer"}),
                                "summary": {"type": "object"},
                            },
                            ["id", "joint", "quote_rows", "summary"],
                        )
                    ),
                },
                rows.keys(),
                extra=True,
            ),
        ),
        "export": ("生成报价表或清单", "exportDocument", export, obj(output, ["file"], extra=True)),
        "names/preview": (
            "预览缺名行与候选",
            "previewNames",
            obj(preview, ["file"]),
            obj(rows, rows.keys(), extra=True),
        ),
        "names/suggest": (
            "请求已配置的模型",
            "suggestNames",
            obj(
                {"rows": {**arr(ref("AIEntry")), "minItems": 1, "maxItems": 24}, "consent": {"const": True}},
                ["rows", "consent"],
            ),
            obj(
                {"suggestions": arr(ref("Suggestion")), "unresolved": arr(TEXT)},
                ["suggestions", "unresolved"],
            ),
        ),
        "names/apply": (
            "生成补名副本",
            "applyNames",
            obj({**source, **edits}, ["file", "document_id", "changes"]),
            obj(output, ["file"], extra=True),
        ),
        "cabinets/check": (
            "三维柜体检查",
            "checkCabinet",
            cabinet,
            obj(
                {**output, "findings": arr({"type": "object"}), "assembly": ref("Assembly")},
                ["findings"],
                extra=True,
            ),
        ),
    }
    paths = {"/v1/" + name: {"post": _operation(*spec)} for name, spec in operations.items()}
    paths["/v1/health"] = {"get": _operation("服务状态", "health")}
    paths["/v1/openapi.json"] = {"get": _operation("接口定义", "openapi")}
    return {
        "openapi": "3.1.0",
        "info": {"title": "图纸出表 · 本机 API", "version": VERSION},
        "servers": [{"url": f"http://127.0.0.1:{port}"}],
        "security": [{"bearerAuth": []}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}},
            "schemas": definitions(),
        },
    }
