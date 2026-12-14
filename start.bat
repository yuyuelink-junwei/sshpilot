@echo off
REM SSHPilot 一键启动（Windows，局域网可访问）
REM   用法: start.bat                 启动 Web(0.0.0.0:8790) + 本地测试 sshd(2222)
REM         start.bat --local         只监听 127.0.0.1
REM         start.bat --no-test       不起测试 sshd
setlocal
cd /d "%~dp0"

set PY=python
where python >nul 2>nul
if errorlevel 1 set PY=C:\Users\%USERNAME%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe

set BIND=0.0.0.0
if "%1"=="--local" set BIND=127.0.0.1

REM 端口：默认 8081。该端口落在已放行的 8081-8112 段内，
REM 无需管理员权限也能被内网访问；改用 8790 需要先跑 放行防火墙.bat
set PORT=8081
if "%1"=="--8790" set PORT=8790
if "%2"=="--8790" set PORT=8790

set DOTEST=1
if "%1"=="--no-test" set DOTEST=0
if "%2"=="--no-test" set DOTEST=0

if "%DOTEST%"=="1" (
  echo [1/2] 启动本地测试 SSH 服务 127.0.0.1:2222 ...
  start "SSHPilot test sshd" /min "%PY%" -X utf8 "tests\fake_sshd.py" --port 2222
  timeout /t 2 >nul
)

echo [2/2] 启动 SSHPilot Web 控制台 ^(监听 %BIND%:%PORT%^) ...
echo       访问口令保存在 data\access_token.txt
echo       内网设备打不开时，运行 放行防火墙.bat 放行端口 %PORT%
"%PY%" -X utf8 run.py --host %BIND% --port %PORT%
endlocal
