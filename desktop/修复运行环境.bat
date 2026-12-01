@echo off
setlocal
cd /d "%~dp0"

set "AUTO="
if /i "%~1"=="/auto" set "AUTO=1"

echo ============================================================
echo   盯盘（桌面版） - 重建运行环境
echo ============================================================
echo.

REM ============ 0. 快路径：万能修复脚本（E:\py310_files 体系） ============
REM 该脚本会自动补齐 DLL / tcl-tk 运行库、装依赖、自检，幂等可重复跑。
if exist "E:\py310_files/python.exe" if exist "E:\py310_installer/fix_project_venv.py" (
    echo [0/3] 尝试通用修复脚本 fix_project_venv.py ...
    "E:\py310_files/python.exe" "E:\py310_installer/fix_project_venv.py" "%~dp0."
    if not errorlevel 1 (
        echo       通用修复脚本已完成。
        echo.
        if not defined AUTO pause
        exit /b 0
    )
    echo       通用修复脚本没走通，改用下面的本地方案 ...
    echo.
)

REM ============ 1. 找一个带 tkinter 的 Python ============
set "PY="

call :try "E:\py310_files/python.exe"
call :try "py -3.10"
call :try "py -3.11"
call :try "py -3.12"
call :try "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
call :try "%ProgramFiles%\Python310\python.exe"
call :try "%ProgramFiles%\Python311\python.exe"
call :try "%ProgramFiles%\Python312\python.exe"
for /d %%D in ("%ProgramFiles%\QClaw\*") do call :try "%%~fD\resources\python\python.exe"

if not defined PY goto :nopython

echo.
echo [1/3] 备份旧环境 ...
if exist ".venv" (
    if exist ".venv.old" rmdir /s /q ".venv.old" 2>nul
    move /y ".venv" ".venv.old" >nul 2>&1
)

echo [2/3] 创建 .venv ...
%PY% -m venv ".venv"
if errorlevel 1 goto :fail
if not exist ".venv\Scripts\python.exe" goto :fail

REM ---- 补齐运行库：conda 式基座（如 E:\py310_files）的 tcl/tk、DLL 在
REM      Library 与 DLLs 目录里，标准 venv 不会带；不补的话 Tk 开不出窗口。
set "BASEDIR="
for /f "usebackq delims=" %%L in (".venv\pyvenv.cfg") do (
    echo %%L| findstr /b /c:"home" >nul && set "HOMELINE=%%L"
)
if defined HOMELINE set "BASEDIR=%HOMELINE:* =%"
if defined BASEDIR (
    if exist "%BASEDIR%\Library\lib\tcl8.6" (
        echo       补齐 tcl/tk 运行库 ...
        xcopy /e /i /y /q "%BASEDIR%\Library" ".venv\Library" >nul
    )
    if exist "%BASEDIR%\DLLs\" xcopy /e /i /y /q "%BASEDIR%\DLLs" ".venv\DLLs" >nul
    for %%F in ("%BASEDIR%\*.dll") do copy /y "%%F" ".venv\Scripts\" >nul 2>&1
)

REM ---- Tcl 搜索路径：**只在目录真存在时**才设（无条件指向不存在的目录
REM      会让 Tk 报 Can't find a usable init.tcl，窗口开不出来 —— 2026-10-28 踩过）。
REM      重建后必须重新求值，别沿用重建前的旧值。
set "TCL_LIBRARY="
set "TK_LIBRARY="
if exist ".venv\Library\lib\tcl8.6" set "TCL_LIBRARY=%~dp0.venv\Library\lib\tcl8.6"
if exist ".venv\Library\lib\tk8.6" set "TK_LIBRARY=%~dp0.venv\Library\lib\tk8.6"

echo [3/3] 自检（真的开一次窗口，确认 Tcl/Tk 完整）...
".venv\Scripts\python.exe" -c "import tkinter;r=tkinter.Tk();r.withdraw();r.destroy()" >nul 2>&1
if errorlevel 1 goto :fail

if exist ".venv.old" rmdir /s /q ".venv.old" 2>nul

echo.
echo ------------------------------------------------------------
echo   完成。以后直接双击「启动盯盘.bat」即可。
echo   环境坏掉时（比如 Python 被移动或卸载），
echo   重跑本文件就能修好，不需要重装任何东西。
echo ------------------------------------------------------------
echo.
if not defined AUTO pause
exit /b 0


REM ============ 子过程：试一个候选解释器 ============
:try
if defined PY exit /b 0
%~1 -c "import tkinter" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%~1"
echo   找到: %~1
exit /b 0


:nopython
echo.
echo [x] 没有找到可用的 Python。
echo.
echo     本程序需要 Python 3.10 或更高版本，而且必须自带 tkinter
echo     （Windows 官方安装包默认就带，安装时不要取消 tcl/tk）。
echo.
echo     装好之后再双击本文件。
echo.
if not defined AUTO pause
exit /b 1


:fail
echo.
echo [x] 环境创建失败。
if exist ".venv.old" (
    if exist ".venv" rmdir /s /q ".venv" 2>nul
    move /y ".venv.old" ".venv" >nul 2>&1
    echo     已回滚到原来的环境，什么都没丢。
)
echo.
echo     常见原因：所选 Python 缺 tkinter，或者安装目录被安全软件拦住。
if not defined AUTO pause
exit /b 1
