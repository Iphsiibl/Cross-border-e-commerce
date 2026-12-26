@echo off
setlocal
chcp 65001 >nul
title Bozhige V1.6 - start
pushd "%~dp0" || exit /b 1
echo 正在启动博志舸 V1.6 ...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -I -X utf8 "deploy\compose\platform_control.py" start %*
) else (
    py -3 -I -X utf8 "deploy\compose\platform_control.py" start %*
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" (
    echo 启动未完成，请查看上方提示和 docs 里的 V1.6 使用说明书。
    pause
) else (
    timeout /t 2 /nobreak >nul 2>nul
)
exit /b %result%
