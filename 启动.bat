@echo off
chcp 65001 >nul 2>&1
setlocal
cd /d "%~dp0"
title 译作 · 四六级翻译与作文批改台

set "LOG=%~dp0启动日志.txt"
> "%LOG%" echo [%date% %time%] 开始启动

echo.
echo   ============================================
echo     译作 · 四六级翻译与作文批改台
echo   ============================================
echo.

REM ---------- 按优先级找一个能用的 Python ----------
if exist "%~dp0.venv\Scripts\python.exe" goto usevenv
py -3 -V >nul 2>&1
if not errorlevel 1 goto usepy3
python -V >nul 2>&1
if not errorlevel 1 goto useplain
goto nopython

:usevenv
set PYQ="%~dp0.venv\Scripts\python.exe"
goto havepy

:usepy3
set PYQ=py -3
goto havepy

:useplain
set PYQ=python
goto havepy

:nopython
echo.
echo   [失败] 没有找到 Python。
echo   请先安装 Python 3.9 或更高版本：https://www.python.org/downloads/
echo   安装时务必勾选 "Add Python to PATH"。
goto halt

:havepy
>> "%LOG%" echo 解释器: %PYQ%
%PYQ% -V >> "%LOG%" 2>&1

echo   正在检查运行环境...
%PYQ% -c "import flask, requests" >nul 2>&1
if not errorlevel 1 goto run

echo   缺少依赖，正在安装（需要联网，请稍候）...
%PYQ% -m pip install -r requirements.txt >> "%LOG%" 2>&1
if errorlevel 1 goto pipfail

:run
echo   正在启动，稍后会自动打开浏览器...
echo.
%PYQ% app.py
set "RC=%ERRORLEVEL%"
>> "%LOG%" echo [%date% %time%] 服务退出，代码 %RC%
if "%RC%"=="3" goto reuse
if not "%RC%"=="0" goto runfail
goto done

:reuse
echo   服务本来就在运行，不用重复启动。
goto halt

:pipfail
echo.
echo   [失败] 依赖安装不成功。请检查网络后手动执行：
echo          %PYQ% -m pip install -r requirements.txt
goto halt

:runfail
echo.
echo   [失败] 服务没有正常启动。详细信息见 启动日志.txt
goto halt

:done
echo.
echo   服务已停止。

:halt
echo.
pause
