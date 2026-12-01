@echo off
cd /d "%~dp0"

REM 带控制台启动：程序里任何报错都会留在这个窗口里，是排查问题的入口。
if not exist ".venv\Scripts\python.exe" (
    echo 没有 .venv，先建环境……
    call "修复运行环境.bat" /auto
)
".venv\Scripts\python.exe" -c "pass" >nul 2>&1
if errorlevel 1 (
    echo 运行环境失效，正在重建……
    call "修复运行环境.bat" /auto
)

if exist "%~dp0.venv\Library\lib\tcl8.6" set "TCL_LIBRARY=%~dp0.venv\Library\lib\tcl8.6"
if exist "%~dp0.venv\Library\lib\tk8.6" set "TK_LIBRARY=%~dp0.venv\Library\lib\tk8.6"

".venv\Scripts\python.exe" "app.py"
echo.
echo —— 程序已退出。上面若有红色报错，就是退出的原因 ——
pause
