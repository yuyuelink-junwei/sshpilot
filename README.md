# SSHPilot · 浏览器里的 SSH 控制台 + 运维快捷指令库

一个可直接运行的 Web 应用：在浏览器里连 SSH 服务器，开真实终端，点选 **sing-box / Docker / SSH / FTP·SFTP / SMB / 文件 / 系统 / 日志 / 网络 / 软件源 / 网络探测 / 解锁检测** 十二组共 **145 条**快捷指令，填参数即出命令，一键在目标机上执行或写入终端。

还带**多账号体系**（每个账号的主机、指令、审计互相隔离）、**自定义指令**（自己加命令模板，跟着账号同步保存）和**资源监控**（CPU / 内存 / 网络 / 磁盘 / 负载）。

- 后端：Python 3 标准库 + paramiko（`http.server` + 自写 WebSocket，无 Web 框架）
- 前端：原生 HTML/CSS/JS，无构建步骤；终端为自研 VT100/ANSI 子集实现
- 数据库：SQLite（首次启动自动建表、创建管理员并种入演示主机）
- 凭据：Fernet（AES-128-CBC + HMAC）加密落库，密钥在 `data/secret.key`
- 账号：密码 PBKDF2-HMAC-SHA256（18 万轮）加盐存储，会话用 HttpOnly Cookie

> 打开即用：没登录过的浏览器会自动以**游客**身份进入，可以直接开终端、跑指令；
> 想跨设备同步主机与自定义指令时再注册。首次启动另预置管理员 **admin / admin888**。

---

## 1. 快速启动

### 只在本机用

```powershell
cd sshpilot
python run.py                      # http://127.0.0.1:8790，自动开浏览器
```

### 局域网其他设备访问（0.0.0.0）

**推荐用 8081 端口**——它落在本机已放行的 `8081-8112` 段内，无需管理员权限即可被内网访问：

```powershell
python run.py --host 0.0.0.0 --port 8081
```

若坚持用默认 8790，则必须先放行防火墙（需要管理员，见下一节）。

```powershell
python run.py --host 0.0.0.0 --port 8790                 # 端口需放行
python run.py --host 0.0.0.0 --port 8081 --no-guest      # 强制登录，关闭游客模式
```

启动后会打印所有可访问地址，例如：

```
SSHPilot 已启动，监听 0.0.0.0:8081
  局域网  : http://10.0.1.29:8081
  本机访问: http://127.0.0.1:8081
  快捷指令: 12 组 / 145 条内置（登录后可加自己的）
  初始账号: admin / admin888   ← 请登录后立即改密码
  游客模式: 已开启（不登录即可用；主机只存内存，自定义指令与监控需登录）
  提示: 内网设备打不开时，用管理员 PowerShell 放行端口：.\open-firewall.ps1 -Port 8081
```

其他设备浏览器直接打开 `http://10.0.1.29:8081` 就能用——**不登录也进得去**（游客模式），
想用高级功能时再注册或登录。

- 注意：Windows 防火墙需放行所用端口，见下一节

### 放行 Windows 防火墙

Windows 防火墙默认 `BlockInbound`，且本机对 python 没有任何入站放行规则。
**换端口不需要权限，加规则需要管理员权限**——两条路选一条：

| 方案 | 操作 | 是否需要管理员 |
|---|---|---|
| A. 用已放行端口 | `python run.py --host 0.0.0.0 --port 8081` | 否 |
| B. 放行 8790 | 双击 `放行防火墙.bat`，UAC 点「是」 | 是 |

方案 B 的命令行等价形式：

```powershell
# 以管理员身份运行 PowerShell
cd sshpilot
.\open-firewall.ps1                 # 放行 8790/TCP（专用网络）
.\open-firewall.ps1 -Port 8081      # 放行 8081
.\open-firewall.ps1 -Profile Private,Public
.\open-firewall.ps1 -Remove         # 撤销
```

或一行 netsh：

```powershell
netsh advfirewall firewall add rule name="SSHPilot (TCP 8790)" dir=in action=allow protocol=TCP localport=8790 profile=private
```

验证规则是否生效：

```powershell
netsh advfirewall firewall show rule name="SSHPilot (TCP 8790)"
```

> 注意：`Get-NetFirewallRule` 在非管理员会话里可能返回空列表，看着像「没有规则」，
> 用 `netsh advfirewall firewall show rule name=all dir=in` 才是真实策略。

### Windows 双击启动

`start.bat` 默认监听 `0.0.0.0:8081`（免放行端口），并同时拉起本地测试 sshd：

```
start.bat                # 0.0.0.0:8081 + 测试 sshd 2222
start.bat --local        # 只监听 127.0.0.1
start.bat --8790         # 改用 8790（需先放行防火墙）
start.bat --no-test      # 不起测试 sshd
```

若 `python` 不在 PATH，用运行时自带解释器：

```powershell
& "C:\Users\junwei\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -X utf8 run.py --host 0.0.0.0
```

### 安装依赖

```powershell
python -m pip install -r requirements.txt
```

只需要 `paramiko`（会连带装上 cryptography 等纯 Python 依赖，无需编译工具链）。

**离线 / 免安装**：把依赖打到项目内 `vendor/`，`run.py` 启动时会自动加入 `sys.path`，
适合拷到不能联网的机器直接跑：

```powershell
python -m pip install --target vendor -r requirements.txt
# 连同 vendor/ 一起拷走即可，无需再 pip install
```

> `vendor/` 体积约 16 MB，已在 `.gitignore` 里排除，不会进仓库。

环境变量：`SSHPILOT_HOST`、`SSHPILOT_PORT`、`SSHPILOT_DATA`（数据目录）。

完整的生产部署方案（systemd / Windows 服务 / Docker / 反向代理 + HTTPS / 备份升级）
见 **[DEPLOY.md](DEPLOY.md)**。

演示主机（首次启动自动创建）：

| 名称 | 地址 | 账号 | 说明 |
|---|---|---|---|
| 本机 SSH（演示） | `127.0.0.1:2222` | `demo` / `demo1234` | 需先运行 `python tests/fake_sshd.py` |
| 生产 Web | `192.0.2.10:22` | `deploy`（私钥） | 占位，改成真实主机 |
| 文件服务器 | `192.0.2.20:22` | `ops` | 占位，密码需重填 |

---

## 2. 界面

三栏布局（桌面）：

```
┌──────────┬───────────────────────────────┬──────────────┐
│ 主机列表  │ 会话标签 · 终端 · 状态栏        │ 执行 / 文件   │
│ 活动会话  │ 快捷指令搜索 + 分组筛选         │ 参数表单      │
│ 审计·设置 │ 指令卡片（145 张，可滚动）      │ 预览 / 结果   │
└──────────┴───────────────────────────────┴──────────────┘
```

移动端（手机 / 平板）改成单栏 + 抽屉 + 按键条：

```
┌─────────────────────────────┐
│ ☰  主机名 / 目标   ⌘  ▤      │  ← 顶栏
├─────────────────────────────┤
│                             │
│        终端（全宽全高）       │
│                             │
├─────────────────────────────┤
│ Esc Tab ^C Ctrl ← ↑ ↓ → ⏎ ⌨ │  ← 按键条
└─────────────────────────────┘
```

| 元素 | 说明 |
|---|---|
| ☰ | 左抽屉：主机列表、活动会话、审计、设置 |
| ⌘ | 底部弹出快捷指令搜索 + 145 张卡片，选完自动打开参数面板 |
| ▤ | 右抽屉：执行参数 / SFTP 文件 |
| 按键条 | 补上手机键盘打不出的键：`Esc` `Tab` `Ctrl-C` `Ctrl`(粘滞) 方向键 `Enter`，`⌨` 收起/弹出软键盘 |

### 移动端适配要点

- **断点**：`≤900px`，或**触屏且 ≤1100px**（手机横屏 926px、iPad 1024px 也走抽屉布局，
  否则三栏会把终端压到 400px 出头且按键条消失）
- **不自动聚焦**：手机上打开会话不弹软键盘，避免一进终端就被键盘挡掉半屏
- **软键盘适配**：监听 `visualViewport` 的 resize/scroll，键盘弹出后重新计算行列数
- **16px 输入框**：`pointer: coarse` 时表单字号强制 16px，避免 iOS 聚焦自动放大页面
- **安全区**：顶栏与按键条使用 `env(safe-area-inset-*)`，适配刘海屏与手势条
- **可点面积**：按键、主机项、面板页签高度均 ≥ 36px，横屏矮屏也不压缩
- **无 hover 残留**：触屏下取消 `:hover` 高亮，避免点过之后留一块灰

### 主要功能

- **终端**：点主机即开会话；支持 `ls --color`、`vim`、`top` 这类带 SGR 颜色与光标定位的输出；窗口缩放自动 `TIOCSWINSZ`
- **快捷指令**：搜索框按标题/描述/命令/tag 过滤；点卡片在右侧填参数，实时预览，可「在主机执行」（一次性 exec）或「写入终端」（打进交互 shell，适合 `tail -f`、`docker logs -f`）
- **文件**：右侧「文件」页签是 SFTP 浏览器，目录导航、上传（≤128 MiB）、下载、改名、删除、新建目录
- **审计**：连接、执行、上传下载、改文件全部落库；只读模式与危险指令确认可在「设置」里开关

### 深链接

界面状态可用 URL 表达，方便存书签或贴进工单：

```
http://127.0.0.1:8790/?host=1&preset=docker:logs&v_name=web&v_lines=500
http://127.0.0.1:8790/?host=1&preset=smb:mount&v_host=10.0.0.20
http://127.0.0.1:8790/?host=1&panel=files&path=/var/log
http://127.0.0.1:8790/?host=1&term=1        # 直接开终端
```

---

## 3. 账号、自定义指令与监控

### 3.1 不登录也能用（游客模式）

**打开就能用，不强制登录。** 没登录过的浏览器会自动进入一个匿名游客身份：

- 立刻可开终端、跑 145 条内置指令、传文件
- 可以临时添加主机，**但这些主机只存在服务端内存里**——关掉浏览器、退出游客、
  或会话过期就消失，不会写进数据库，避免在公用电脑上留下服务器密码
- 顶部有一条黄色提示条说明当前是游客态，点「注册 / 登录以同步」可随时升级
- 游客之间、游客与正式账号之间**完全隔离**

登录后解锁高级功能：

| 能力 | 游客 | 正式账号 |
|---|---|---|
| 开终端 / 跑内置指令 / 传文件 | ✅ | ✅ |
| 添加主机 | ✅ 仅本次会话（内存） | ✅ 落库保存 |
| **自定义指令**（保存/同步/跨设备） | ✕ 点了会引导登录 | ✅ |
| **系统监控**（CPU/内存/网络/磁盘） | ✕ 显示「需要登录」 | ✅ |
| 跨设备同步 | ✕ | ✅ |
| 设置密码 | ✕ | ✅ |

关闭游客模式（强制登录）：启动时加 `--no-guest`。

> 游客账号 7 天不活动会被自动回收，同时总数上限 300 个，避免数据库无限增长。
> 游客的临时主机按会话存放在内存里，服务重启也会清空。

### 3.2 账号与数据隔离

需要独立账号时，登录页可自助注册；首次启动还预置了管理员 **admin / admin888**。

- 密码：PBKDF2-HMAC-SHA256（18 万轮）+ 随机盐，数据库里绝无明文
- 会话：登录成功下发 `sp_session`（HttpOnly + SameSite=Lax，14 天）；改密码会踢掉其它设备
- **隔离**：主机、自定义指令、审计日志、个人设置全部带 `user_id`，
  A 账号看不到也用不了 B 账号的任何东西——连主机 id 都拿不到，直接请求会返回 404
- 会话列表也按账号过滤，不会看到别人的 SSH 连接
- 登录失败统一提示「用户名或密码错误」并固定延时，避免用户名枚举

> 旧版本创建的数据库会在启动时自动补齐 `user_id` 列，历史主机与设置归到第一个账号名下，
> 不会丢数据。

### 3.3 自定义指令（我的指令）

底部指令栏右侧的 **「＋ 指令」** 可以新增自己的命令模板，保存后归入「我的指令」分组，
只对自己可见，随账号同步（换设备登录同一账号即可看到）。

编辑器支持：

| 字段 | 说明 |
|---|---|
| 标题 / 说明 | 卡片上显示的名称与一句话解释 |
| 平台 | Linux / Windows / 通用（用于筛选） |
| 分组标签 | 便于分类，默认 `custom` |
| 命令模板 | 支持多行；参数写 `{name}`，条件块写 `{?flag}...{/flag}` |
| 参数定义 | JSON 数组，例如 `[{"name":"svc","label":"服务名","default":"nginx","type":"text"}]` |
| 标签 | 逗号分隔，参与搜索 |
| 危险标记 | 勾选后执行前二次确认 |

参数类型支持 `text` / `int` / `choice` / `bool` / `password`；`choice` 需给 `choices` 数组，
`bool` 参数要配合 `{?flag}...{/flag}` 条件块使用。

保存时服务端会校验：标题非空、命令非空、参数名必须是 `小写字母开头 + 小写字母/数字/下划线`、
命令里引用了但没声明的参数会被拒绝、`{Bad-Name}` 这类写错的花括号也会被拦下来提示。

自定义指令卡片带绿色「我的」角标，点角标或双击卡片进入编辑；右上角也能删。
每个账号最多 200 条。

### 3.4 资源监控

右侧面板「监控」页签，对当前选中主机实时采集：

- **CPU**：总使用率（两次采样差值算出）、核数、user / system / iowait 占比
- **负载**：1 / 5 / 15 分钟，并按核数换算成进度条
- **内存 / Swap**：已用、总量、百分比
- **网络**：上下行实时速率（字节/秒），按两次采样差值除以时间间隔得出
- **磁盘**：各挂载点已用 / 总量 / 百分比（跳过 tmpfs 等虚拟文件系统）
- **进程**：CPU 占用最高的几个进程
- **其他**：主机名、运行时长

实现方式是**一次 SSH exec 读 `/proc`**（`/proc/stat`、`/proc/meminfo`、`/proc/net/dev`、
`df`、`ps`），在服务端解析并算差值，所以只需要一条命令、对目标机没有额外依赖。

- 默认每 3 秒刷新，可在面板上关掉「自动刷新」或点 `⟳` 手动刷新
- 切换主机时自动重新采集
- 非 Linux 主机（读不到 `/proc`）会提示「暂不支持资源采集」，不会报错

---

### 3.5 管理后台（管理员）

用管理员账号登录后，侧栏账号卡片里有 **「管理后台」** 按钮，里面三个页签：

**概览**：账号总数、注册用户数、游客数、已停用数、主机总数、自定义指令总数、
审计条数、在线会话数，八个统计卡片一眼看完。

**用户管理**：表格列出所有账号（默认隐藏游客号，可勾选显示），支持按用户名搜索。
每行显示角色、状态、主机数、指令数、最近登录时间，可执行：

| 操作 | 效果 |
|---|---|
| 停用 / 启用 | 停用后**立刻踢掉该账号所有会话**，且无法再登录 |
| 重置密码 | 直接设新密码（至少 6 位），同时踢掉旧会话 |
| 删除 | 连同该账号的主机、自定义指令、审计、设置一起删除，不可恢复 |

安全约束（服务端强制，绕过前端也无效）：

- 不能停用或删除 **admin** 角色账号
- 不能删除当前登录的账号自己
- 游客账号没有密码，不提供重置
- 普通账号调用任何 `/api/admin/*` 都返回 403

**站点设置**：两个开关，改完立即生效并存库。

| 开关 | 关闭后的效果 |
|---|---|
| 开放注册 | 登录页不再显示「注册」页签，`/api/register` 直接 403，只有管理员能开号 |
| 允许游客使用 | 不再自动进入游客态，`/api/guest` 返回 403，必须登录才能用 |

> 启动参数 `--no-guest` 是硬开关：用了它之后，后台的「允许游客」会被锁死无法打开，
> 需去掉参数重启。

**边界说明**：管理员**看不到**其他账号保存的主机与 SSH 密码。所有凭据解密只在
实际发起连接时发生，管理接口不提供任何读取明文凭据的路径。管理员能做的是
账号层面的管理，不是数据层面的查看。

---

## 4. 快捷指令库（145 条）

| 分组 | 条数 | 内容举例 |
|---|---|---|
| 🛰 sing-box | 20 | 安装/check/format、systemd 重载、日志与级别、SS/ VLESS-Reality 入站片段、Reality 密钥对、TUN、Clash API 测速、规则集更新、分流测试、Docker 运行、Windows 客户端、订阅解码 |
| 🐳 Docker | 13 | 容器总览、stats、日志（-f / -t 开关）、inspect 网络与挂载、exec、cp、重启、拉新镜像重建、镜像排序、prune、compose、容器 IP、events |
| 🔑 SSH | 16 | 登录、keygen、ssh-copy-id、`~/.ssh/config` 别名、-L / -R / -D 隧道、ProxyJump、autossh 保活、批量执行、远端端口检查、sshfs、scp、rsync、sshd 加固检查、known_hosts 冲突 |
| 📤 FTP / SFTP | 10 | sftp 连接、`-b` 批量传输、lftp（ftp/ftps/sftp）、lftp mirror 同步、curl 上传下载、匿名探测、vsftpd 安装与配置、建账号、pure-ftpd、Windows 端 |
| 🗂 SMB / CIFS | 12 | smbclient 枚举/浏览/传文件、Linux cifs 挂载、fstab 自动挂载、Windows `net use` 映射与枚举、Samba 状态、新增共享、smbpasswd、nmap 探测、匿名访问 |
| 📦 文件与打包 | 9 | tar/zip 打包解包、自动识别格式、哈希校验、目录占用、找大文件、旧日志压缩清理、批量改名、本机 rsync |
| 🩺 系统巡检 | 14 | 一键体检、CPU/内存/磁盘/inode、端口、进程树、失败单元、服务启停、时间同步、账号提权面、定时任务、内核 OOM、软件包更新、重启前检查 |
| 📜 日志排查 | 8 | journalctl（时间窗/行数）、错误聚合、`tail -F`、带上下文 grep、Nginx TOP/状态码/慢请求、5xx 与 upstream、容器 json 日志、logrotate 试运行 |
| 🌐 网络诊断 | 10 | ping/mtr、端口探测、tcpdump、DNS（getent/dig）、路由、带宽、防火墙快照、代理环境与出口 IP、curl 全链路计时、MTU 分片 |
| 🪞 软件源加速 | 8 | Ubuntu/Debian/新版 deb822 换国内源、Rocky·Alma·CentOS 换源、pip/npm 换源、Docker 镜像加速、备份列表与回滚 |
| 🔍 网络探测 | 16 | 端口监听清单、某端口占用、连接状态统计、本机/远程/内网扫描、bash tcp 探活、去程与回程路由、延迟丢包、mtr 逐跳、出口 IP 与归属、指定 IP 查询、路由网卡、DNS 对比、一键体检 |
| 🎬 解锁检测 | 9 | Netflix / Disney+ / YouTube Premium 单点检测、流媒体综合、ChatGPT / Claude / Gemini 单点、AI 服务综合、完整地区检测脚本 |

每条指令声明：标题、说明、平台（linux/windows/any）、参数（含类型、默认值、下拉候选、帮助）、tags、是否危险（执行前二次确认）。

### 模板语法

```text
{name}                 参数占位（只替换「已声明」的参数名）
{?flag}...{/flag}      flag 为 bool 参数时，勾选才保留块内文本
{{.Name}}  {print}     **原样保留**：Go 模板、awk、curl -w 的 %{http_code} 都不受影响
```

> 只有指令里 `params` 声明过的名字才会被替换，所以模板可以直接写
> `docker inspect -f '{{range .Mounts}}{{.Source}}{{end}}'`、
> `awk '{print $1}'`、`curl -w '%{http_code}'`，不需要转义。

新增指令只需在 `sshpilot/presets.py` 里加一个 `X(...)`：

```python
X("dk:ps", "docker", "容器总览",
  "docker ps -a --format 'table {{.Names}}\\t{{.Status}}'",
  desc="端口、状态、镜像一屏看清。", tags=["list"]),
```

前端、后端、审计、深链接都会自动适配，`tests/check_presets.py` 会校验占位符与参数是否一一对应。

---

## 5. 目录结构

```
sshpilot/
  run.py                 启动入口（自动加载 vendor/，命令行参数解析）
  requirements.txt       Python 依赖（paramiko）
  Dockerfile             容器镜像
  docker-compose.yml     容器编排
  DEPLOY.md              生产部署说明（systemd / Windows / Docker / HTTPS）
  open-firewall.ps1      Windows 防火墙放行脚本
  放行防火墙.bat          上一项的提权包装（双击即用）
  start.bat              Windows 一键启动（含测试 sshd）
  sshpilot/
    presets.py           145 条内置指令 + 自定义指令校验/合并 + 渲染内核
    sshpool.py           SSH 会话池：交互 PTY / 一次性 exec / SFTP
    metrics.py           远端资源采集（一次 exec 读 /proc，服务端算差值）
    server.py            HTTP + WebSocket 路由 + 两层认证
    ws.py                RFC6455 WebSocket 服务端
    store.py             账号/会话/主机/自定义指令/审计/设置（按 user_id 隔离）
    crypto.py            凭据加密（Fernet，缺失时降级并提示）
  web/
    index.html           页面骨架（登录页 + 桌面三栏 + 移动端顶栏/按键条）
    app.css              深色主题、响应式断点、终端网格样式
    app.js               自研终端模拟器 + 账号/主机/指令/文件/监控交互
  tests/
    check_presets.py     指令库结构审计
    accounts_check.py    账号体系与数据隔离（41 项）
    admin_check.py       管理后台权限与开关（39 项）
    guest_check.py       游客模式（30 项）
    smoke.py             API + WebSocket 冒烟（50 项）
    ui_probe.py          桌面浏览器 UI 验证（21 项）
    ui_accounts_check.py 登录页/账号菜单/指令编辑器/监控面板（28 项）
    ui_admin_check.py    管理后台界面（18 项）
    ui_guest_check.py    游客模式界面（26 项）
    term_check.py        终端渲染一致性（27 项）
    ssh_session.py       真实 SSH 会话（13 项）
    ui_contrast.py       输入框对比度 + Tab 补全（11 项）
    mobile_check.py      移动端多视口适配（85 项）
    scrollback_check.py  回滚缓冲（17 项）
    perf_check.py        大输出性能（9 项）
    lan_check.py         局域网访问 + 认证
    fake_sshd.py         本地测试 SSH 服务（shell + exec + sftp）
    pty_probe.py         PTY 尺寸与 readline 行为诊断
  vendor/                paramiko 离线副本（可选，已被 .gitignore 排除）
  data/                  运行时生成：sshpilot.db、secret.key
```

---

## 6. API

只有一层认证：除 `/api/login`、`/api/register`、`/api/guest`、`/api/me` 外，
所有接口都需要 `sp_session` Cookie，且只能操作自己会话/账号的数据。

游客会话由 `/api/guest` 下发；游客对 `presets/custom`、`metrics` 的请求会返回
`403 need_login`，主机数据只存在于该会话的内存里。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/register` | 注册并自动登录 |
| POST | `/api/login` | 登录，下发会话 Cookie |
| POST | `/api/guest` | 创建游客会话（不登录直接用；可用 `--no-guest` 关闭） |
| POST | `/api/logout` | 退出并吊销会话 |
| GET | `/api/me` | 当前账号（未登录返回 `logged_in:false`） |
| POST | `/api/password` | 修改密码（会踢掉其它设备会话） |
| GET | `/api/state` | 主机、会话、指令库、设置、引擎信息 |
| POST | `/api/hosts` | 新增/更新主机（凭据加密，不回显） |
| DELETE | `/api/hosts/{id}` | 删除主机 |
| POST | `/api/hosts/{id}/test` | 连接测试（返回 banner 与耗时） |
| GET | `/api/presets?q=&group=&os=` | 指令检索（内置 + 我的指令） |
| GET | `/api/presets/{id}` | 指令详情 + 默认值 + 预览（自定义用 `u{uid}:{n}`） |
| POST | `/api/presets/render` | 渲染模板（返回命令与缺失参数） |
| POST | `/api/presets/custom` | 新增/更新自定义指令 |
| DELETE | `/api/presets/custom/{id}` | 删除自定义指令 |
| POST | `/api/exec` | 一次性执行（带超时、只读拦截、审计） |
| GET | `/api/metrics?host_id=` | 资源监控（CPU / 内存 / 网络 / 磁盘 / 负载 / 进程） |
| GET | `/api/files?host_id=&path=` | SFTP 列目录 |
| GET | `/api/files/download?host_id=&path=` | 下载（带 Content-Disposition） |
| POST | `/api/files/upload` | 上传（base64，≤128 MiB） |
| POST | `/api/files/mutate` | mkdir / rmdir / delete / rename |
| GET | `/api/audit` | 审计日志（仅本账号） |
| POST | `/api/settings` | 只读模式、危险确认、字号、监控间隔 |
| GET | `/api/sessions` | 活动的 SSH 会话（仅本账号） |
| GET | `/api/admin/overview` | 管理后台概览（仅管理员，含站点开关状态） |
| GET | `/api/admin/users` | 用户列表（仅管理员，带主机/指令/审计/会话统计） |
| POST | `/api/admin/users/{id}` | 停用/启用、重置密码、删除（`action` 字段区分） |
| POST | `/api/admin/settings` | 开放注册、允许游客（仅管理员） |
| WS | `/ws/term?host_id=&cols=&rows=` | 交互终端（JSON 帧：`in` / `out` / `resize` / `close`） |

WebSocket 帧格式：

```json
{"t":"in","d":"ls -al\r"}          // 键盘输入（浏览器 → 服务端）
{"t":"out","d":"total 12\r\n"}     // 终端输出（服务端 → 浏览器）
{"t":"resize","cols":120,"rows":36}
{"t":"closed","reason":"远端结束"}
```

`/api/metrics` 返回示例（网络速率为两次采样差值，首次调用为 0）：

```json
{
  "ok": true, "hostname": "web-01", "uptime": 86400, "at": 1797263978,
  "cpu": {"pct": 12.5, "cores": 4, "detail": {"user": 8.1, "system": 3.2, "iowait": 0.4, "steal": 0}},
  "load": [0.32, 0.28, 0.25],
  "mem": {"total": 8589934592, "used": 3221225472, "avail": 5368709120, "pct": 37.5},
  "swap": {"total": 2147483648, "free": 2147483648, "pct": 0.0},
  "net": {"rx_bps": 12345, "tx_bps": 6789, "ifaces": ["eth0"]},
  "disks": [{"fs": "/dev/sda1", "mount": "/", "total": 53687091200, "used": 21474836480, "avail": 32212254720, "pct": 40.0}],
  "top": [{"cpu": 12.3, "mem": 2.1, "name": "nginx"}]
}
```

---

## 7. 安全设计

- **账号体系**：密码 PBKDF2-HMAC-SHA256（18 万轮）加盐存储；会话 `sp_session` 为 HttpOnly + SameSite=Lax，14 天有效；改密码吊销该账号全部会话
- **数据隔离**：主机、自定义指令、审计、设置全部按 `user_id` 过滤，跨账号访问直接 404（连非法 id 的存在性都不暴露）
- **游客不落库**：游客的主机只放在服务端内存（按会话隔离），退出或会话过期即清空；游客也调不到自定义指令与监控接口
- **登录防枚举**：用户名不存在与密码错误返回同一提示，且失败固定延时 0.12s
- **凭据加密**：正式账号的密码 / 私钥内容经 Fernet 加密后入库，接口从不回显；`data/secret.key` 权限收紧到 600
- **主机指纹**：采用 `AutoAddPolicy`（首次信任），生产建议换成已知 hosts 白名单校验
- **只读模式**：开启后 `/api/exec` 与所有写文件操作直接 403，适合给同事演示
- **危险指令**：安装、重启、删除、挂载、prune 等执行前二次确认
- **审计**：记录连接、执行（含退出码）、上传下载、文件变更；不记录明文凭据
- **其他**：前端全部走 `textContent` / 转义，静态资源做路径穿越防护，内置测试 SSH 服务只在 `127.0.0.1` 监听

> 暴露到内网/公网时建议再加一层：Nginx/Caddy 反代 + HTTPS、来源 IP 白名单、或 VPN 接入。
> 登录本身是 POST 明文（除非上了 TLS），跨不可信网络务必先上 HTTPS。
> 公网部署建议加 `--no-guest`：否则任何人都能匿名连你服务器上的任意 SSH 目标。

---

## 8. 测试

```powershell
# 1) 指令库结构审计（不需要服务）
python tests/check_presets.py

# 2) 端到端 API + WebSocket（需先起 fake_sshd 与 run.py）
python tests/fake_sshd.py --port 2222
python run.py --no-browser
python tests/smoke.py

# 3) 真浏览器 UI 验证（需本机 Chrome/Edge）
python tests/ui_probe.py

# 4) 局域网访问验证（用内网 IP 测 HTTP + WebSocket 认证）
python tests/lan_check.py 192.168.1.10

# 5) 终端渲染一致性（宽字符/ANSI/备用屏/光标坐标，27 项）
python tests/term_check.py

# 6) 真实 SSH 会话（提示符位置、折行、中文、颜色、resize，13 项）
python tests/ssh_session.py

# 7) 输入框可读性 + Tab 补全（对比度、单次 Tab 出候选、Shift+Tab，11 项）
python tests/ui_contrast.py

# 8) 移动端适配（7 种视口 + 抽屉/按键条交互，85 项）
python tests/mobile_check.py

# 9) 回滚缓冲（向上翻历史、回到底部按钮、容量上限，17 项）
python tests/scrollback_check.py

# 10) 大输出性能（3000 行同步写入 / seq 5000，9 项）
python tests/perf_check.py

# 11) 账号体系（注册/登录/隔离/自定义指令/监控接口，41 项）
python tests/accounts_check.py

# 12) 游客模式接口（免登录、身份延续、游客隔离、不能改密，30 项）
python tests/guest_check.py

# 13) 账号相关界面（登录页/账号菜单/指令编辑器/监控面板，28 项）
python tests/ui_accounts_check.py

# 14) 游客模式界面（自动进入、提示条、引导注册、临时主机延续，26 项）
python tests/ui_guest_check.py

# 15) 管理后台（权限、用户管理、注册/游客开关，39 项）
python tests/admin_check.py

# 16) 管理后台界面（入口、三个页签、用户表、开关保存，18 项）
python tests/ui_admin_check.py

# 17) PTY 与补全诊断（直连 SSH，打印 stty size 与 readline 原始字节）
python tests/pty_probe.py
```

当前结果：

- `check_presets.py`：145 条指令、12 个分组，占位符/条件块/枚举默认值/花括号保留 全部通过
- `accounts_check.py`：**41 项断言通过**（未登录 401、admin 登录、数据隔离、跨账号 404、自定义指令增删改渲染、改密踢会话、登出失效、监控字段）
- `guest_check.py`：**30 项断言通过**（免登录创建游客、主机仅存内存、与 admin 双向隔离、身份延续、不能改密、不能存自定义指令、不能看监控）
- `smoke.py`：**50 项断言通过**（未登录 401、主机 CRUD、渲染、exec、只读拦截、SFTP 全操作、审计、静态资源、路径穿越、WebSocket 终端）
- `admin_check.py`：**39 项断言通过**（普通账号 403、停用即时踢线、重置密码、删除账号、注册/游客开关、不能动管理员自己）
- `ui_admin_check.py`：**18 项断言通过**（入口可见性、三页签、用户表、管理员不可删除、搜索过滤、开关落库）
- `ui_accounts_check.py`：**28 项断言通过**（登录页与注册切换、错误提示、侧栏账号、账号菜单、指令编辑器保存与删除、监控面板渲染）
- `ui_guest_check.py`：**26 项断言通过**（未登录直接进入、提示条、账号菜单引导、回到游客、指令与监控引导登录、临时主机刷新延续）
- `ui_probe.py`：**21 项断言通过**（三栏渲染、指令卡片、深链接、终端连接与回显、参数联动、执行结果、文件面板、无 JS 异常）
- `term_check.py`：**27 项断言通过**（字宽测量、中文占两列、`\r\n` 时序、SGR 时序、备用屏、光标定位、输入法层）
- `ssh_session.py`：**13 项断言通过**（真机 bash：提示符对齐、长命令折行不越界、中文回显、颜色解析、resize）
- `ui_contrast.py`：**11 项断言通过**（输入框对比度 ≥ 4.5:1、placeholder 可见、单次 Tab 列出候选、Shift+Tab 序列）
- `mobile_check.py`：**85 项断言通过**（7 种视口零横向溢出、抽屉开合、按键条 ≥36px、面板不遮挡按键条、移动端 Tab 触发远端补全）
- `scrollback_check.py`：**17 项断言通过**（历史入 DOM、能滚到最早一行、翻历史不拽回底部、回到底部按钮、`ESC[3J` 清空、容量上限）
- `perf_check.py`：**9 项断言通过**（`seq 1 5000` 完整到达且耗时 ~200ms，历史 DOM 与缓冲一致）
- `lan_check.py`：内网 IP 上无凭据 401、登录后 200、WS 握手 101、终端命令回显 全部通过

---

## 9. 终端实现说明（重要）

终端是自研的 VT100/ANSI 子集，没有用 xterm.js。它对以下几件事有严格要求，
任何一项出错都会表现为「显示错乱 / 提示符位置不对」：

### 9.1 字符宽度必须在挂载后测量

```js
_measure() {  // 只在元素已进入 DOM 且有布局时调用
  probe.textContent = "M".repeat(100);
  const w = probe.getBoundingClientRect().width / 100;   // 13px 等宽字体约 7.15px
}
```

未挂载时 `getBoundingClientRect()` 返回 0，若回退到兜底值 8px，
会和真实字宽差 19%，导致光标每列偏移、列数算错、远端换行点与本地不一致 —— 这就是
`root@junwei_docker:/etc#` 位置偏移的根因。测量结果会写回 CSS 变量 `--char-h`，
保证每行实际高度与坐标计算完全一致。

### 9.2 控制字符前必须先结算文本

```js
if (ch === "\r" || ch === "\n" || ...) {
  this._flushText(out);   // 先落屏
  out = "";
  // 再处理 \r / \n / \b / \t
}
```

bash 的 echo 是一帧 `cd /etc\r\n`。如果先执行换行再刷文本，
`cd /etc` 会被写到下一行行首，与新的提示符粘在一起。

### 9.3 转义序列同理

`\x1b[31mRED\x1b[0m` 必须先把 `RED` 用红色落屏，再处理复位，否则颜色会串到前一段文字。

### 9.4 中文宽字符占两列

CJK 字符按 2 列处理，右半格标记 `cont=1` 且不参与渲染；覆盖宽字符时会把另一半也清掉，
避免残影。未处理会导致整行错位。

### 9.5 备用屏

进入 `\x1b[?1049h`（vim / top / less）时保存主屏并切到空白屏，退出时恢复，
否则 TUI 会叠在历史输出上。

### 9.6 输入法

终端用一个隐藏 `<textarea>` 承接输入：只有可编辑元素才会触发 `composition` 事件，
否则中文输入法上屏的汉字收不到。候选窗位置跟随光标 `transform`。

### 9.7 Tab 补全

远端 bash 的补全由 readline 负责，但有两个体验问题：

1. **焦点丢失**：点过快捷指令卡片或按钮后，浏览器会把 Tab 当成界面导航，
   按键根本到不了终端。终端为此常驻一个全局按键路由 —— 只要焦点不在
   `input / textarea / select` 上，所有按键都转给当前终端。
2. **要按两三次才出候选**：bash 遇到多候选时先只回一个 `BEL`（`0x07`），
   第二次才打印列表。终端检测「按 Tab 后只收到纯响铃」，自动补发一次 Tab，
   于是**按一次就能看到候选列表**。此项可在「设置 → Tab 按一次即列出候选」关闭。

另外支持 `Shift+Tab`（发送 `ESC[Z`，反向补全）。

### 9.8 回滚缓冲（向上翻历史）

滚出视口的行不会丢：`_scrollUp()` 把被顶掉的行**按已渲染的 HTML** 存进 `history`
（保留颜色，比存 cells 对象省一个数量级内存），由 `.term-history` 容器渲染，
和视口一起在滚动容器里向上翻。

几个必须注意的点：

- **光标坐标要加偏移**：`(history.length + cy) * charH`，否则翻到历史时
  光标会盖在当前行上
- **不抢滚动位置**：用户往上翻时新输出不把视口拽回底部（`isAtBottom()` 判定），
  只在底部附近才自动跟随
- **增量渲染**：新增历史只 append 新行，裁剪时从头部按差额删，不整块重建 ——
  否则每写一行都要重建几千行
- **不在换行里滚屏**：`_lineFeed()` 绝对不能调用 `autoScroll()`，那会每行读一次
  `scrollHeight` 强制同步布局；`seq 1 5000` 会从 200ms 涨到 40s+
- **容量上限**：默认 8000 行，超出从最早的开始丢
- **`ESC[3J`** 会连同回滚缓冲一起清空（`clear` 命令的行为）

右侧浮出「↓ 回到底部」按钮，向上翻历史时出现，点一下回到底并隐藏。

### 9.9 已支持的序列

`A B C D E F G d H f J K L M P @ X S T m r h l n c`、OSC 标题、`7/8` 保存恢复、
DECAWM/光标显隐/备用屏私有模式、256 色与真彩色、DSR 光标位置回报。

### 9.10 已知边界

鼠标事件（`?1000h` 等）、自定义键位表、图像协议（sixel/kitty）未实现；
极少数依赖这些特性的 TUI 仍可能显示异常。

## 10. 其他限制

1. 上传走 base64 JSON，单文件上限 128 MiB；超过请用 SFTP 快捷指令里的 `sftp -b` / `rsync`。
2. 一次性 exec 为非 PTY 通道，`top`、`vim` 这类需要终端的命令请用交互终端或「写入终端」。
3. 私钥暂不支持从系统 ssh-agent 读取（`allow_agent=True` 已开，但本机 agent 需自行启动）。
4. 无多用户体系：所有登录到本页面的人共享同一套主机与设置，仅适合个人或小团队内网使用。
