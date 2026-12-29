# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""公共文件格式集合与尺寸上限。"""

from __future__ import annotations

import re

from drawing.scans.types import SCAN_SUFFIXES

MIB = 1024 * 1024
MAX_FILE = 32 * MIB
MAX_BODY = 48 * MIB
MAX_RESULT = 64 * MIB
TABLE = {".csv", ".xlsx"}
SOURCE = TABLE | {".dxf", ".dwg"} | SCAN_SUFFIXES
REFERENCES = TABLE | {".dxf", ".dwg"}
CABINET = REFERENCES | {".json"}
RESERVED = re.compile(r"^(?:CON|AUX|NUL|PRN|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])(?:\s*\.|$)", re.I)
