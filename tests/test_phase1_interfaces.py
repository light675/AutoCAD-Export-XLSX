# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""两条业务线的公共入口、兼容导入和模块依赖约定。"""

from __future__ import annotations

import ast
import inspect
import unittest
from importlib.util import resolve_name
from pathlib import Path

import desktop_checks
import export_cli
from drawing import api, assemblies, documents, files, pipeline
from drawing.api import protocol
from drawing.conversion import checks, output, reader, workbook
from drawing.correction import index, plan, write
from drawing.mcp import documents as mcp_documents
from drawing.millwork import plan as millwork
from drawing.naming import reference, source, suggest


class ModuleContracts(unittest.TestCase):
    def test_conversion_compatibility_exports_and_signatures(self):
        for module, names in (
            (reader, ("HandleWarnings", "Parsed", "parse", "sample_drawing")),
            (output, ("ExportFolder",)),
            (workbook, ("write",)),
        ):
            for name in names:
                self.assertIs(getattr(pipeline, name), getattr(module, name))
        for name in ("check_tables", "price_snapshot", "statistics", "drawing_clients"):
            self.assertIs(getattr(desktop_checks, name), getattr(checks, name))
        self.assertIs(desktop_checks.make_result, workbook.make_result)
        self.assertIs(export_cli.unused, files.unused)
        self.assertIs(documents.price_snapshot, checks.price_snapshot)
        for function, params in (
            (pipeline.parse, ["source", "project", "stage", "progress", "with_locator"]),
            (pipeline.write, ["parsed", "lines", "stage", "progress"]),
            (pipeline.export_to_stage, ["source", "stage", "project", "progress", "with_locator"]),
            (pipeline.Parsed.check, ["self", "progress"]),
        ):
            signature = inspect.signature(function).parameters
            self.assertEqual(list(signature), params)
            self.assertTrue(callable(signature["progress"].default))
            if "with_locator" in signature:
                self.assertIs(signature["with_locator"].kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertIs(signature["with_locator"].default, False)
        self.assertIsNone(inspect.signature(pipeline.parse).parameters["stage"].default)

    def test_shared_assembly_and_reference_calls(self):
        for entry in (protocol, mcp_documents, millwork):
            self.assertIs(entry.check_model, assemblies.check_model)
        for entry in (protocol, mcp_documents):
            self.assertIs(entry.model_summary, assemblies.model_summary)
            self.assertIs(entry.plan_names, suggest.plan_names)
            self.assertIs(entry.read_previewed_table, source.read_previewed_table)
        self.assertIs(assemblies.check_assembly, api.check_assembly)
        self.assertIs(assemblies.read_model, api.read_model)
        self.assertIs(documents.reference_rows, reference.reference_rows)
        self.assertIs(suggest.reference_rows, reference.reference_rows)
        self.assertIs(plan.known_reference, reference.known_reference)
        self.assertIs(index.file_hash, files.checksum)
        self.assertIs(source.checksum, files.checksum)
        self.assertIs(api.plan_corrections, plan.create)
        self.assertIs(api.save_corrected_copy, write.store_copy)

    def test_business_modules_do_not_import_protocol_or_ui(self):
        forbidden = (
            "drawing.api",
            "drawing.mcp",
            "drawing.ui",
            "desktop_app",
            "desktop_checks",
            "export_cli",
            "PySide6",
            "PyQt5",
            "PyQt6",
        )
        for module in (
            assemblies,
            documents,
            files,
            pipeline,
            reader,
            checks,
            output,
            workbook,
            reference,
            source,
            suggest,
            index,
            plan,
            write,
        ):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    prefix = resolve_name("." * node.level + (node.module or ""), module.__package__)
                    names = [f"{prefix}.{alias.name}" for alias in node.names]
                else:
                    continue
                for name in names:
                    self.assertFalse(
                        any(name == base or name.startswith(base + ".") for base in forbidden),
                        f"{module.__name__} 导入了 {name}",
                    )
