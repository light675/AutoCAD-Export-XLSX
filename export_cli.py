# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""一键导出和两个原有命令共用的入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def parser_for(mode: str):
    parser = argparse.ArgumentParser(
        description={
            "all": "将 DWG 或 DXF 导出为 Excel 和 CSV，也可单独传入下料 CSV 或 XLSX。",
            "csv": "导出 DWG 或 DXF 的下料、加工、图纸和核查 CSV。",
            "xlsx": "将下料 CSV 或 XLSX 转成可打印的 Excel 报价表。",
        }[mode]
    )
    parser.add_argument("files", nargs="*", type=Path, help="文件或文件夹，可一次传入多个")
    parser.add_argument("-o", "--output-dir", type=Path, help="输出目录，默认在输入文件旁")
    if mode != "xlsx":
        parser.add_argument("--frame-layer", action="append", help="指定图框层，多个图层可重复给出")
        parser.add_argument("--part-layer", action="append", help="指定部件层，多个图层可重复给出")
        parser.add_argument("--layout", action="append", help="只扫描指定布局，可重复使用，如 Model")
        parser.add_argument(
            "--drawing-unit",
            choices=("mm", "cm", "m", "in"),
            default="mm",
            help="几何坐标单位，默认 mm。文字标注另按标明的单位换算",
        )
    if mode == "all":
        parser.add_argument("--choose", action="store_true", help="打开多文件选择框")
    return parser


def choose_files():
    import tkinter as tk
    from tkinter import filedialog

    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        return [
            Path(f)
            for f in filedialog.askopenfilenames(
                title="选择 CAD 图纸或下料 CSV 或 XLSX（可多选）",
                filetypes=[
                    ("图纸和下料表", "*.dxf *.dwg *.csv *.xlsx"),
                    ("CAD 图纸", "*.dxf *.dwg"),
                    ("下料表", "*.csv *.xlsx"),
                ],
            )
        ]
    except tk.TclError as exc:
        raise RuntimeError(str(exc)) from exc
    finally:
        if root is not None:
            root.destroy()


def find_files(folder, mode):
    files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("~$"))
    if mode != "xlsx":
        drawings = [p for p in files if p.suffix.lower() in (".dxf", ".dwg")]
        unsupported = sum(p.suffix.lower() in {".dwf", ".dwfx"} for p in files)
        if unsupported:
            print(f"  [提示] {folder} 另有 {unsupported} 个 DWF / DWFx 文件，需用源图另存为 DXF。")
        if drawings or mode == "csv":
            return drawings
    latest = [p for p in files if p.name.lower().endswith("_1_最新定稿下料表.csv")]
    stems = {p.stem.removesuffix("_1_最新定稿下料表") for p in latest}
    old = [
        p
        for p in files
        if p.name.lower().endswith("_1_拆单下料表.csv") and p.stem.removesuffix("_1_拆单下料表") not in stems
    ]
    return latest + old


def unused(path: Path, *, folder=False):
    """同名结果保留，保护之前手填的单价和备注。"""
    candidate, index = path, 1
    while candidate.exists():
        index += 1
        candidate = path.with_name(f"{path.name}_{index}" if folder else f"{path.stem}_{index}{path.suffix}")
    return candidate


def export_one(path: Path, args, mode: str):
    ext = path.suffix.lower()
    if not path.is_file():
        raise FileNotFoundError(f"找不到文件 {path}")
    out = args.output_dir or path.parent
    if ext in (".csv", ".xlsx") and mode != "csv":
        from csv_to_quote_xlsx import convert_csv_to_xlsx, quote_name

        return convert_csv_to_xlsx(path, unused(out / quote_name(path)))
    if ext in (".dwf", ".dwfx"):
        raise ValueError(f"暂不直接读取 {ext.upper()}。请用原始 CAD 源图另存为 DXF，修改后缀无效。")
    if ext not in (".dxf", ".dwg") or mode == "xlsx":
        raise ValueError("此命令需要下料 CSV 或 XLSX" if mode == "xlsx" else "此命令需要 DWG 或 DXF 图纸")
    from dxf_reader import FRAME_LAYERS, PROCESS_LAYERS
    from export_factory_csv import numbered_reports, process_dxf

    destination = unused(out / f"{path.stem}_导出", folder=True)
    if mode == "all":
        csv_dir = destination / "CSV"
    elif any((out / f"{path.stem}_{i}_{title}.csv").exists() for i, _, title, _ in numbered_reports()):
        csv_dir = destination
    else:
        csv_dir = out
    tables = process_dxf(
        path,
        csv_dir,
        frame_layers=args.frame_layer or FRAME_LAYERS,
        part_layers=args.part_layer or PROCESS_LAYERS,
        layouts=args.layout,
        skip_empty=mode == "all",
        drawing_unit=args.drawing_unit,
    )
    print(f"  CSV 目录  {csv_dir.resolve()}")
    if mode == "csv":
        return csv_dir

    from csv_to_quote_xlsx import create_workbook

    suffix = "定制产品报价表" if tables.latest else "图纸清单"
    if not tables.latest:
        print("  [提示] 未检测到可报价的板件。已按图纸内容整理清单，请查看核查页。")
    elif tables.outside:
        print(f"  [提示] {len(tables.outside)} 条框外候选单独保留，不计入报价。")
    return create_workbook(path, tables.latest, destination / f"{path.stem}_{suffix}.xlsx", tables=tables)


def run(mode="all", argv=None):
    args = parser_for(mode).parse_args(argv)
    if getattr(args, "choose", False) and not args.files:
        try:
            args.files = choose_files()
        except (ImportError, RuntimeError, OSError) as exc:
            print(
                f"无法打开文件选择框，请将 DWG、DXF、CSV 或 XLSX 拖到一键导出.cmd 上。{exc}", file=sys.stderr
            )
            return 1
        if not args.files:
            return 0
    failed = 0
    files = []
    if not args.files:
        files = find_files(Path.cwd(), mode)
        if not files:
            files = find_files(Path(__file__).resolve().parent, mode)
    for item in args.files:
        if item.is_dir():
            try:
                found = find_files(item, mode)
                if not found:
                    raise ValueError("目录内没有匹配的文件")
                files.extend(found)
            except (OSError, ValueError) as exc:
                print(f"[跳过] {item}  {exc}", file=sys.stderr)
                failed += 1
        else:
            files.append(item)
    if not files:
        print(
            "没有可处理的文件。请传入下料 CSV 或 XLSX。"
            if mode == "xlsx"
            else "没有可处理的文件。请传入 DWG 或 DXF 图纸。",
            file=sys.stderr,
        )
        return 1

    success = 0
    unique_files = list(dict.fromkeys(p.resolve() for p in files))
    for i, path in enumerate(unique_files, 1):
        print(f"\n[{i}/{len(unique_files)}] {path.name}", flush=True)
        try:
            if export_one(path, args, mode) is not None:
                success += 1
            else:
                failed += 1
        except ImportError as exc:
            print(
                f"[缺少依赖] {exc}。请用当前 Python 执行 -m pip install -r requirements.txt", file=sys.stderr
            )
            failed += 1
        except Exception as exc:
            # 单张文件不可读或被占用不影响下一张。返回非零退出码供批处理识别。
            print(f"[失败] {path.name}  {type(exc).__name__}  {exc}", file=sys.stderr)
            failed += 1
    print(f"\n已完成 {success} 个，失败或跳过 {failed} 个。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
