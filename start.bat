@echo off
chcp 65001 >nul
setlocal
set "ROOT_DIR=%~dp0"
set "DIST_DIR=%ROOT_DIR%dist"

if not exist "%DIST_DIR%\index.html" (
  echo 未找到 dist\index.html，请先运行 npm run build
  pause
  exit /b 1
)

where python >nul 2>nul
if %errorlevel%==0 (
  echo 正在启动本地离线服务 http://127.0.0.1:8766/ ...
  start "" "http://127.0.0.1:8766/"
  python -m http.server 8766 --bind 127.0.0.1 --directory "%DIST_DIR%"
  goto :eof
)

where py >nul 2>nul
if %errorlevel%==0 (
  echo 正在启动本地离线服务 http://127.0.0.1:8766/ ...
  start "" "http://127.0.0.1:8766/"
  py -3 -m http.server 8766 --bind 127.0.0.1 --directory "%DIST_DIR%"
  goto :eof
)

echo 未检测到 Python，直接打开单文件应用 dist\index.html ...
start "" "%DIST_DIR%\index.html"
