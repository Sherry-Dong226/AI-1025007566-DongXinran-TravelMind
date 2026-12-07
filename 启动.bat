@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 行知 TravelMind 启动器

echo ============================================
echo   行知 TravelMind · 多约束旅游规划智能体
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo [x] 没找到 python。请先安装 Python 3.10+，安装时勾选 "Add to PATH"。
  echo     下载：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

echo [1/3] 检查数据层...
if not exist "travelmind\data\pois.json" (
  echo       首次运行，正在生成数据层...
  python tools\build_data.py
) else (
  echo       已就绪。
)

echo [2/3] 准备打开浏览器...
start "" "http://127.0.0.1:8765/?demo=family"

echo [3/3] 启动服务（关闭这个窗口即停止）...
echo.
echo   地址：http://127.0.0.1:8765
echo   如需同步实时票价 / 使用大模型，请先把 .env.example 复制成 .env 并填 Key。
echo.
python -m travelmind.server --port 8765

echo.
echo 服务已停止。按任意键关闭。
pause >nul
