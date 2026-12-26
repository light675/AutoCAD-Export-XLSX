# 图纸出表的 Windows 构建与验证

日常使用请直接[下载便携版](https://github.com/light675/AutoCAD-Export-XLSX/releases/latest)，完整解压后运行。以下步骤供开发和发布使用。

## 本地开发

在仓库根目录执行。发布构建使用 Windows x64、CPython 3.14.2 和 PySide6 Essentials 6.10.1，命令行工具无需安装 Qt。使用独立环境可以避免混入电脑上其他程序的库。

```powershell
py -3.14 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements-build.txt
& $python -m pip check
& $python -m unittest discover -s tests -b
& $python desktop_app.py
```

只需要桌面运行环境时可安装 `requirements-desktop.txt`。只运行原有命令行时安装 `requirements.txt` 即可，缺少 PySide6 时自动跳过界面测试。不要把私人配置、测试输出或客户图纸加入版本控制。

## 创建便携包

```powershell
& $python build_windows.py --output .\dist\local-build
```

输出必须指向一个新目录。构建工具用 PyInstaller 生成窗口程序及可替换的动态库，收集许可证，在限定 PATH 的独立进程里运行一次样例导出，再校验 ZIP 并生成 `SHA256SUMS.txt`。应用图标由项目代码绘制。保留整个程序目录，避免单独分发 EXE。

可运行隐藏窗口自检。目录须为此前不存在的路径，成功时退出码为 0。目录中会出现 `report.json`、虚构客户的样例工作簿及测试图纸。也可以在输出目录后指定测试文件，此时只处理给定文件，不加载已保存的公司资料。测试目录不要打包。

```powershell
& $python desktop_app.py --self-test .\dist\demo-check
```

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

发布前核对 `desktop_models.VERSION`、[第三方声明](third-party.txt)、下载链接和运行库版本。发行附件包括 Windows ZIP、对应的 Qt 源码 ZIP 和校验文件。用空目录解压待发布 ZIP，检查示例、含中文路径的 DXF 与 CSV、多人客户提示和中断恢复。仅发布本次构建产物，勿将运行后的目录重新压缩。

项目本身采用 Apache License 2.0。分发修改版时请保留适用的原作者署名和许可，并注明修改。Qt、PySide6 和 Shiboken 使用原版共享库，完整的 [LGPL v3](LGPL-3.0.txt)、[GPL v3](GPL-3.0.txt) 与第三方声明随程序提供。
