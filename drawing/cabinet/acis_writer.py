# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在 R2018 DXF 中以实际顶点保存轴对齐的单块方板。"""

from __future__ import annotations


def write_box(entity, center, size):
    from ezdxf.acis import api
    from ezdxf.acis.mesh import lump_from_mesh
    from ezdxf.render import forms

    # ezdxf 1.4.4 的 body_from_mesh 会把中心移到 transform 的文本参数中。
    # 六位有效数字会让 10301.03333 变成 10301，超出 0.01 mm 的复核公差。
    # 单个正方体网格已经闭合且顶点无重复，可直接以 SAB 双精度坐标保存。
    mesh = forms.cube().scale(*size).translate(*center)
    body = api.Body()
    body.append_lump(lump_from_mesh(mesh))
    api.export_dxf(entity, [body])
