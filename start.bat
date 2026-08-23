@echo off
REM ============================================================
REM  B 站视频信息抓取工具  -  启动脚本（日常使用）
REM
REM  用途：双击启动 Web 界面（http://127.0.0.1:5050）
REM  前提：已经跑过 install.bat
REM
REM  v3.1.2 修复：
REM   - 浏览器不会自动打开（之前 start "" cmd /c 方式不稳定）
REM   - 运行乱码（Python stdout 与 chcp 65001 编码冲突）
REM ============================================================

REM 让 cmd 用 UTF-8 显示中文（必须放最前面）
chcp 65001 >nul 2>&1
title B 站视频信息抓取工具
cls

echo.
echo  ============================================
echo   B 站视频信息抓取工具  -  Web 版
echo  ============================================
echo.

REM 检查虚拟环境
if not exist "venv\Scripts\python.exe" (
    echo  [X] 没找到虚拟环境！
    echo  请先双击 install.bat 完成首次安装。
    echo.
    pause
    exit /b 1
)

call venv\Scripts\activate.bat

REM 强制 Python 用 UTF-8 输出（避免 Windows GBK 终端乱码）
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo  启动 Web 服务中...
echo  浏览器将在 Flask 启动后自动打开 http://127.0.0.1:5050
echo  按 Ctrl+C 可停止服务
echo.

REM 后台等 Flask 端口就绪后自动打开浏览器
REM 用 PowerShell 隐藏窗口 + 轮询端口（最多 30 秒），避免开新 cmd 窗口
start /min "" powershell -NoProfile -WindowStyle Hidden -Command ^
    "$port=5050; ^
     for($i=0;$i -lt 30;$i++){ ^
       try { ^
         $client=New-Object System.Net.Sockets.TcpClient; ^
         $client.Connect('127.0.0.1',$port); ^
         $client.Close(); ^
         Start-Process 'http://127.0.0.1:5050'; ^
         exit 0 ^
       } catch { ^
         Start-Sleep -Seconds 1 ^
       } ^
     }"

python run_web.py

echo.
echo  服务已停止
pause
