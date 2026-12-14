# SSHPilot 防火墙放行脚本（Windows）
#
# 用途：让局域网其他设备能访问本机 8790 端口。
# 需要**管理员权限**的 PowerShell：
#     Start-Process powershell -Verb RunAs -ArgumentList `
#       '-ExecutionPolicy Bypass -File "路径\open-firewall.ps1"'
#
# 只对「专用网络」放行；如需公用网络，把 -Profile Private 改成 Private,Public。

param(
    [int]$Port = 8790,
    [string]$Profile = "Private",
    [string]$RuleName = "SSHPilot (TCP $Port)",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "需要管理员权限：请右键 PowerShell -> 以管理员身份运行，或使用 Start-Process -Verb RunAs"
    }
}

Assert-Admin

if ($Remove) {
    Remove-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue
    Write-Host "已删除防火墙规则: $RuleName" -ForegroundColor Yellow
    exit 0
}

$existing = Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "规则已存在: $RuleName（跳过创建）" -ForegroundColor Green
} else {
    New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort $Port -Profile $Profile `
        -Description "SSHPilot Web SSH 控制台" | Out-Null
    Write-Host "已创建入站规则: $RuleName（端口 $Port，配置 $Profile）" -ForegroundColor Green
}

# 顺带确认监听状态与访问地址
Write-Host "`n本机监听检查:" -ForegroundColor Cyan
Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Select-Object LocalAddress, LocalPort, State | Format-Table -AutoSize

Write-Host "局域网访问地址:" -ForegroundColor Cyan
Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    ForEach-Object { Write-Host ("  http://{0}:{1}" -f $_.IPAddress, $Port) }
