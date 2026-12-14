@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

REM ============================================================
REM  SSHPilot 防火墙放行（双击运行，会自动弹出 UAC 确认框）
REM  作用：让局域网其他设备能访问 http://本机IP:8790
REM ============================================================

echo.
echo  SSHPilot 防火墙放行工具
echo  ------------------------------------------------------------
echo  即将请求管理员权限，请在弹出的 UAC 窗口点「是」。
echo.

net session >nul 2>&1
if %errorlevel%==0 (
    REM 已经是管理员，直接执行
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0open-firewall.ps1" -Port 8790 -Profile Private
    goto :done
)

REM 不是管理员，用 PowerShell 自提权
powershell -NoProfile -Command ^
  "Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','\"%~dp0open-firewall.ps1\"','-Port','8790','-Profile','Private'"

if errorlevel 1 (
    echo.
    echo  [失败] 提权被取消或失败。
    echo  请改为：右键本文件 -^> 以管理员身份运行
)

:done
echo.
echo  ------------------------------------------------------------
echo  完成。若规则已创建，其他设备即可访问下面地址：
powershell -NoProfile -Command ^
  "Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | ForEach-Object { Write-Host ('   http://' + $_.IPAddress + ':8790') }"
echo.
pause
endlocal
