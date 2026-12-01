@echo off
cd /d "%~dp0"

REM .venv\Scripts\python.exe 只是个转发器，靠 pyvenv.cfg 里的 home 指到真正的
REM Python。那个 Python 一旦被移动或卸载，双击就会弹「No Python at ...」，
REM 而且框里根本没有可操作的余地。所以先探活，坏了就地重建。
".venv\Scripts\python.exe" -c "pass" >nul 2>&1
if errorlevel 1 (
    echo.
    echo 运行环境失效了：它依赖的 Python 已被移动或卸载。
    echo 正在自动重建，几秒钟就好……
    echo.
    call "修复运行环境.bat" /auto
    ".venv\Scripts\python.exe" -c "pass" >nul 2>&1
    if errorlevel 1 (
        echo.
        echo 自动重建没有成功。请双击「修复运行环境.bat」，那里会说明原因。
        echo.
        pause
        exit /b 1
    )
)

REM 只在真的存在时才设，否则 Tk 会去这个死路径找 init.tcl 直接开不了窗
if exist "%~dp0.venv\Library\lib\tcl8.6" set "TCL_LIBRARY=%~dp0.venv\Library\lib\tcl8.6"
if exist "%~dp0.venv\Library\lib\tk8.6" set "TK_LIBRARY=%~dp0.venv\Library\lib\tk8.6"

start "" ".venv\Scripts\pythonw.exe" "app.py"
