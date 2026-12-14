# 部署说明

本文覆盖 SSHPilot 的四种部署方式与上线前后的注意事项。按你的场景挑一节看即可。

- [1. 环境要求](#1-环境要求)
- [2. 部署前必读](#2-部署前必读)
- [3. 方式一：直接运行（本地 / 内网试用）](#3-方式一直接运行本地--内网试用)
- [4. 方式二：Linux systemd 常驻](#4-方式二linux-systemd-常驻)
- [5. 方式三：Windows 服务 / 开机自启](#5-方式三windows-服务--开机自启)
- [6. 方式四：Docker](#6-方式四docker)
- [7. 反向代理与 HTTPS](#7-反向代理与-https)
- [8. 安全加固清单](#8-安全加固清单)
- [9. 数据备份、迁移与升级](#9-数据备份迁移与升级)
- [10. 故障排查](#10-故障排查)

---

## 1. 环境要求

| 项 | 要求 |
|---|---|
| Python | 3.10 及以上（3.12 测试通过） |
| 操作系统 | Linux / macOS / Windows 均可 |
| 依赖 | `paramiko`（见 `requirements.txt`），纯 Python + cryptography，无需编译工具链 |
| 内存 | 空载约 40 MB，每会话 +5 MB 左右 |
| 磁盘 | 代码 < 1 MB；`data/` 主要是 SQLite，正常几十 KB 到几 MB |
| 网络 | 需要能出站访问被管理主机的 22 端口（或自定义 SSH 端口） |

---

## 2. 部署前必读

### 2.1 这个服务不应该裸奔在公网

SSHPilot 能凭浏览器操作任意 SSH 主机，**访问权限等同于服务器上保存的所有 SSH 凭据**。
它的定位是**个人 / 小团队内网工具**。上线前至少做到：

- 必须设置访问口令（`--password` 或 `SSHPILOT_PASSWORD`），不能留空
- 对外一律走 HTTPS（见 [第 7 节](#7-反向代理与-https)），Basic 口令是明文传输的
- 更稳的做法：只监听 `127.0.0.1`，交给反向代理 + VPN / IP 白名单

### 2.2 需要部署哪些文件

```
run.py                 启动入口
requirements.txt       依赖清单
sshpilot/              后端包（presets.py 是 112 条快捷指令库）
web/                   前端静态资源（index.html / app.css / app.js）
Dockerfile             可选：容器部署
docker-compose.yml     可选：容器编排
data/                  运行时自动创建，不要从开发机拷过来
```

`vendor/`、`__pycache__/`、`data/`、`tests/` 都不需要部署。

> `data/` 里是 `secret.key`（凭据加密密钥）、`access_token.txt`（访问口令）、
> `sshpilot.db`（含加密后的 SSH 密码）。**换机器时不要拷这些**，让目标机自己生成，
> 然后重新录一遍主机凭据。

### 2.3 端口

默认 `8790`，但**建议用 `8081`**：很多机器上 8081 已在防火墙白名单内，
而自定义端口通常需要额外放行。

### 2.3 初始账号、游客模式与多用户

**默认不强制登录**：没登录过的浏览器会自动以游客身份进入，可以直接开终端、跑指令、
存自己的主机。游客数据按浏览器隔离，7 天不活动自动回收。

想强制每个人必须登录，启动时加 `--no-guest`：

```bash
python run.py --host 0.0.0.0 --port 8081 --no-guest
```

正式账号：

- 首次启动自动创建管理员 **admin / admin888**，启动日志会打印一次
- **上线第一件事就是改密码**：登录后点左下角账号卡片 → 修改密码
- 想让同事各自使用，让他们在登录页切到「注册」自助注册即可
- 每个账号的主机、自定义指令、审计日志、个人设置**完全隔离**
- 默认管理员与普通账号权限相同；`role` 只用于标识展示，没有额外管理后台

> 账号与游客都是应用层隔离，不替代部署层防护。对外暴露时仍建议保留
> `--password`（HTTP Basic）并套 HTTPS，见 [第 7 节](#7-反向代理与-https)。
>
> 如果这台机器只给可信内网用，`--no-guest` 关掉游客模式能少一层管理负担；
> 如果只是自己或少数人临时用，保持默认（游客可进）最省事。

---

## 3. 方式一：直接运行（本地 / 内网试用）

```bash
git clone <你的仓库地址> sshpilot
cd sshpilot

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt

# 只在本机用
python run.py

# 局域网访问（自动生成访问口令并打印）
python run.py --host 0.0.0.0 --port 8081

# 指定口令
python run.py --host 0.0.0.0 --port 8081 --password 你的口令
```

启动后终端会打印可访问地址：

```
SSHPilot 已启动，监听 0.0.0.0:8081
  局域网  : http://10.0.1.29:8081
  本机访问: http://127.0.0.1:8081
  访问认证: 已开启（HTTP Basic，用户名任意，密码为设置的口令）
```

### 命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--host` | `127.0.0.1` | 监听地址，内网访问用 `0.0.0.0` |
| `--port` | `8790` | 端口，建议 `8081` |
| `--password` | 空 | 访问口令；监听非回环且未指定时会**自动生成**并写入 `data/access_token.txt` |
| `--no-auth` | 关 | 关闭访问认证（内网暴露时不建议） |
| `--no-browser` | 关 | 启动后不自动打开浏览器 |

### 环境变量

| 变量 | 作用 |
|---|---|
| `SSHPILOT_HOST` | 同 `--host` |
| `SSHPILOT_PORT` | 同 `--port` |
| `SSHPILOT_PASSWORD` | 同 `--password` |
| `SSHPILOT_DATA` | 数据目录路径，默认 `<项目>/data` |

### 离线 / 免安装依赖

如果目标机不能联网，可以先把依赖打到 `vendor/` 目录，运行时会自动加载：

```bash
python -m pip install --target vendor -r requirements.txt
# 把 vendor/ 一起拷过去，run.py 会自动加入 sys.path
```

### 防火墙放行

**Linux**

```bash
sudo ufw allow 8081/tcp                     # Ubuntu/Debian
sudo firewall-cmd --add-port=8081/tcp --permanent && sudo firewall-cmd --reload   # CentOS/RHEL
```

**Windows**（管理员 PowerShell）

```powershell
.\open-firewall.ps1 -Port 8081
# 或双击 放行防火墙.bat
```

---

## 4. 方式二：Linux systemd 常驻

以 `/opt/sshpilot` 为部署目录、专用用户 `sshpilot` 运行为例。

### 4.1 准备目录与用户

```bash
sudo useradd -r -m -d /opt/sshpilot -s /usr/sbin/nologin sshpilot
sudo mkdir -p /opt/sshpilot
sudo cp -r run.py requirements.txt sshpilot web /opt/sshpilot/
sudo chown -R sshpilot:sshpilot /opt/sshpilot

# 建虚拟环境（保持依赖与系统隔离）
sudo -u sshpilot python3 -m venv /opt/sshpilot/.venv
sudo -u sshpilot /opt/sshpilot/.venv/bin/pip install -r /opt/sshpilot/requirements.txt
```

### 4.2 写 unit 文件

```ini
# /etc/systemd/system/sshpilot.service
[Unit]
Description=SSHPilot Web SSH Console
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=sshpilot
Group=sshpilot
WorkingDirectory=/opt/sshpilot
# 只监听回环 + 反代（推荐）；要直接内网访问改成 0.0.0.0
Environment=SSHPILOT_HOST=127.0.0.1
Environment=SSHPILOT_PORT=8081
# 访问口令：建议放这里或用 EnvironmentFile
Environment=SSHPILOT_PASSWORD=改成够长的随机串
ExecStart=/opt/sshpilot/.venv/bin/python /opt/sshpilot/run.py --no-browser
Restart=on-failure
RestartSec=3

# 加固
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/opt/sshpilot/data

[Install]
WantedBy=multi-user.target
```

> 口令也可以用 `EnvironmentFile=/etc/sshpilot.env`（权限 600）管理，避免出现在 unit 里被 `systemctl cat` 看到。

### 4.3 启动

```bash
sudo mkdir -p /opt/sshpilot/data
sudo chown sshpilot:sshpilot /opt/sshpilot/data

sudo systemctl daemon-reload
sudo systemctl enable --now sshpilot
sudo systemctl status sshpilot --no-pager
sudo journalctl -u sshpilot -f            # 看日志
```

---

## 5. 方式三：Windows 服务 / 开机自启

Python 进程不是天然的服务，用 **NSSM** 包一层最省事。

### 5.1 用 NSSM

```powershell
# 下载 nssm.exe 放到 PATH 或当前目录
nssm install SSHPilot "C:\Python312\python.exe" "-X utf8 C:\sshpilot\run.py --host 0.0.0.0 --port 8081 --no-browser"
nssm set SSHPilot AppDirectory C:\sshpilot
nssm set SSHPilot AppStdout C:\sshpilot\data\service.log
nssm set SSHPilot AppStderr C:\sshpilot\data\service.err
nssm set SSHPilot AppEnvironmentExtra SSHPILOT_PASSWORD=改成你的口令
nssm set SSHPilot Start SERVICE_AUTO_START
nssm start SSHPilot
```

卸载：`nssm stop SSHPilot && nssm remove SSHPilot confirm`

### 5.2 用计划任务（不想装第三方工具）

```powershell
$act  = New-ScheduledTaskAction -Execute "C:\Python312\python.exe" `
        -Argument "-X utf8 C:\sshpilot\run.py --host 0.0.0.0 --port 8081 --no-browser" `
        -WorkingDirectory "C:\sshpilot"
$trg  = New-ScheduledTaskTrigger -AtStartup
$set  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "SSHPilot" -Action $act -Trigger $trg -Settings $set `
        -User "SYSTEM" -RunLevel Highest
```

查看：`Get-ScheduledTask SSHPilot | Get-ScheduledTaskInfo`

> 注意：Windows 上 `data/secret.key` 权限建议收紧到仅当前用户可读，
> 程序首次生成时会尝试设置 600。

---

## 6. 方式四：Docker

仓库自带 `Dockerfile` 与 `docker-compose.yml`。

### 6.1 compose（推荐）

```bash
# 口令通过环境变量传，别写进镜像
export SSHPILOT_PASSWORD='改成够长的随机串'
docker compose up -d
docker compose logs -f
```

访问 `http://服务器IP:8081`。

### 6.2 直接 docker run

```bash
docker build -t sshpilot .

docker run -d --name sshpilot \
  -p 8081:8081 \
  -e SSHPILOT_PASSWORD='改成够长的随机串' \
  -v sshpilot-data:/app/data \
  --restart unless-stopped \
  sshpilot
```

### 6.3 说明

- 数据卷 `/app/data` 必须持久化，否则容器重建后**所有主机配置和加密密钥都会丢**
- 镜像以内置非 root 用户 `sshpilot` 运行
- 容器内需要访问被管理主机的 22 端口；若目标主机在内网，注意 Docker 网络可达性
- 想让容器只监听本机：`-p 127.0.0.1:8081:8081`

---

## 7. 反向代理与 HTTPS

Basic 认证口令是明文传输，**跨网络必须上 TLS**。

### 7.1 Caddy（最省事，自动签证书）

```caddyfile
ssh.example.com {
    reverse_proxy 127.0.0.1:8081
}
```

Caddy 会自动申请 Let's Encrypt 证书并处理 WebSocket 升级，无需额外配置。

### 7.2 Nginx

WebSocket 转发是这个应用的**关键点**，漏了 `Upgrade` 头会导致终端连不上。

```nginx
server {
    listen 443 ssl http2;
    server_name ssh.example.com;

    ssl_certificate     /etc/letsencrypt/live/ssh.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ssh.example.com/privkey.pem;

    # 上传文件上限（与程序内的 128 MiB 对齐）
    client_max_body_size 128m;

    location / {
        proxy_pass http://127.0.0.1:8081;
        proxy_http_version 1.1;

        # ---- WebSocket 终端必需 ----
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # 终端是长连接，别让它被过早掐断
        proxy_read_timeout  3600s;
        proxy_send_timeout  3600s;
        proxy_buffering     off;
    }
}

server {
    listen 80;
    server_name ssh.example.com;
    return 301 https://$host$request_uri;
}
```

把程序改成只监听本机（`SSHPILOT_HOST=127.0.0.1`），外部只能经反代进来。

### 7.3 只允许特定网段访问

```nginx
location / {
    allow 10.0.0.0/8;
    allow 192.168.0.0/16;
    deny  all;
    # ... 其余 proxy 配置同上
}
```

---

## 8. 安全加固清单

上线前逐条对照：

- [ ] **设置了访问口令**，且长度 ≥ 12、非字典词（`--password` / `SSHPILOT_PASSWORD`）
- [ ] **对外走 HTTPS**，程序只监听 `127.0.0.1`
- [ ] **`data/` 权限收紧**：`chmod 700 data && chmod 600 data/*`
- [ ] **`data/secret.key` 已备份**且不入库、不入镜像、不进 git（`.gitignore` 已覆盖）
- [ ] 防火墙只放行必要端口，不做 `0.0.0.0` 裸奔
- [ ] 若多人使用，开启「只读模式」（设置面板）防止误操作
- [ ] 定期查看「审计日志」，确认没有异常连接与命令
- [ ] 用非 root 账号运行程序（systemd 的 `User=` / Docker 的 `USER`）
- [ ] 考虑再加一层：VPN（WireGuard / Tailscale）或 OAuth 网关

> 程序内的主机指纹策略是「首次信任」（`AutoAddPolicy`）。如果你管理的机器有固定公网
> 地址，建议后续换成已知 hosts 白名单校验，防止中间人。

---

## 9. 数据备份、迁移与升级

### 9.1 备份

```bash
# 停服务后整目录打包最稳（SQLite 用 WAL，热备可能不一致）
sudo systemctl stop sshpilot
sudo tar czf sshpilot-backup-$(date +%F).tar.gz -C /opt/sshpilot data
sudo systemctl start sshpilot
```

关键文件：

| 文件 | 内容 | 丢了会怎样 |
|---|---|---|
| `data/secret.key` | 凭据加密密钥 | 已保存的 SSH 密码**全部无法解密**，需重新录入 |
| `data/sshpilot.db` | 账号、主机、自定义指令、审计、设置 | 账号与全部配置丢失 |
| `data/access_token.txt` | 自动生成的访问口令 | 重启会重新生成，旧口令失效 |

> 数据库里的账号密码是 PBKDF2 哈希，不可逆；但 `secret.key` + 数据库一起泄露，
> 就等于所有 SSH 凭据泄露。备份文件请加密保存，别放进公开仓库。

### 9.2 迁移到新机器

```bash
# 新机器
git clone <仓库> /opt/sshpilot && cd /opt/sshpilot
python -m venv .venv && .venv/bin/pip install -r requirements.txt

# 拷数据（含 secret.key，注意传输安全）
scp -r old:/opt/sshpilot/data ./data

sudo systemctl enable --now sshpilot
```

### 9.3 升级

```bash
cd /opt/sshpilot
sudo systemctl stop sshpilot
sudo cp -r data /tmp/sshpilot-data-backup     # 先备份
git pull
sudo -u sshpilot .venv/bin/pip install -r requirements.txt
sudo systemctl start sshpilot
sudo journalctl -u sshpilot -n 30 --no-pager
```

数据库结构变更由 `store.py` 里的 `CREATE TABLE IF NOT EXISTS` 自动处理，正常升级不需要手工迁移。
前端资源带 ETag，用户刷新页面即拿到新版本，无需清缓存。

### 9.4 回收 WAL 空间

SQLite 的 `-wal` 文件长期运行会变大（正常现象，会自动检查点）。需要手动收一下：

```bash
sudo systemctl stop sshpilot
sqlite3 /opt/sshpilot/data/sshpilot.db "PRAGMA wal_checkpoint(TRUNCATE); VACUUM;"
sudo systemctl start sshpilot
```

---

## 10. 故障排查

### 内网设备打不开

按顺序查：

1. **监听地址对不对**：`ss -lntp | grep 8081`，应该是 `0.0.0.0:8081` 而不是 `127.0.0.1:8081`
2. **防火墙**：`sudo ufw status` / `firewall-cmd --list-ports`；Windows 用 `netsh advfirewall firewall show rule name=all dir=in`
3. **同网段吗**：客户端和服务器要在可路由的网段，`ping` 通不代表端口通，用 `nc -vz IP 8081`
4. **云厂商安全组**：阿里云/腾讯云/AWS 的安全组是独立于系统防火墙的，要单独放行
5. **路由器 AP 隔离**：部分公共 WiFi 禁止客户端互访

### 页面能开，但终端一片空白 / 连不上

**99% 是 WebSocket 被挡**。检查反向代理是否转发了 `Upgrade` 与 `Connection` 头（见 7.2）。
浏览器 F12 → Network → WS，看 `/ws/term` 是否为 `101 Switching Protocols`。

### 终端提示符位置错乱 / 显示混乱

这类问题在 `README.md` 的「终端实现说明」里有完整解释（字宽测量、控制字符时序、宽字符）。
先确认浏览器缩放是 100%，且没有强制字体覆盖等宽字体。

### 连主机报「认证失败 / 私钥加载失败」

- 密码认证：确认服务端保留的是用户密码，不是 `sudo` 密码
- 私钥认证：容器/服务账号的运行用户必须有私钥读权限（`~/.ssh/id_ed25519`，600）
- 私钥带 passphrase 时要在主机配置里单独填 passphrase

### 「对方不是 SSH 服务或握手中断」

目标端口不是 SSH，或中间有设备劫持。用 `nc -vz host 22` 和 `ssh -v user@host` 在服务器上手工验证。

### 服务起来了但 502 / 500

看服务日志：

```bash
sudo journalctl -u sshpilot -n 100 --no-pager     # Linux
Get-Content .\data\web.err -Tail 50               # Windows
```

常见原因：`data/` 不可写（权限）、`secret.key` 无权读取、端口被占用。

### 端口被占用

```bash
ss -lntp | grep 8081        # Linux
Get-NetTCPConnection -LocalPort 8081 -State Listen    # Windows
```
