# 图纸出表的 Windows 构建与验证

日常使用请直接[下载便携版](https://github.com/light675/AutoCAD-Export-XLSX/releases/latest)，完整解压后运行。以下步骤供开发和发布使用。

## 本地开发

在仓库根目录执行。发布构建使用 Windows x64、CPython 3.13.14 和 PySide6 Essentials 6.10.1，命令行工具无需安装 Qt。使用独立环境可以避免混入电脑上其他程序的库。

```powershell
py -3.13 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements-build.txt
& $python -m pip check
& $python prepare_ocr.py
& $python -m unittest discover -s tests -b
& $python desktop_app.py
```

只运行原有命令行时安装 `requirements.txt`。桌面和完整测试使用 `requirements-desktop.txt`，运行 MCP 而无需 Qt 时可用 `requirements-mcp.txt`。要复现发布环境请安装已锁定版本的 `requirements-build.txt`。Windows 版 PDF 使用本机中文字体。请勿提交私人配置、客户图纸、报价、模型或测试输出。

### 离线资源和可选组件

- `prepare_ocr.py` 从 PyPI 下载指定版本的 RapidOCR wheel，核对 SHA-256 并提取指定模型和许可。离线构建可传 `--wheel .\rapidocr-3.10.1-py3-none-any.whl` 使用已下载的原始 wheel。使用 `--dest` 指定其他位置时请同步设置 `CAD_EXPORT_OCR_MODELS`。打包后只读取程序内的 OCR 资源。
- 读取 DWG、正式交付 DWG 与实测的依赖见[工作台说明](../docs/WORKBENCH.md)。正式出图请确认已有合法授权的 AutoCAD Core Console。默认自检不要求 AutoCAD 或模型服务。
- 可选本机语言模型、客户资料、服务配置、商业 CAD、ODA 转换器和字体文件均不随程序提供。模型与 MCP 接入见 [MCP 指南](../docs/MCP.md)，命令行服务见 [API 指南](../docs/API.md)。

## 创建便携包

```powershell
& $python build_windows.py --output .\dist\local-build
```

输出必须指向一个新目录。构建工具用 PyInstaller 生成桌面与 MCP 两个入口，共享可替换的动态库。工具收集许可、离线模型、六章手册和空白 Word 模板，用官方 SDK 验证 stdio，在限定 PATH 的独立进程运行样例导出与功能自检，再校验 ZIP 并生成 `SHA256SUMS.txt`。应用图标由项目代码绘制。保留整个程序目录，避免单独分发 EXE。

可运行隐藏窗口自检。目录须为此前不存在的路径，成功时退出码为 0。目录中会出现 `report.json`、虚构客户的样例工作簿及测试图纸。也可以在输出目录后指定测试文件，此时只处理给定文件，不加载已保存的公司资料。测试目录不要打包。

```powershell
& $python desktop_app.py --self-test .\dist\demo-check
& $python desktop_app.py --feature-test .\dist\feature-check
```

功能自检在第二个空目录生成 `features.json`，覆盖双入口切换、离线 MCP 三模式、试画范围和整柜方案、输入文件完整性、扫描和人工复核、来源定位、核价与客户单、三维实体、补名、版本对照、需求试画、DXF 校订和离线帮助。它会检查试画停在用户确认页。正式发布前还需在具备条件的电脑用虚构需求演练一次真实 DWG 的保存、重新量测与差异核验。

开发时可额外运行 `& $python -B -m tests.verify_studio`。它只创建虚构项目，输出三种窗口尺寸下的界面截图、试画与追问记录，位置在 `.phase1-cache/studio-*`。输出目录不会加入便携包。

本机已完成 AutoCAD 授权时，可用 `& $python -B -m tests.verify_studio --autocad` 仅对脚本新建的虚构项目演练校样码拒绝、确认、整套另存和重新测量。脚本保留 `cad-steps.json`，只记录作业阶段和失败位置。运行账户须能使用 Windows「文档」目录和独立的 AutoCAD 配置。始终保留 `/isolate` 与 `/readonly`。

在安装了构建依赖的环境运行 `& $python -B -m tests.verify_portable <候选目录>`。目录应包含 ZIP、SHA256SUMS.txt、独立模板和解压后的「图纸出表」文件夹，或保留完整的构建目录。核对过程只读取文件，包含压缩包逐项比对、六章指南、OCR 模型、空白模板和程序内的异步运行库。模型服务响应与费用需单独验证。

## 公开发布使用的 Qt 源码附件

在 [qt-sources.sha256](qt-sources.sha256) 中列出与该版本运行库对应的 Qt 官方归档和 SHA-256。将归档置于一个单独的目录，下面的 PowerShell 示例使用 HTTPS 下载并逐一校验。工具只在传入 `--qt-sources` 时创建单独的源码压缩包。

```powershell
$sourceDir = New-Item -ItemType Directory -Path .\build\qt-source -Force
foreach ($entry in Get-Content -LiteralPath .\windows\qt-sources.sha256) {
    $expected, $url = $entry -split '\s+', 2
    $path = Join-Path $sourceDir.FullName ([uri]$url).Segments[-1]
    curl.exe --proto '=https' --proto-redir '=https' -fsSL $url -o $path
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $path).Hash -ne $expected) {
        throw "Qt 归档下载或校验失败 $url"
    }
}
& $python build_windows.py --output .\dist\release --qt-sources $sourceDir.FullName
```

发布前核对 `desktop_models.VERSION`、[第三方声明](third-party.txt)、下载链接和运行库版本。发行附件包括 Windows ZIP、空白 Word 需求书、对应的 Qt 源码 ZIP 和校验文件。需求书与程序目录内的版本逐字节一致。用空目录解压待发布 ZIP，检查示例、含中文路径的 DXF 与 CSV、多人客户提示和中断恢复。仅发布本次构建产物，勿将运行后的目录重新压缩。

项目本身采用 Apache License 2.0。分发修改版时请保留适用的原作者署名和许可，并注明修改。Qt、PySide6 和 Shiboken 使用原版共享库，完整的 [LGPL v3](LGPL-3.0.txt)、[GPL v3](GPL-3.0.txt) 与第三方声明随程序提供。
