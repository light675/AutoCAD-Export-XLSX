@echo off
rem SPDX-FileCopyrightText: 2026 light675
rem SPDX-License-Identifier: Apache-2.0
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PICK="
if "%~1"=="" set "PICK=--choose"
set "SCRIPT=%~dp0export_cli.py"
set "OUT=%~dp0导出结果"
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%SCRIPT%" -o "%OUT%" %PICK% %*
    goto done
)
py -3 -c "import ezdxf,openpyxl" >nul 2>&1
if not errorlevel 1 (
    py -3 "%SCRIPT%" -o "%OUT%" %PICK% %*
    goto done
)
python "%SCRIPT%" -o "%OUT%" %PICK% %*
:done
set "RESULT=%ERRORLEVEL%"
if not defined CAD_EXPORT_NO_PAUSE pause
exit /b %RESULT%
