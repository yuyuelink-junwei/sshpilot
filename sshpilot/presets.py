# -*- coding: utf-8 -*-
"""快捷指令库：sing-box / Docker / SSH / FTP·SFTP / SMB / 系统巡检 / 日志 / 网络。

设计约束
--------
* 每条指令是一份「模板」，参数用 `{name}` 占位，布尔开关用 `{?flag}...{/flag}` 条件块。
* 指令可包含多行，按行直接下发到远端 shell。
* `os` 决定在前端用哪个高亮 / 提示：linux / windows / any。
* `danger` 标记会改变系统状态的指令，前端二次确认。
* 参数声明在 `p()` 里，带默认值即可一键执行；不填也不会报错（保留占位符）。

渲染规则见 render()，与前端 lib/render.js 的算法保持一致。
"""
from __future__ import annotations

import re

GROUPS = [
    {"id": "singbox", "name": "sing-box", "icon": "🛰", "desc": "代理内核安装、配置、运行与订阅"},
    {"id": "docker", "name": "Docker", "icon": "🐳", "desc": "容器、镜像、compose、日志与清理"},
    {"id": "ssh", "name": "SSH", "icon": "🔑", "desc": "登录、密钥、隧道、跳板与批量执行"},
    {"id": "ftp", "name": "FTP / SFTP", "icon": "📤", "desc": "lftp/curl 上传下载、sftp 批量传输、服务端搭建"},
    {"id": "smb", "name": "SMB / CIFS", "icon": "🗂", "desc": "共享枚举、挂载、Windows 端映射"},
    {"id": "file", "name": "文件与打包", "icon": "📦", "desc": "tar/zip、校验、批量改名、磁盘占用"},
    {"id": "sys", "name": "系统巡检", "icon": "🩺", "desc": "CPU/内存/磁盘/进程/服务/时间"},
    {"id": "log", "name": "日志排查", "icon": "📜", "desc": "journalctl、tail、grep、nginx 日志统计"},
    {"id": "net", "name": "网络诊断", "icon": "🌐", "desc": "连通性、端口、抓包、DNS、防火墙"},
    {"id": "mirror", "name": "软件源加速", "icon": "🪞", "desc": "apt/yum/pip/npm/docker 换源与回滚"},
    {"id": "probe", "name": "网络探测", "icon": "🔍", "desc": "端口监听、扫描、路由、延迟、IP 归属"},
    {"id": "unlock", "name": "解锁检测", "icon": "🎬", "desc": "流媒体与 AI 服务的地区可用性检测"},
]

OS_CHOICES = ("linux", "windows", "any")

_PH = re.compile(r"{([a-z][a-z0-9_]{0,31})}")
_COND = re.compile(r"{\?([a-z][a-z0-9_]{0,31})}(.*?){/\1}", re.S)


def P(name, label, default="", help="", type="text", choices=None, placeholder="",
      required=False):
    """声明一个模板参数。

    required=True 表示没有合理默认值、必须由用户填（例如自己的公网 IP），
    这类参数允许 default 为空，渲染时会以 {name} 原样保留提示用户填写。
    """
    return {
        "name": name, "label": label, "default": default, "help": help,
        "type": type, "choices": list(choices or []),
        "placeholder": placeholder or str(default or ""),
        "secret": type == "password",
        "required": bool(required),
    }


def X(pid, group, title, cmd, *, os="linux", desc="", params=None, tags=None,
      danger=False, note=""):
    """声明一条快捷指令。"""
    return {
        "id": pid, "group": group, "title": title, "desc": desc, "cmd": cmd,
        "os": os, "params": params or [], "tags": list(tags or []),
        "danger": bool(danger), "note": note,
    }


# ---------------------------------------------------------------- sing-box
SINGBOX = [
    X("sbx:install", "singbox", "安装 sing-box（官方脚本）",
      "curl -fsSL https://sing-box.app/install.sh -o /tmp/sb-install.sh\n"
      "sudo bash /tmp/sb-install.sh {?channel}--beta{/channel}",
      desc="Linux 一键安装，自动写入 systemd 单元。--beta 安装测试通道。",
      params=[P("channel", "测试通道", "", "勾选则加 --beta", type="bool")],
      tags=["install", "systemd"], danger=True),
    X("sbx:version", "singbox", "版本与更新检查",
      "sing-box version\n"
      "curl -fsSL https://api.github.com/repos/SagerNet/sing-box/releases/latest "
      "| grep -m1 '\"tag_name\"'",
      desc="对比本机版本与 GitHub 最新 release。",
      tags=["version"]),
    X("sbx:check", "singbox", "配置语法检查",
      "sudo sing-box check -c {config} -D {workdir}",
      desc="改完配置先 check，再重启，避免服务起不来。",
      params=[P("config", "配置文件", "/etc/sing-box/config.json"),
              P("workdir", "工作目录", "/etc/sing-box")],
      tags=["config", "check"]),
    X("sbx:format", "singbox", "格式化配置（原地写回）",
      "sudo sing-box format -c {config} -w\nsudo sing-box check -c {config}",
      desc="统一缩进与字段顺序，配合 check 一起用。",
      params=[P("config", "配置文件", "/etc/sing-box/config.json")],
      tags=["config"], danger=True),
    X("sbx:status", "singbox", "服务状态与自启",
      "systemctl status sing-box --no-pager -l\nsystemctl is-enabled sing-box",
      desc="看进程、上次退出码、是否开机自启。",
      tags=["systemd", "status"]),
    X("sbx:restart", "singbox", "重载 / 重启服务",
      "sudo systemctl restart sing-box\nsleep 1\nsystemctl is-active sing-box\n"
      "sudo journalctl -u sing-box -n 30 --no-pager",
      desc="restart 后立刻回看最近 30 行日志确认无 panic。",
      tags=["systemd"], danger=True),
    X("sbx:reload", "singbox", "热重载（SIGHUP）",
      "sudo systemctl reload sing-box || sudo kill -HUP $(pidof sing-box)\n"
      "sudo journalctl -u sing-box -n 20 --no-pager",
      desc="部分版本支持 SIGHUP 重载，失败自动退回 kill -HUP。",
      tags=["systemd"], danger=True),
    X("sbx:logs", "singbox", "实时日志",
      "sudo journalctl -u sing-box -f -n {lines} --no-pager",
      desc="Ctrl+C 结束；日志级别在 config 的 log.level 调整。",
      params=[P("lines", "起始行数", "100", type="int")],
      tags=["log"]),
    X("sbx:logs-level", "singbox", "临时提高日志级别",
      "sudo sed -i 's/\"level\"[[:space:]]*:[[:space:]]*\"[a-z]*\"/\"level\": \"{level}\"/' {config}\n"
      "sudo sing-box check -c {config} && sudo systemctl restart sing-box",
      desc="排查完记得改回 info，debug 日志量大。",
      params=[P("config", "配置文件", "/etc/sing-box/config.json"),
              P("level", "级别", "debug", type="choice",
                choices=["trace", "debug", "info", "warn", "error"])],
      tags=["log", "troubleshoot"], danger=True),
    X("sbx:config-cat", "singbox", "查看当前生效配置",
      "sudo cat {config} | python3 -m json.tool",
      desc="带 json 格式化输出；没有 python3 就换成 jq。",
      params=[P("config", "配置文件", "/etc/sing-box/config.json")],
      tags=["config"]),
    X("sbx:inbound-ss", "singbox", "生成 Shadowsocks 入站片段",
      "cat > /tmp/inbound-ss.json <<'EOF'\n"
      "{\n"
      "  \"type\": \"shadowsocks\",\n"
      "  \"tag\": \"ss-in\",\n"
      "  \"listen\": \"::\",\n"
      "  \"listen_port\": {port},\n"
      "  \"method\": \"{method}\",\n"
      "  \"password\": \"{password}\",\n"
      "  \"multiplex\": { \"enabled\": true }\n"
      "}\n"
      "EOF\npython3 -m json.tool /tmp/inbound-ss.json",
      desc="生成后手工并入 inbounds 数组，再执行 check。",
      params=[P("port", "端口", "8388", type="int"),
              P("method", "加密方式", "2022-blake3-aes-128-gcm", type="choice",
                choices=["2022-blake3-aes-128-gcm", "2022-blake3-aes-256-gcm",
                         "2022-blake3-chacha20-poly1305", "aes-256-gcm", "chacha20-ietf-poly1305"]),
              P("password", "密码", "CHANGE_ME", type="password")],
      tags=["config", "shadowsocks"]),
    X("sbx:inbound-vless", "singbox", "生成 VLESS + Reality 入站片段",
      "cat > /tmp/inbound-vless.json <<'EOF'\n"
      "{\n"
      "  \"type\": \"vless\",\n"
      "  \"tag\": \"vless-in\",\n"
      "  \"listen\": \"::\",\n"
      "  \"listen_port\": {port},\n"
      "  \"users\": [{ \"uuid\": \"{uuid}\", \"flow\": \"xtls-rprx-vision\" }],\n"
      "  \"tls\": {\n"
      "    \"enabled\": true,\n"
      "    \"server_name\": \"{sni}\",\n"
      "    \"reality\": { \"enabled\": true, \"handshake\": { \"server\": \"{sni}\", \"server_port\": 443 },\n"
      "                  \"private_key\": \"{private_key}\", \"short_id\": [\"{short_id}\"] }\n"
      "  }\n"
      "}\n"
      "EOF\npython3 -m json.tool /tmp/inbound-vless.json",
      desc="private_key 用 sing-box generate reality-keypair 生成。",
      params=[P("port", "端口", "443", type="int"),
              P("uuid", "UUID", "00000000-0000-4000-8000-000000000000"),
              P("sni", "伪装域名", "www.microsoft.com"),
              P("private_key", "Reality 私钥", "GENERATE_ME"),
              P("short_id", "Short ID", "0123456789abcdef")],
      tags=["config", "vless", "reality"]),
    X("sbx:keypair", "singbox", "生成 Reality 密钥对 / UUID",
      "sing-box generate reality-keypair\nsing-box generate uuid",
      desc="把输出的 PrivateKey 填进 inbound.tls.reality.private_key。",
      tags=["reality", "uuid"]),
    X("sbx:tun", "singbox", "开启 TUN 入站（全局代理）",
      "cat >> {config} <<'EOF'\nEOF\n"
      "grep -q '\"type\": \"tun\"' {config} || echo '请手工加入 inbounds: {\"type\":\"tun\",\"tag\":\"tun-in\",\"address\":[\"172.19.0.1/30\"],\"auto_route\":true,\"strict_route\":true}'",
      desc="TUN 需要 root 与 /dev/net/tun；容器内还要 --cap-add=NET_ADMIN。",
      params=[P("config", "配置文件", "/etc/sing-box/config.json")],
      tags=["tun"], danger=True),
    X("sbx:clash-api", "singbox", "Clash API 查看出口与延迟",
      "curl -s http://127.0.0.1:{api_port}/proxies | python3 -m json.tool | head -60\n"
      "curl -s http://127.0.0.1:{api_port}/proxies/{proxy}/delay?timeout=5000"
      "&url=http://www.gstatic.com/generate_204",
      desc="config 里 experimental.clash_api.external_controller 需已开启。",
      params=[P("api_port", "API 端口", "9090", type="int"),
              P("proxy", "代理组/节点名", "proxy")],
      tags=["clash-api", "monitor"]),
    X("sbx:ruleset", "singbox", "更新规则集 / Geo 数据",
      "curl -fsSL -o /etc/sing-box/geoip.db https://github.com/SagerNet/sing-geoip/releases/latest/download/geoip.db\n"
      "curl -fsSL -o /etc/sing-box/geosite.db https://github.com/SagerNet/sing-geosite/releases/latest/download/geosite.db\n"
      "ls -lh /etc/sing-box/*.db",
      desc="1.11+ 用 rule_set 远程订阅时不需要这两个文件。",
      params=[], tags=["ruleset"], danger=True),
    X("sbx:route-test", "singbox", "分流测试（curl 走代理）",
      "curl -x socks5h://127.0.0.1:{socks_port} -s -o /dev/null "
      "-w 'via-proxy %{http_code} %{time_total}s\\n' https://www.gstatic.com/generate_204\n"
      "curl -s -o /dev/null -w 'direct    %{http_code} %{time_total}s\\n' "
      "https://www.gstatic.com/generate_204",
      desc="对比代理链与直连的延迟/状态码，快速判断分流是否生效。",
      params=[P("socks_port", "SOCKS 端口", "1080", type="int")],
      tags=["test", "socks"]),
    X("sbx:docker-run", "singbox", "Docker 方式运行 sing-box",
      "docker run -d --name sing-box --restart unless-stopped \\\n"
      "  --network host --cap-add NET_ADMIN \\\n"
      "  -v /etc/sing-box:/etc/sing-box \\\n"
      "  ghcr.io/sagernet/sing-box:{tag} -D /etc/sing-box -c /etc/sing-box/config.json run",
      desc="host 网络下不要映射端口；容器内 TUN 需要 NET_ADMIN。",
      params=[P("tag", "镜像标签", "latest", type="choice",
                choices=["latest", "latest-beta", "v1.11.0"])],
      tags=["docker"], danger=True),
    X("sbx:client-win", "singbox", "Windows 客户端配置位置",
      "Get-Service sing-box | Format-List Status,StartType\n"
      "Get-Content '{config}' -Raw | ConvertFrom-Json | ConvertTo-Json -Depth 20",
      desc="Windows 版服务名 sing-box，配置默认在 ProgramData 下。",
      os="windows",
      params=[P("config", "配置文件", "C:\\ProgramData\\sing-box\\config.json")],
      tags=["windows"]),
    X("sbx:sub", "singbox", "订阅链接拉取与解码",
      "curl -fsSL -A 'sing-box/{ua_ver}' '{sub_url}' -o /tmp/sub.txt\n"
      "head -c 200 /tmp/sub.txt; echo\n"
      "python3 - <<'EOF'\nimport base64,pathlib\n"
      "raw=pathlib.Path('/tmp/sub.txt').read_text().strip()\n"
      "try:\n    print(base64.b64decode(raw+'='*(-len(raw)%4)).decode()[:800])\nexcept Exception as e:\n    print('not base64:',e)\nEOF",
      desc="机场订阅通常是 base64 的节点列表，先落盘再解码排查。",
      params=[P("sub_url", "订阅地址", "https://example.com/api/v1/client/subscribe?token=TOKEN"),
              P("ua_ver", "UA 版本", "1.11.0")],
      tags=["sub"]),
]

# ---------------------------------------------------------------- Docker
DOCKER = [
    X("dk:ps", "docker", "容器总览（含停止的）",
      "docker ps -a --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}\\t{{.Ports}}'",
      desc="端口、状态、镜像一屏看清。", tags=["list"]),
    X("dk:stats", "docker", "实时资源占用",
      "docker stats --no-stream --format "
      "'table {{.Name}}\\t{{.CPUPerc}}\\t{{.MemUsage}}\\t{{.NetIO}}\\t{{.BlockIO}}'",
      desc="去掉 --no-stream 变成持续刷新。", tags=["monitor"]),
    X("dk:logs", "docker", "容器日志",
      "docker logs --tail {lines} {?follow}-f {/follow}{?timestamps}-t {/timestamps}{name} 2>&1",
      desc="默认最后 200 行；勾选 -f 持续跟踪（Ctrl+C 断开）。",
      params=[P("name", "容器名", "app"),
              P("lines", "行数", "200", type="int"),
              P("follow", "持续跟踪", "", type="bool"),
              P("timestamps", "带时间戳", "", type="bool")],
      tags=["log"]),
    X("dk:inspect", "docker", "检查容器网络与挂载",
      "docker inspect -f '{{json .NetworkSettings.Networks}}' {name} | python3 -m json.tool\n"
      "docker inspect -f '{{range .Mounts}}{{.Type}} {{.Source}} -> {{.Destination}}{{\"\\n\"}}{{end}}' {name}",
      desc="排查「容器里连不上库」先看 Networks 和 Mounts。",
      params=[P("name", "容器名", "app")], tags=["inspect"]),
    X("dk:exec", "docker", "进入容器 Shell",
      "docker exec -it {name} {shell}",
      desc="没有 bash 的镜像换成 sh。",
      params=[P("name", "容器名", "app"),
              P("shell", "Shell", "/bin/bash", type="choice",
                choices=["/bin/bash", "/bin/sh", "/bin/ash"])],
      tags=["exec"]),
    X("dk:cp", "docker", "容器与宿主机互拷文件",
      "docker cp {name}:{src} {dst}",
      desc="反过来就写成宿主机路径:容器路径。",
      params=[P("name", "容器名", "app"),
              P("src", "源路径", "/app/config.yaml"),
              P("dst", "目标路径", "./config.yaml")],
      tags=["file"]),
    X("dk:restart", "docker", "重启 / 停止 / 启动",
      "docker {action} {name} && sleep 1 && docker ps --filter name={name} "
      "--format 'table {{.Names}}\\t{{.Status}}'",
      desc="动作执行后自动回显状态。",
      params=[P("name", "容器名", "app"),
              P("action", "动作", "restart", type="choice",
                choices=["restart", "stop", "start", "kill"])],
      tags=["lifecycle"], danger=True),
    X("dk:update", "docker", "拉新镜像并原地重建",
      "docker pull {image}:{tag}\n"
      "docker stop {name} && docker rm {name}\n"
      "docker run -d --name {name} --restart unless-stopped {?ports}-p {ports} {/ports}"
      "{?volumes}-v {volumes} {/volumes}{image}:{tag}",
      desc="先记录原 run 参数（docker inspect），否则容易丢端口和卷。",
      params=[P("image", "镜像", "nginx"),
              P("tag", "标签", "latest"),
              P("name", "容器名", "web"),
              P("ports", "端口映射", "8080:80"),
              P("volumes", "卷映射", "/data/web:/usr/share/nginx/html")],
      tags=["update"], danger=True),
    X("dk:images", "docker", "镜像列表与体积排序",
      "docker images --format 'table {{.Repository}}\\t{{.Tag}}\\t{{.ID}}\\t{{.Size}}' \\\n"
      "  | (head -1; tail -n +2 | sort -k4 -h -r)",
      desc="按体积倒序，快速找出大镜像。", tags=["image"]),
    X("dk:prune", "docker", "清理悬空资源",
      "docker system df\ndocker {scope} prune -f",
      desc="scope=system 会连未使用镜像一起删；生产环境先看 df 再决定。",
      params=[P("scope", "清理范围", "image", type="choice",
                choices=["image", "container", "volume", "network", "system"])],
      tags=["cleanup"], danger=True),
    X("dk:compose-up", "docker", "Compose 启停与状态",
      "cd {dir}\ndocker compose {action} {?service}{service}{/service}\n"
      "docker compose ps",
      desc="Compose V2 命令是 docker compose（无连字符）。",
      params=[P("dir", "项目目录", "/opt/app"),
              P("action", "动作", "up -d", type="choice",
                choices=["up -d", "down", "restart", "pull", "logs --tail 100"]),
              P("service", "指定服务", "")],
      tags=["compose"], danger=True),
    X("dk:net", "docker", "查看容器 IP 与端口映射",
      "docker ps -q | xargs -r docker inspect "
      "-f '{{.Name}} {{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}'",
      desc="配合宿主机 ss -lntp 定位端口占用。", tags=["network"]),
    X("dk:events", "docker", "事件流（排障）",
      "timeout {sec} docker events --filter 'type=container' "
      "--format '{{.Time}} {{.Action}} {{.Actor.Attributes.name}}'",
      desc="默认抓 60 秒内的事件，看容器为何反复重启。",
      params=[P("sec", "持续秒数", "60", type="int")], tags=["events"]),
]

# ---------------------------------------------------------------- SSH
SSH = [
    X("ssh:login", "ssh", "登录远端",
      "ssh -p {port} -i {key} {user}@{host}",
      desc="本机私钥登录；首次连接会提示校验指纹。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("key", "私钥路径", "~/.ssh/id_ed25519")],
      tags=["login"]),
    X("ssh:keygen", "ssh", "生成密钥对",
      "ssh-keygen -t ed25519 -a 100 -C '{user}@{host}' -f ~/.ssh/id_ed25519_{tag}\n"
      "ssh-keygen -lf ~/.ssh/id_ed25519_{tag}.pub",
      desc="ed25519 更短更安全；老设备不支持时改用 -t rsa -b 4096。",
      params=[P("user", "用户", "root"),
              P("host", "主机", "10.0.0.10"),
              P("tag", "标签", "prod")],
      tags=["key"]),
    X("ssh:copyid", "ssh", "下发公钥（免密）",
      "ssh-copy-id -i {key}.pub -p {port} {user}@{host}\n"
      "ssh -p {port} -i {key} {user}@{host} 'echo ok; whoami'",
      desc="权限不对时远端执行 chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("key", "私钥路径", "~/.ssh/id_ed25519")],
      tags=["key", "login"], danger=True),
    X("ssh:config", "ssh", "写 ~/.ssh/config 别名",
      "cat >> ~/.ssh/config <<'EOF'\n"
      "Host {alias}\n"
      "    HostName {host}\n"
      "    Port {port}\n"
      "    User {user}\n"
      "    IdentityFile {key}\n"
      "    ServerAliveInterval 30\n"
      "    ServerAliveCountMax 3\n"
      "EOF\nchmod 600 ~/.ssh/config\ngrep -A7 'Host {alias}' ~/.ssh/config",
      desc="之后 ssh {alias} 即可；ServerAlive 防掉线。",
      params=[P("alias", "别名", "prod-web"),
              P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("key", "私钥路径", "~/.ssh/id_ed25519")],
      tags=["config"], danger=True),
    X("ssh:local-forward", "ssh", "本地端口转发（-L）",
      "ssh -N -L {lport}:{rhost}:{rport} -p {port} {user}@{host}",
      desc="把远端内网服务映射到本机 127.0.0.1:{lport}。",
      params=[P("host", "跳板机", "10.0.0.10"),
              P("port", "SSH 端口", "22", type="int"),
              P("user", "用户", "root"),
              P("lport", "本地端口", "13306", type="int"),
              P("rhost", "目标主机", "127.0.0.1"),
              P("rport", "目标端口", "3306", type="int")],
      tags=["tunnel"]),
    X("ssh:remote-forward", "ssh", "远程端口转发（-R）",
      "ssh -N -R {rport}:{lhost}:{lport} -p {port} {user}@{host}",
      desc="把本机服务暴露到远端的 127.0.0.1:{rport}；网关端口需 sshd GatewayPorts yes。",
      params=[P("host", "远端主机", "10.0.0.10"),
              P("port", "SSH 端口", "22", type="int"),
              P("user", "用户", "root"),
              P("rport", "远端端口", "18080", type="int"),
              P("lhost", "本机地址", "127.0.0.1"),
              P("lport", "本机端口", "8080", type="int")],
      tags=["tunnel"]),
    X("ssh:socks", "ssh", "动态转发（SOCKS5 代理）",
      "ssh -N -D {port_bind} -p {port} {user}@{host}",
      desc="浏览器/curl 指向 socks5h://127.0.0.1:{port_bind}。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "SSH 端口", "22", type="int"),
              P("user", "用户", "root"),
              P("port_bind", "本地 SOCKS 端口", "1080", type="int")],
      tags=["tunnel", "proxy"]),
    X("ssh:jump", "ssh", "多级跳板（ProxyJump）",
      "ssh -J {jump_user}@{jump_host}:{jump_port} -p {port} {user}@{host}",
      desc="等价于 ssh -o ProxyCommand；跳板机不用额外配置。",
      params=[P("jump_host", "跳板机", "10.0.0.10"),
              P("jump_port", "跳板端口", "22", type="int"),
              P("jump_user", "跳板用户", "root"),
              P("host", "目标主机", "192.168.1.20"),
              P("port", "目标端口", "22", type="int"),
              P("user", "目标用户", "root")],
      tags=["tunnel", "jump"]),
    X("ssh:autossh", "ssh", "autossh 保活隧道",
      "autossh -M 0 -f -N -o 'ServerAliveInterval 30' -o 'ServerAliveCountMax 3' \\\n"
      "  -R {rport}:localhost:{lport} -p {port} {user}@{host}\n"
      "pgrep -af 'autossh.*{rport}'",
      desc="生产建议再套 systemd 单元，避免进程被杀后不复活。",
      params=[P("host", "远端", "10.0.0.10"),
              P("port", "SSH 端口", "22", type="int"),
              P("user", "用户", "root"),
              P("rport", "远端端口", "18080", type="int"),
              P("lport", "本机端口", "8080", type="int")],
      tags=["tunnel", "daemon"], danger=True),
    X("ssh:exec-batch", "ssh", "批量执行命令",
      "for h in {hosts}; do echo \"=== $h ===\"; "
      "ssh -o BatchMode=yes -o ConnectTimeout=5 {user}@$h '{cmd}'; done",
      desc="hosts 用空格分隔；BatchMode 保证不会卡在密码提示。",
      params=[P("hosts", "主机列表", "10.0.0.11 10.0.0.12"),
              P("user", "用户", "root"),
              P("cmd", "远端命令", "uptime; df -h /")],
      tags=["batch"]),
    X("ssh:port-check", "ssh", "远端端口监听检查",
      "ssh -p {port} {user}@{host} \"ss -lntp | grep -E ':{rport}\\b' || echo '未监听'\"",
      desc="从远端视角确认服务在听哪个地址。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "SSH 端口", "22", type="int"),
              P("user", "用户", "root"),
              P("rport", "业务端口", "80", type="int")],
      tags=["diagnose"]),
    X("ssh:sshfs", "ssh", "sshfs 挂载远端目录",
      "mkdir -p {mnt}\n"
      "sshfs -p {port} -o reconnect,ServerAliveInterval=15,idmap=user "
      "{user}@{host}:{remote} {mnt}\nmount | grep {mnt}",
      desc="卸载 fusermount -u {mnt}（macOS 用 umount）。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("remote", "远端目录", "/var/log"),
              P("mnt", "本地挂载点", "/mnt/remote-logs")],
      tags=["mount"], danger=True),
    X("ssh:scp", "ssh", "scp 上传 / 下载",
      "scp -P {port} -r {src} {user}@{host}:{dst}",
      desc="本机 → 远端；方向反过来即下载。大文件用 rsync -P 更好。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("src", "源路径", "./dist"),
              P("dst", "目标路径", "/opt/app")],
      tags=["transfer"]),
    X("ssh:rsync", "ssh", "rsync 增量同步",
      "rsync -avz --progress -e 'ssh -p {port}' {src} {user}@{host}:{dst}",
      desc="加 --delete 做镜像同步（危险，先 --dry-run 看一遍）。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("src", "源目录", "./data/"),
              P("dst", "目标目录", "/opt/app/data/")],
      tags=["transfer", "sync"]),
    X("ssh:hardening", "ssh", "sshd 安全加固检查",
      "sudo sshd -T | grep -Ei '^(permitrootlogin|passwordauthentication|pubkeyauthentication|"
      "port|maxauthtries|x11forwarding|allowusers)'\nsudo sshd -t && echo 'config syntax ok'",
      desc="改完 sshd_config 先 sshd -t 校验，再 systemctl reload sshd，别直接重启。",
      tags=["hardening"]),
    X("ssh:known-hosts", "ssh", "清理冲突的主机指纹",
      "ssh-keygen -F {host}\nssh-keygen -R {host}\nssh -o StrictHostKeyChecking=accept-new -p {port} {user}@{host} true",
      desc="重装系统后常见 REMOTE HOST IDENTIFICATION HAS CHANGED。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root")],
      tags=["troubleshoot"], danger=True),
]

# ---------------------------------------------------------------- FTP / SFTP
FTP = [
    X("ftp:sftp-conn", "ftp", "SFTP 连接（走 SSH 通道）",
      "sftp -P {port} -i {key} {user}@{host}",
      desc="SFTP 复用 SSH 端口，无需额外服务。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("key", "私钥路径", "~/.ssh/id_ed25519")],
      tags=["sftp", "login"]),
    X("ftp:sftp-batch", "ftp", "SFTP 批量上传 / 下载",
      "cat > /tmp/sftp-batch.txt <<'EOF'\n"
      "-mkdir {remote_dir}\n"
      "put -r {local_path} {remote_dir}\n"
      "ls -l {remote_dir}\n"
      "EOF\n"
      "sftp -b /tmp/sftp-batch.txt -P {port} {user}@{host}",
      desc="-b 批处理模式不会进交互；下载把 put 换成 get。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("local_path", "本地路径", "./dist/"),
              P("remote_dir", "远端目录", "/var/www/app")],
      tags=["sftp", "transfer"]),
    X("ftp:lftp", "ftp", "lftp 登录（FTP / FTPS）",
      "lftp -u {user},{password} -p {port} {?tls}--ssl-force {/tls}{scheme}://{host} \\\n"
      "  -e 'set net:timeout 10; set ftp:ssl-protect-data true; ls; bye'",
      desc="lftp 支持镜像、断点续传与并行，比 ftp 命令稳。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "21", type="int"),
              P("user", "用户", "ftpuser"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("scheme", "协议", "ftp", type="choice", choices=["ftp", "ftps", "sftp"]),
              P("tls", "强制 TLS", "1", type="bool")],
      tags=["ftp", "login"]),
    X("ftp:lftp-mirror", "ftp", "lftp 镜像同步目录",
      "lftp -u {user},{password} -p {port} {host} -e \\\n"
      "  'mirror {?reverse}--reverse {/reverse}{?delete}--delete {/delete}"
      "--parallel=8 --verbose {remote} {local}; bye'",
      desc="--reverse 表示本地→远端；--delete 会删多出来的文件，先不加跑一遍。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "21", type="int"),
              P("user", "用户", "ftpuser"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("remote", "远端目录", "/upload"),
              P("local", "本地目录", "./backup"),
              P("reverse", "本地→远端", "", type="bool"),
              P("delete", "删除多余文件", "", type="bool")],
      tags=["ftp", "sync"], danger=True),
    X("ftp:curl", "ftp", "curl 上传 / 下载",
      "curl -T {local_file} -u {user}:{password} {?tls}--ssl-reqd {/tls}ftp://{host}:{port}/{remote_path}/\n"
      "curl -u {user}:{password} ftp://{host}:{port}/{remote_path}/ -l | head -30",
      desc="上传后立即列目录确认；SFTP 用 sftp:// 也可以走 curl。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "21", type="int"),
              P("user", "用户", "ftpuser"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("local_file", "本地文件", "./dist.tar.gz"),
              P("remote_path", "远端目录", "upload"),
              P("tls", "强制 TLS", "", type="bool")],
      tags=["ftp", "transfer"]),
    X("ftp:anon", "ftp", "匿名 FTP 探测",
      "curl -s --max-time 10 ftp://{host}:{port}/ -l | head -20\n"
      "nc -vz -w 3 {host} {port}",
      desc="快速判断是否开了匿名、端口是否可达。",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "21", type="int")],
      tags=["ftp", "probe"]),
    X("ftp:vsftpd-install", "ftp", "vsftpd 安装与基础配置",
      "sudo apt-get update && sudo apt-get install -y vsftpd\n"
      "sudo cp /etc/vsftpd.conf /etc/vsftpd.conf.bak\n"
      "sudo tee /etc/vsftpd.conf >/dev/null <<'EOF'\n"
      "listen=YES\nlisten_ipv6=NO\nanonymous_enable=NO\nlocal_enable=YES\nwrite_enable=YES\n"
      "local_umask=022\ndirmessage_enable=YES\nuse_localtime=YES\nxferlog_enable=YES\n"
      "connect_from_port_20=YES\nchroot_local_user=YES\nallow_writeable_chroot=YES\n"
      "pasv_enable=YES\npasv_min_port=40000\npasv_max_port=40100\nEOF\n"
      "sudo systemctl restart vsftpd && sudo systemctl status vsftpd --no-pager -l",
      desc="被动模式端口段要同步放行防火墙；写权限目录不能是 777。",
      params=[], tags=["server", "install"], danger=True),
    X("ftp:vsftpd-user", "ftp", "创建 FTP 专用账号",
      "sudo useradd -m -d {home} -s /usr/sbin/nologin {user}\n"
      "echo '{user}:{password}' | sudo chpasswd\n"
      "sudo mkdir -p {home}/upload && sudo chown -R {user}:{user} {home}\n"
      "sudo usermod -aG {user} {user}\nsudo tail -n 5 /etc/passwd",
      desc="nologin 只用于 FTP，避免变成可登录 shell 的账号。",
      params=[P("user", "用户名", "ftpuser"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("home", "家目录", "/srv/ftp/ftpuser")],
      tags=["server", "user"], danger=True),
    X("ftp:pure-ftpd", "ftp", "pure-ftpd 快速起服务",
      "sudo apt-get install -y pure-ftpd\n"
      "sudo pure-pw useradd {user} -u {uid} -g {gid} -d {home} -m <<< '{password}'\n"
      "sudo systemctl restart pure-ftpd && sudo ss -lntp | grep ':21 '",
      desc="pure-pw 虚拟用户不占系统账号，更适合多租户。",
      params=[P("user", "用户名", "ftpuser"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("home", "家目录", "/srv/ftp/ftpuser"),
              P("uid", "UID", "1001", type="int"),
              P("gid", "GID", "1001", type="int")],
      tags=["server"], danger=True),
    X("ftp:winscp-hint", "ftp", "Windows 端上传（PowerShell）",
      "$s = New-Object WinSCP.SessionOptions -Property @{\n"
      "  Protocol = [WinSCP.Protocol]::{proto}; HostName = '{host}'; PortNumber = {port};\n"
      "  UserName = '{user}'; Password = '{password}' }\n"
      "Write-Host '把上面的对象交给 WinSCP.Session 打开后 PutFiles/GetFiles'",
      desc="WinSCP .NET 程序集需先 Add-Type；纯命令行可用 scp.exe（Win10+ 自带）。",
      os="windows",
      params=[P("host", "主机", "10.0.0.10"),
              P("port", "端口", "22", type="int"),
              P("user", "用户", "root"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("proto", "协议", "Sftp", type="choice", choices=["Sftp", "Ftp", "FtpEx"])],
      tags=["windows"]),
]

# ---------------------------------------------------------------- SMB
SMB = [
    X("smb:list", "smb", "枚举共享（smbclient）",
      "smbclient -L //{host} -p {port} -U '{user}%{password}' -m SMB3",
      desc="列出共享名与注释；空密码就直接 -N。",
      params=[P("host", "主机", "10.0.0.20"),
              P("port", "端口", "445", type="int"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password")],
      tags=["enum"]),
    X("smb:ls", "smb", "进入共享并列目录",
      "smbclient //{host}/{share} -p {port} -U '{user}%{password}' -m SMB3 "
      "-c 'recurse ON; ls {path}; cd {path}; ls'",
      desc="recurse 打开后 ls 会递归，小心大目录刷屏。",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "share"),
              P("port", "端口", "445", type="int"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("path", "子路径", "\\")],
      tags=["browse"]),
    X("smb:get-put", "smb", "上传 / 下载文件",
      "smbclient //{host}/{share} -p {port} -U '{user}%{password}' -m SMB3 <<'EOF'\n"
      "lcd {local_dir}\nput {local_file}\nget {remote_file}\nls\nEOF",
      desc="heredoc 里先 lcd 再 put，避免落到根目录。",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "share"),
              P("port", "端口", "445", type="int"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("local_dir", "本地目录", "."),
              P("local_file", "上传文件", "report.txt"),
              P("remote_file", "下载文件", "backup.zip")],
      tags=["transfer"]),
    X("smb:mount", "smb", "Linux 挂载 CIFS",
      "sudo mkdir -p {mnt}\n"
      "sudo mount -t cifs //{host}/{share} {mnt} -o username={user},password={password},"
      "vers={vers},uid=$(id -u),gid=$(id -g),iocharset=utf8\n"
      "df -h {mnt} && ls {mnt} | head",
      desc="挂载参数写进 /etc/fstab 时密码改 credentials= 文件更安全。",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "share"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("mnt", "挂载点", "/mnt/smb"),
              P("vers", "SMB 版本", "3.0", type="choice",
                choices=["3.1.1", "3.0", "2.1", "1.0"])],
      tags=["mount"], danger=True),
    X("smb:fstab", "smb", "写入 fstab 开机自动挂载",
      "sudo cp /etc/fstab /etc/fstab.bak\n"
      "echo '//{host}/{share} {mnt} cifs credentials=/etc/smb-cred,vers={vers},uid=1000,gid=1000,nofail 0 0' "
      "| sudo tee -a /etc/fstab\n"
      "printf 'username={user}\\npassword={password}\\n' | sudo tee /etc/smb-cred >/dev/null\n"
      "sudo chmod 600 /etc/smb-cred\nsudo mount -a && df -h {mnt}",
      desc="nofail 避免共享不可达时开机卡住；凭据文件必须 600。",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "share"),
              P("mnt", "挂载点", "/mnt/smb"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password"),
              P("vers", "SMB 版本", "3.0", type="choice",
                choices=["3.1.1", "3.0", "2.1"])],
      tags=["mount", "fstab"], danger=True),
    X("smb:win-map", "smb", "Windows 映射网络驱动器",
      "net use {drive}: \\\\{host}\\{share} /user:{user} {password} /persistent:yes\n"
      "net use",
      desc="删除映射：net use {drive}: /delete；域账号写 DOMAIN\\user。",
      os="windows",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "share"),
              P("drive", "盘符", "Z"),
              P("user", "用户", "administrator"),
              P("password", "密码", "CHANGE_ME", type="password")],
      tags=["windows", "mount"]),
    X("smb:win-view", "smb", "Windows 枚举主机与共享",
      "net view \\\\{host}\nnet view /all\nGet-SmbMapping | Format-Table -AutoSize",
      desc="跨域访问失败先看 net use 里是否有旧凭据缓存。",
      os="windows",
      params=[P("host", "主机", "10.0.0.20")],
      tags=["windows", "enum"]),
    X("smb:status", "smb", "Samba 服务端状态与配置",
      "sudo systemctl status smbd --no-pager -l\n"
      "sudo testparm -s 2>/dev/null | head -60\n"
      "sudo smbstatus --shares 2>/dev/null | head -20",
      desc="testparm 校验配置；smbstatus 看当前连接与锁。",
      tags=["server"]),
    X("smb:share-add", "smb", "新增 Samba 共享",
      "sudo mkdir -p {path} && sudo chown -R {owner}:{group} {path}\n"
      "sudo tee -a /etc/samba/smb.conf >/dev/null <<'EOF'\n"
      "[{name}]\n   path = {path}\n   browseable = yes\n   read only = no\n"
      "   valid users = {owner}\n   create mask = 0664\n   directory mask = 0775\nEOF\n"
      "sudo testparm -s >/dev/null && sudo systemctl reload smbd && echo reloaded",
      desc="改配置后 reload 即可，不用 restart，现有连接不中断。",
      params=[P("name", "共享名", "data"),
              P("path", "共享路径", "/srv/samba/data"),
              P("owner", "属主", "samba"),
              P("group", "属组", "samba")],
      tags=["server"], danger=True),
    X("smb:smbpasswd", "smb", "设置 Samba 账号密码",
      "sudo smbpasswd -a {user}\nsudo smbpasswd -e {user}\nsudo pdbedit -L -v | head -20",
      desc="smbpasswd 需要交互输入两次；脚本里可用 --stdin 或 expect。",
      params=[P("user", "用户", "samba")],
      tags=["server", "user"], danger=True),
    X("smb:probe", "smb", "共享与协议探测",
      "nmap -p 139,445 --script smb-os-discovery,smb-enum-shares,smb2-security-mode {host}",
      desc="确认 SMB 版本、签名要求与匿名共享。",
      params=[P("host", "主机", "10.0.0.20")],
      tags=["probe"], danger=True),
    X("smb:smbclient-anon", "smb", "匿名访问测试",
      "smbclient -L //{host} -N -m SMB3\nsmbclient //{host}/{share} -N -m SMB3 -c 'ls'",
      desc="匿名可用说明共享权限配置过宽。",
      params=[P("host", "主机", "10.0.0.20"),
              P("share", "共享名", "public")],
      tags=["probe"]),
]

# ---------------------------------------------------------------- 文件与打包
FILE = [
    X("file:tar", "file", "打包 / 解包",
      "tar -czf {archive} -C {src_dir} {target}\n"
      "tar -tzf {archive} | head -20\nls -lh {archive}",
      desc="打包后立刻校验清单，避免路径多一层。",
      params=[P("src_dir", "父目录", "."),
              P("target", "打包目标", "app"),
              P("archive", "归档文件", "app-$(date +%Y%m%d).tar.gz")],
      tags=["tar"]),
    X("file:unpack", "file", "自动识别并解包",
      "f=$(ls -1 {file} 2>/dev/null || true); case \"$f\" in\n"
      "  *.tar.gz|*.tgz) tar -xzf \"$f\" ;;\n"
      "  *.tar.xz) tar -xJf \"$f\" ;;\n"
      "  *.tar) tar -xf \"$f\" ;;\n"
      "  *.zip) unzip -o \"$f\" ;;\n"
      "  *.7z) 7z x \"$f\" ;;\n"
      "  *) echo 'unsupported' ;;\nesac\nls -la",
      desc="按扩展名分派；7z 需要 p7zip-full。",
      params=[P("file", "文件", "app.tar.gz")],
      tags=["unpack"]),
    X("file:zip", "file", "zip 打包与查看",
      "zip -r -9 {archive}.zip {target}\nunzip -l {archive}.zip | head -20",
      desc="zip 保留跨平台可读性，Linux 服务端优先 tar.gz。",
      params=[P("target", "目标", "./dist"),
              P("archive", "归档名", "dist")],
      tags=["zip"]),
    X("file:hash", "file", "校验与比对哈希",
      "sha256sum {file}\nmd5sum {file}\nstat -c '%n %s bytes %y' {file}",
      desc="传输后两端各跑一次 sha256sum 对比即可。",
      params=[P("file", "文件", "app.tar.gz")],
      tags=["hash"]),
    X("file:du", "file", "目录占用排行",
      "du -xh --max-depth=1 {path} 2>/dev/null | sort -h | tail -15\ndf -h {path}",
      desc="找大文件：find {path} -xdev -type f -size +100M -exec ls -lh {} +",
      params=[P("path", "路径", "/var")],
      tags=["disk"]),
    X("file:find-big", "file", "找大文件 / 旧日志",
      "find {path} -xdev -type f -size +{size}M -printf '%s\\t%p\\n' 2>/dev/null "
      "| sort -nr | head -20 | awk '{{printf \"%.1fMB\\t%s\\n\", $1/1048576, $2}}'",
      desc="定位磁盘占用元凶；删之前先确认是不是在用文件。",
      params=[P("path", "路径", "/var"),
              P("size", "大于多少 MB", "100", type="int")],
      tags=["disk", "find"]),
    X("file:rotate-log", "file", "清空 / 压缩旧日志",
      "sudo find {path} -type f -name '*.log' -mtime +{days} -exec gzip -9 {} +\n"
      "sudo find {path} -type f -name '*.gz' -mtime +{keep} -delete\ndu -sh {path}",
      desc="用 gzip 而不是 rm，先留一份可回溯；truncate -s 0 可清空被占用的日志。",
      params=[P("path", "日志目录", "/var/log"),
              P("days", "多少天前压缩", "3", type="int"),
              P("keep", "压缩文件保留天数", "30", type="int")],
      tags=["log", "cleanup"], danger=True),
    X("file:rename", "file", "批量改名",
      "cd {dir}\n"
      "for f in *{pattern}*; do mv -- \"$f\" \"$(printf '%s' \"$f\" | sed 's/{pattern}/{replace}/g')\"; done\n"
      "ls -1 | head -20",
      desc="先 ls 预览，确认无误再执行 mv；sed 写法避免 bash 花括号展开的歧义。",
      params=[P("dir", "目录", "."),
              P("pattern", "查找文本", ".jpeg"),
              P("replace", "替换为", ".jpg")],
      tags=["rename"], danger=True),
    X("file:sync-local", "file", "本机两目录同步",
      "rsync -av --progress --delete {src}/ {dst}/",
      desc="--delete 让目标与源严格一致，先加 --dry-run 跑一次。",
      params=[P("src", "源目录", "/data/a"),
              P("dst", "目标目录", "/data/b")],
      tags=["sync"], danger=True),
]

# ---------------------------------------------------------------- 系统巡检
SYS = [
    X("sys:overview", "sys", "一键体检",
      "echo '--- uname ---'; uname -a\n"
      "echo '--- uptime ---'; uptime\n"
      "echo '--- memory ---'; free -h\n"
      "echo '--- disk ---'; df -hT -x tmpfs -x devtmpfs\n"
      "echo '--- top cpu ---'; ps -eo pid,ppid,pcpu,pmem,comm --sort=-pcpu | head -11",
      desc="登录后第一条指令，10 秒看清机器状态。",
      tags=["overview"]),
    X("sys:cpu", "sys", "CPU 负载与热点进程",
      "nproc; uptime; cat /proc/loadavg\n"
      "top -b -n1 -o %CPU | head -20",
      desc="load 长期高于核数说明排队严重。",
      tags=["cpu"]),
    X("sys:mem", "sys", "内存与 swap 明细",
      "free -h\n"
      "ps -eo pid,pmem,rss,comm --sort=-rss | head -15\n"
      "cat /proc/meminfo | grep -E 'MemTotal|MemAvailable|SwapTotal|SwapFree|Dirty'",
      desc="关注 MemAvailable 与脏页；OOM 记录看 dmesg -T | grep -i oom。",
      tags=["mem"]),
    X("sys:disk", "sys", "磁盘与 inode",
      "df -hT\ndf -i\nlsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,USED",
      desc="有空间但写不进文件，先看 inode 是否耗尽。",
      tags=["disk"]),
    X("sys:port", "sys", "端口监听与占用",
      "sudo ss -lntup\nsudo ss -s",
      desc="没有 ss 的老系统用 netstat -lntup。",
      tags=["port"]),
    X("sys:proc", "sys", "进程树与内存排行",
      "ps -eo pid,ppid,user,pcpu,pmem,etimes,args --sort=-pmem | head -20\n"
      "pstree -p | head -40",
      desc="etimes 是运行秒数，能看出是不是刚被重启过。",
      tags=["proc"]),
    X("sys:service", "sys", "systemd 服务异常清单",
      "systemctl --failed --no-pager\n"
      "systemctl list-units --type=service --state=running --no-pager | head -30",
      desc="--failed 只列失败的单元，排障第一步。",
      tags=["service"]),
    X("sys:service-op", "sys", "服务启停与自启",
      "sudo systemctl {action} {unit}\nsleep 1\nsystemctl is-active {unit}; systemctl is-enabled {unit}\n"
      "sudo journalctl -u {unit} -n 20 --no-pager",
      desc="restart 后立刻回看日志，避免「启动了但没起来」。",
      params=[P("unit", "服务名", "nginx"),
              P("action", "动作", "restart", type="choice",
                choices=["restart", "start", "stop", "enable --now", "disable"])],
      tags=["service"], danger=True),
    X("sys:time", "sys", "时间与时区同步",
      "timedatectl status\nchronyc tracking 2>/dev/null || ntpq -p 2>/dev/null || true\n"
      "date -Is",
      desc="时间漂移会导致 TLS 校验和日志对不上。",
      tags=["time"]),
    X("sys:user", "sys", "账号与提权面",
      "who; w; last -n 10\nsudo awk -F: '$3==0 {print $1}' /etc/passwd\n"
      "sudo awk -F: '$2==\"\" {print $1}' /etc/shadow 2>/dev/null\n"
      "sudo -l",
      desc="空口令账号与 sudo 权限是加固重点。",
      tags=["user", "audit"]),
    X("sys:cron", "sys", "定时任务巡检",
      "crontab -l 2>/dev/null; sudo ls -la /etc/cron.* 2>/dev/null\n"
      "systemctl list-timers --all --no-pager | head -15",
      desc="systemd timer 逐步取代 cron，两边都要看。",
      tags=["cron"]),
    X("sys:kernel", "sys", "内核与 OOM 记录",
      "uname -r\ndmesg -T --level=err,warn | tail -40\n"
      "sudo journalctl -k --since '24 hours ago' -p err --no-pager | tail -30",
      desc="dmesg 需要 root 或 kernel.dmesg_restrict=0。",
      tags=["kernel"]),
    X("sys:apt", "sys", "软件包与安全更新",
      "sudo apt-get update -qq && apt list --upgradable 2>/dev/null | head -20\n"
      "sudo unattended-upgrade --dry-run 2>/dev/null | tail -10",
      desc="Debian/Ubuntu 系；RHEL 系换成 dnf check-update。",
      tags=["package"], danger=True),
    X("sys:reboot-check", "sys", "重启前检查",
      "who; ss -lntup | wc -l; systemctl list-units --state=running --no-pager | wc -l\n"
      "ls /var/run/reboot-required 2>/dev/null && cat /var/run/reboot-required.pkgs 2>/dev/null",
      desc="确认没有活跃会话与关键服务再重启。",
      tags=["maintenance"]),
]

# ---------------------------------------------------------------- 日志
LOG = [
    X("log:journal-unit", "log", "服务日志（journalctl）",
      "sudo journalctl -u {unit} --since '{since}' -n {lines} --no-pager -o short-iso",
      desc="时间窗用 '2 hours ago' 这种自然语言。",
      params=[P("unit", "服务名", "nginx"),
              P("since", "起始时间", "1 hour ago"),
              P("lines", "最大行数", "200", type="int")],
      tags=["journal"]),
    X("log:journal-err", "log", "系统错误日志聚合",
      "sudo journalctl -p err..alert --since '{since}' --no-pager -o short-iso | tail -80",
      desc="优先级 err 及以上，快速定位故障时间点。",
      params=[P("since", "起始时间", "24 hours ago")],
      tags=["journal", "error"]),
    X("log:tail", "log", "跟踪日志文件",
      "sudo tail -n {lines} -F {file}",
      desc="-F 会在日志轮转后继续跟踪（比 -f 更适合 logrotate）。",
      params=[P("file", "日志文件", "/var/log/nginx/error.log"),
              P("lines", "行数", "200", type="int")],
      tags=["tail"]),
    X("log:grep", "log", "关键字检索（带上下文）",
      "sudo grep -n -C {ctx} -i -- '{pattern}' {file} | tail -60",
      desc="大文件先 grep -c 计数，再定位行号。",
      params=[P("file", "日志文件", "/var/log/nginx/error.log"),
              P("pattern", "关键字", "error"),
              P("ctx", "上下文行数", "3", type="int")],
      tags=["grep"]),
    X("log:nginx-top", "log", "Nginx 访问日志 TOP 统计",
      "sudo awk '{{print $1}}' {file} | sort | uniq -c | sort -nr | head -15\n"
      "echo '--- 状态码 ---'\nsudo awk '{{print $9}}' {file} | sort | uniq -c | sort -nr | head\n"
      "echo '--- 慢请求 ---'\nsudo awk '{{print $NF, $7}}' {file} | sort -nr | head -10",
      desc="默认 combined 格式：$1=IP、$9=状态码、$NF=耗时。",
      params=[P("file", "访问日志", "/var/log/nginx/access.log")],
      tags=["nginx"]),
    X("log:nginx-5xx", "log", "Nginx 5xx 与上游错误",
      "sudo awk '$9 ~ /^5/ {print}' {file} | tail -40\n"
      "echo '--- upstream ---'\nsudo grep -i 'upstream' {err} | tail -20",
      desc="5xx 多为上游超时或后端崩溃，配合 error.log 看。",
      params=[P("file", "访问日志", "/var/log/nginx/access.log"),
              P("err", "错误日志", "/var/log/nginx/error.log")],
      tags=["nginx", "error"]),
    X("log:docker-json", "log", "容器日志文件直读",
      "sudo ls -lh /var/lib/docker/containers/*/{name}-json.log | tail -5\n"
      "sudo journalctl -u docker --since '{since}' --no-pager | tail -40",
      desc="容器日志驱动为 json-file 时，宿主机上也能直接看。",
      params=[P("name", "容器 ID 前缀", "*"),
              P("since", "起始时间", "1 hour ago")],
      tags=["docker"]),
    X("log:logrotate", "log", "日志轮转配置校验",
      "sudo logrotate -d /etc/logrotate.conf 2>&1 | tail -30\n"
      "sudo cat /etc/logrotate.d/{name} 2>/dev/null",
      desc="-d 是 dry-run，只报告不执行。",
      params=[P("name", "配置名", "nginx")],
      tags=["logrotate"]),
]

# ---------------------------------------------------------------- 网络
NET = [
    X("net:ping", "net", "连通性与丢包",
      "ping -c {count} -W 2 {host}\nmtr -rwc {count} {host} 2>/dev/null || traceroute -n {host}",
      desc="mtr 没装就退回 traceroute；内网 ICMP 可能被禁，不能只靠 ping 判断。",
      params=[P("host", "目标", "10.0.0.10"),
              P("count", "次数", "5", type="int")],
      tags=["ping"]),
    X("net:port-probe", "net", "端口连通性探测",
      "nc -vz -w 3 {host} {port} 2>&1\n"
      "curl -sS -o /dev/null -w '%{http_code} %{time_total}s\\n' "
      "--max-time 5 http://{host}:{port}/ || true",
      desc="TCP 通但 HTTP 不通，通常是协议/防火墙应用层策略差异。",
      params=[P("host", "目标", "10.0.0.10"),
              P("port", "端口", "80", type="int")],
      tags=["port"]),
    X("net:tcpdump", "net", "抓包（限定主机与端口）",
      "sudo timeout {sec} tcpdump -ni {iface} -c {count} -vv 'host {host} and port {port}'",
      desc="容器/云主机网卡名常为 eth0；没装 tcpdump 先 apt install。",
      params=[P("iface", "网卡", "any"),
              P("host", "对端地址", "10.0.0.10"),
              P("port", "端口", "443", type="int"),
              P("count", "包数", "20", type="int"),
              P("sec", "超时秒数", "30", type="int")],
      tags=["capture"], danger=True),
    X("net:dns", "net", "DNS 解析排查",
      "cat /etc/resolv.conf\n"
      "getent hosts {domain}\ndig +short {domain} @{dns} 2>/dev/null || nslookup {domain} {dns}",
      desc="getent 走系统 NSS（含 /etc/hosts），dig 只看 DNS 服务器答案。",
      params=[P("domain", "域名", "example.com"),
              P("dns", "DNS 服务器", "8.8.8.8")],
      tags=["dns"]),
    X("net:route", "net", "路由表与默认网关",
      "ip -4 addr show\nip route show\nip route get {host}",
      desc="ip route get 直接给出走哪张网卡、哪个源地址。",
      params=[P("host", "目标地址", "8.8.8.8")],
      tags=["route"]),
    X("net:bandwidth", "net", "实时带宽",
      "command -v iftop >/dev/null && sudo timeout 10 iftop -t -n -N -i {iface} "
      "|| (command -v vnstat && vnstat -i {iface} -l)",
      desc="都没装时用 /proc/net/dev 采样两次数值差。",
      params=[P("iface", "网卡", "eth0")],
      tags=["bandwidth"]),
    X("net:firewall", "net", "防火墙规则快照",
      "sudo nft list ruleset 2>/dev/null | head -60\n"
      "sudo iptables -S 2>/dev/null | head -40\n"
      "sudo ufw status verbose 2>/dev/null || sudo firewall-cmd --list-all 2>/dev/null",
      desc="nft / iptables / ufw / firewalld 可能同时存在，以实际规则集为准。",
      tags=["firewall"]),
    X("net:proxy-env", "net", "代理环境与出口 IP",
      "env | grep -iE 'proxy|no_proxy'\n"
      "curl -s --max-time 8 https://api.ipify.org; echo\n"
      "curl -sx {proxy} --max-time 8 https://api.ipify.org; echo",
      desc="对比直连与代理出口，验证代理链路是否生效。",
      params=[P("proxy", "代理地址", "socks5h://127.0.0.1:1080")],
      tags=["proxy"]),
    X("net:curl-debug", "net", "curl 全链路诊断",
      "curl -v -o /dev/null --max-time 15 -w '\\ndns=%{time_namelookup} "
      "connect=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer} "
      "total=%{time_total} code=%{http_code}\\n' {url}",
      desc="哪一段耗时高就查对应环节：DNS / 握手 / 应用。"
           "curl -w 与 awk 的花括号在模板里写成 { ，输出时还原成单个 {。",
      params=[P("url", "URL", "https://example.com")],
      tags=["curl"]),
    X("net:mtu", "net", "MTU / 分片排查",
      "ping -M do -s {size} -c 3 {host}",
      desc="报「Frag needed」就往下调 size，找到可通的最大值再加 28。",
      params=[P("host", "目标", "10.0.0.10"),
              P("size", "负载字节", "1400", type="int")],
      tags=["mtu"]),
]

MIRROR_HOSTS = [
    "mirrors.tuna.tsinghua.edu.cn", "mirrors.aliyun.com",
    "mirrors.ustc.edu.cn", "repo.huaweicloud.com", "mirrors.cloud.tencent.com",
]


# ---------------------------------------------------------------- 软件源加速
MIRROR = [
    X("mir:apt-ubuntu", "mirror", "Ubuntu 换国内源（sources.list）",
      "sudo cp -a /etc/apt/sources.list /etc/apt/sources.list.bak-$(date +%F) 2>/dev/null || true\n"
      "sudo sed -i -E 's#https?://[a-z0-9.-]+/ubuntu#https://{mirror}/ubuntu#g' "
      "/etc/apt/sources.list\n"
      "grep -E '^(deb|URIs)' /etc/apt/sources.list | head -5\n"
      "sudo apt update",
      desc="把 archive/security 等地址整体换成选定镜像，先自动备份。",
      params=[P("mirror", "镜像站", "mirrors.tuna.tsinghua.edu.cn",
                "只写域名，不要带 https://", type="choice", choices=MIRROR_HOSTS)],
      tags=["apt", "ubuntu", "源"], danger=True),

    X("mir:apt-debian", "mirror", "Debian 换国内源（sources.list）",
      "sudo cp -a /etc/apt/sources.list /etc/apt/sources.list.bak-$(date +%F) 2>/dev/null || true\n"
      "sudo sed -i -E 's#https?://[a-z0-9.-]+/debian#https://{mirror}/debian#g' "
      "/etc/apt/sources.list\n"
      "sudo apt update",
      desc="Debian 11/12 通用，含 security 源。",
      params=[P("mirror", "镜像站", "mirrors.tuna.tsinghua.edu.cn",
                type="choice", choices=MIRROR_HOSTS)],
      tags=["apt", "debian", "源"], danger=True),

    X("mir:apt-deb822", "mirror", "Ubuntu 24.04+ 换源（.sources 新格式）",
      "sudo cp -a /etc/apt/sources.list.d /etc/apt/sources.list.d.bak-$(date +%F) 2>/dev/null || true\n"
      "sudo sed -i -E 's#https?://[a-z0-9.-]+/ubuntu#https://{mirror}/ubuntu#g' "
      "/etc/apt/sources.list.d/*.sources\n"
      "grep -h '^URIs' /etc/apt/sources.list.d/*.sources | head -5\n"
      "sudo apt update",
      desc="新版本 Ubuntu 用 deb822 格式，源在 /etc/apt/sources.list.d/*.sources。",
      params=[P("mirror", "镜像站", "mirrors.tuna.tsinghua.edu.cn",
                type="choice", choices=MIRROR_HOSTS)],
      tags=["apt", "deb822", "源"], danger=True),

    X("mir:yum", "mirror", "Rocky / Alma / CentOS 换源",
      "sudo cp -a /etc/yum.repos.d /etc/yum.repos.d.bak-$(date +%F) 2>/dev/null || true\n"
      "sudo sed -i -E "
      "'s#https?://[a-z0-9.-]*(rockylinux|almalinux|centos)\\.org#https://{mirror}#g' "
      "/etc/yum.repos.d/*.repo\n"
      "sudo dnf clean all && sudo dnf makecache",
      desc="替换 repo 文件里的镜像域名，先整目录备份。",
      params=[P("mirror", "镜像站", "mirrors.aliyun.com",
                type="choice", choices=MIRROR_HOSTS)],
      tags=["yum", "dnf", "fedora", "源"], danger=True),

    X("mir:pip", "mirror", "pip 换国内源",
      "mkdir -p ~/.pip\n"
      "printf '[global]\\nindex-url = https://{mirror}/pypi/web/simple\\n"
      "trusted-host = {mirror}\\n' > ~/.pip/pip.conf\n"
      "pip config list\n"
      "pip config get global.index-url",
      desc="写入 ~/.pip/pip.conf，仅影响当前用户。",
      params=[P("mirror", "镜像站", "mirrors.aliyun.com",
                type="choice",
                choices=["mirrors.aliyun.com", "pypi.tuna.tsinghua.edu.cn",
                         "mirrors.cloud.tencent.com", "repo.huaweicloud.com"])],
      tags=["pip", "python", "源"]),

    X("mir:npm", "mirror", "npm 换国内源",
      "npm config set registry https://registry.npmmirror.com\n"
      "npm config get registry",
      desc="切到 npmmirror（原淘宝源）。",
      tags=["npm", "node", "源"]),

    X("mir:docker", "mirror", "Docker 配置镜像加速",
      "sudo mkdir -p /etc/docker\n"
      "sudo tee /etc/docker/daemon.json >/dev/null <<'EOF'\n"
      "{\n"
      "  \"registry-mirrors\": [\n"
      "    \"https://docker.m.daocloud.io\",\n"
      "    \"https://dockerproxy.com\",\n"
      "    \"https://mirror.ccs.tencentyun.com\"\n"
      "  ]\n"
      "}\n"
      "EOF\n"
      "sudo systemctl daemon-reload && sudo systemctl restart docker\n"
      "docker info | grep -A3 'Registry Mirrors'",
      desc="写入 daemon.json 并重启 docker。已有配置请先备份。",
      tags=["docker", "加速"], danger=True),

    X("mir:backup-list", "mirror", "查看/恢复换源备份",
      "ls -1dt /etc/apt/sources.list.bak-* /etc/apt/sources.list.d.bak-* "
      "/etc/yum.repos.d.bak-* 2>/dev/null | head -10\n"
      "echo '--- 恢复示例（把时间戳换成上面列出的）---'\n"
      "echo 'sudo cp -a /etc/apt/sources.list.bak-YYYY-MM-DD /etc/apt/sources.list'",
      desc="列出现有备份，附恢复命令示例。",
      tags=["apt", "回滚"]),
]


# ---------------------------------------------------------------- 网络探测
PROBE = [
    X("prb:listen", "probe", "端口监听清单",
      "sudo ss -lntup 2>/dev/null || sudo netstat -lntup",
      desc="列出所有在监听的 TCP/UDP 端口及其进程。",
      tags=["ss", "netstat", "端口"]),

    X("prb:listen-port", "probe", "某个端口谁在监听",
      "sudo ss -lntup | grep -E ':{port}\\b' || echo '端口 {port} 当前没有监听'",
      desc="按端口号查占用进程。",
      params=[P("port", "端口", "8080", type="int")],
      tags=["ss", "端口"]),

    X("prb:conn", "probe", "当前连接（按状态统计）",
      "ss -tan state established | head -20\n"
      "echo '--- 状态汇总 ---'\n"
      "ss -tan | awk 'NR>1 {print $1}' | sort | uniq -c | sort -rn",
      desc="看已建立连接与各状态分布。",
      tags=["ss", "连接"]),

    X("prb:scan-local", "probe", "本机端口扫描",
      "if command -v nmap >/dev/null 2>&1; then\n"
      "  sudo nmap -sT -p- --min-rate 3000 -T4 127.0.0.1\n"
      "else\n"
      "  echo '[未装 nmap，退回列出监听端口]'\n"
      "  ss -lnt | awk 'NR>1 {print $4}' | sort -u\n"
      "fi",
      desc="有 nmap 做全端口扫描，没有就列出监听端口。",
      tags=["nmap", "扫描"]),

    X("prb:scan-host", "probe", "远程主机端口扫描",
      "command -v nmap >/dev/null 2>&1 || { echo '需要 nmap: apt install -y nmap'; exit 1; }\n"
      "sudo nmap -Pn -sT -sV --version-light -p {ports} {target}",
      desc="对目标做 TCP 连接扫描并识别服务版本。",
      params=[P("target", "目标地址", "192.168.1.1"),
              P("ports", "端口范围", "1-1000", "如 22,80,443 或 1-65535")],
      tags=["nmap", "扫描"], danger=True),

    X("prb:scan-lan", "probe", "内网存活主机扫描",
      "command -v nmap >/dev/null 2>&1 || { echo '需要 nmap: apt install -y nmap'; exit 1; }\n"
      "sudo nmap -sn {cidr}",
      desc="只探测存活，不扫端口，速度快。",
      params=[P("cidr", "网段", "192.168.1.0/24")],
      tags=["nmap", "存活"]),

    X("prb:scan-top", "probe", "目标常用端口快速探测",
      "for p in {ports}; do\n"
      "  (timeout 2 bash -c \"</dev/tcp/{target}/$p\") 2>/dev/null && echo \"open  $p\" "
      "|| echo \"close $p\"\n"
      "done",
      desc="不依赖 nmap，用 bash /dev/tcp 逐个试。",
      params=[P("target", "目标地址", "192.168.1.1"),
              P("ports", "端口列表", "22 80 443 3306 6379 8080", "空格分隔")],
      tags=["tcp", "探测"]),

    X("prb:trace-out", "probe", "去程路由追踪",
      "command -v mtr >/dev/null 2>&1 && mtr -rwzc 20 {target} "
      "|| traceroute -n -m 30 {target} 2>/dev/null "
      "|| tracepath -n {target}",
      desc="从本机出发到目标的路径与逐跳延迟。",
      params=[P("target", "目标地址", "1.1.1.1")],
      tags=["mtr", "traceroute", "去程"]),

    X("prb:trace-back", "probe", "回程路由追踪（从本机回连你）",
      "echo '需要你在本机的公网 IP，可先用「出口 IP 查询」拿到'\n"
      "command -v mtr >/dev/null 2>&1 && mtr -rwzc 20 {my_ip} "
      "|| traceroute -n -m 30 {my_ip} 2>/dev/null "
      "|| tracepath -n {my_ip}",
      desc="在目标机上反向追踪回你这边，配合去程看是否绕路。",
      params=[P("my_ip", "你的公网 IP", "",
                "必填。先用「出口 IP 查询」在你本地拿到", required=True)],
      tags=["mtr", "回程"], danger=False),

    X("prb:latency", "probe", "延迟与丢包测试",
      "ping -c {count} -W 2 -i 0.3 {target}\n"
      "echo '--- 汇总 ---'\n"
      "ping -c {count} -q {target} | tail -2",
      desc="指定次数 ping，看平均延迟与丢包率。",
      params=[P("target", "目标地址", "1.1.1.1"),
              P("count", "次数", "20", type="int")],
      tags=["ping", "延迟"]),

    X("prb:mtr", "probe", "逐跳延迟报告（mtr）",
      "command -v mtr >/dev/null 2>&1 || echo '需要安装: apt install -y mtr-tiny'\n"
      "sudo mtr -rwzc {count} {target}",
      desc="每跳的丢包与延迟，定位在哪一段劣化。",
      params=[P("target", "目标地址", "1.1.1.1"),
              P("count", "探测次数", "30", type="int")],
      tags=["mtr", "延迟"]),

    X("prb:ip-local", "probe", "出口 IP 与归属查询",
      "echo '--- ipinfo.io ---'\n"
      "curl -s --max-time 10 https://ipinfo.io/json || true\n"
      "echo\n"
      "echo '--- Cloudflare trace ---'\n"
      "curl -s --max-time 10 https://www.cloudflare.com/cdn-cgi/trace "
      "| grep -E '^(ip|loc|colo|warp)=' || true",
      desc="查本机对外的公网 IP、地区、机房与 WARP 状态。",
      tags=["ip", "归属", "出口"]),

    X("prb:ip-info", "probe", "查指定 IP 的归属",
      "curl -s --max-time 10 'https://ipinfo.io/{ip}/json' || true\n"
      "echo\n"
      "curl -s --max-time 10 'https://api.ip.sb/geoip/{ip}' || true",
      desc="两个数据源交叉看，含 ASN 与运营商。",
      params=[P("ip", "IP 地址", "8.8.8.8")],
      tags=["ip", "归属"]),

    X("prb:route-table", "probe", "路由与网卡一览",
      "ip -br a\n"
      "echo '--- 默认路由 ---'\n"
      "ip route show default\n"
      "echo '--- 到 1.1.1.1 走哪条 ---'\n"
      "ip route get 1.1.1.1",
      desc="网卡地址、默认网关、目标路由选路。",
      tags=["ip", "路由", "网卡"]),

    X("prb:dns", "probe", "DNS 解析检查",
      "echo '--- 系统解析器 ---'\n"
      "cat /etc/resolv.conf | grep -v '^#'\n"
      "echo '--- 解析结果 ---'\n"
      "dig +short {domain} 2>/dev/null || nslookup {domain}\n"
      "echo '--- 公共 DNS 对比 ---'\n"
      "dig +short @223.5.5.5 {domain} 2>/dev/null || true\n"
      "dig +short @8.8.8.8 {domain} 2>/dev/null || true",
      desc="看本机 DNS 配置，并与阿里/谷歌公共 DNS 结果对比。",
      params=[P("domain", "域名", "www.google.com")],
      tags=["dns", "解析"]),

    X("prb:all", "probe", "一键网络体检",
      "echo '=== 网卡 ==='; ip -br a\n"
      "echo '=== 默认路由 ==='; ip route show default\n"
      "echo '=== 出口 IP ==='; "
      "curl -s --max-time 8 https://www.cloudflare.com/cdn-cgi/trace "
      "| grep -E '^(ip|loc|colo)=' || echo 无法获取\n"
      "echo '=== 延迟 1.1.1.1 ==='; ping -c 5 -W 2 -q 1.1.1.1 | tail -2\n"
      "echo '=== 去程路由 ==='; "
      "mtr -rwzc 10 1.1.1.1 2>/dev/null || traceroute -n -m 10 1.1.1.1 2>/dev/null "
      "|| echo 未安装 mtr/traceroute\n"
      "echo '=== 监听端口 ==='; ss -lnt | head -10",
      desc="网卡、路由、出口 IP、延迟、去程、端口一次看完。",
      tags=["体检", "综合"]),
]


# ---------------------------------------------------------------- 解锁检测
NETFLIX_CHECK = (
    "code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "
    "-A 'Mozilla/5.0' https://www.netflix.com/title/81215567)\n"
    "case \"$code\" in\n"
    "  200) echo 'Netflix 自制剧: 可访问 —— 该地区大概率已解锁' ;;\n"
    "  404) echo 'Netflix 自制剧: 404 —— 该地区受限' ;;\n"
    "  *)   echo \"Netflix: HTTP $code —— 可能被中间设备或代理拦截\" ;;\n"
    "esac"
)

UNLOCK = [
    X("ulk:netflix", "unlock", "Netflix 解锁检测",
      "sudo true 2>/dev/null || true\n" + NETFLIX_CHECK,
      desc="用自制剧页面判断地区可用性，轻量、无需第三方脚本。",
      tags=["netflix", "流媒体", "解锁"]),

    X("ulk:disney", "unlock", "Disney+ 解锁检测",
      "code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "
      "-A 'Mozilla/5.0' https://www.disneyplus.com/)\n"
      "echo \"disneyplus.com: HTTP $code\"\n"
      "curl -s --max-time 12 -A 'Mozilla/5.0' -L https://www.disneyplus.com/ "
      "| grep -oE '\"(countryCode|region)\":\"[A-Z]{2}\"' | head -3",
      desc="看首页状态码与返回的地区代码。",
      tags=["disney", "流媒体", "解锁"]),

    X("ulk:youtube", "unlock", "YouTube Premium 地区",
      "echo '--- 地区代码 ---'\n"
      "curl -s --max-time 12 -A 'Mozilla/5.0' https://www.youtube.com/premium "
      "| grep -oE 'countryCode\":\"[A-Z]{2}\"' | head -2\n"
      "echo '--- 是否可订购 ---'\n"
      "curl -s -o /dev/null -w 'premium 页面: %{http_code}\\n' --max-time 12 "
      "-A 'Mozilla/5.0' https://www.youtube.com/premium",
      desc="返回地区代码，页面能开通常代表该区可订阅。",
      tags=["youtube", "流媒体", "解锁"]),

    X("ulk:stream-all", "unlock", "流媒体综合检测",
      "chk() { curl -s -o /dev/null -w \"$1: %{http_code}\\n\" --max-time 12 "
      "-A 'Mozilla/5.0' \"$2\"; }\n"
      "chk 'Netflix  ' https://www.netflix.com/title/81215567\n"
      "chk 'Disney+  ' https://www.disneyplus.com/\n"
      "chk 'Prime    ' https://www.primevideo.com/\n"
      "chk 'YouTube  ' https://www.youtube.com/premium\n"
      "chk 'HBO Max  ' https://www.max.com/\n"
      "chk 'Spotify  ' https://www.spotify.com/\n"
      "echo '--- 出口地区 ---'\n"
      "curl -s --max-time 10 https://www.cloudflare.com/cdn-cgi/trace "
      "| grep -E '^(ip|loc)='",
      desc="一次跑完常见平台状态码，200 通常代表可访问。",
      tags=["流媒体", "综合", "解锁"]),

    X("ulk:chatgpt", "unlock", "ChatGPT / OpenAI 解锁检测",
      "echo '--- Cloudflare trace（经 chat.openai.com）---'\n"
      "curl -s --max-time 12 https://chat.openai.com/cdn-cgi/trace "
      "| grep -E '^(ip|loc|colo)=' || echo '无法连接 chat.openai.com'\n"
      "echo '--- API 可达性 ---'\n"
      "curl -s -o /dev/null -w 'api.openai.com: %{http_code}\\n' --max-time 12 "
      "https://api.openai.com/compliance/cookie_requirements",
      desc="trace 能返回 loc 且 API 不是 403，通常代表可用。",
      tags=["chatgpt", "openai", "ai", "解锁"]),

    X("ulk:claude", "unlock", "Claude 解锁检测",
      "curl -s --max-time 12 https://claude.ai/cdn-cgi/trace "
      "| grep -E '^(ip|loc|colo)=' || echo '无法连接 claude.ai'\n"
      "curl -s -o /dev/null -w 'claude.ai: %{http_code}\\n' --max-time 12 "
      "-A 'Mozilla/5.0' https://claude.ai/",
      desc="返回地区代码代表网络可达，页面 403 多为地区限制。",
      tags=["claude", "anthropic", "ai", "解锁"]),

    X("ulk:gemini", "unlock", "Gemini 解锁检测",
      "curl -s -o /dev/null -w 'gemini.google.com: %{http_code}\\n' --max-time 12 "
      "-A 'Mozilla/5.0' https://gemini.google.com/app\n"
      "curl -s -o /dev/null -w 'aistudio.google.com: %{http_code}\\n' --max-time 12 "
      "-A 'Mozilla/5.0' https://aistudio.google.com/",
      desc="首页 200 且无重定向到 unsupported 通常可用。",
      tags=["gemini", "google", "ai", "解锁"]),

    X("ulk:ai-all", "unlock", "AI 服务综合检测",
      "chk() { curl -s -o /dev/null -w \"$1: %{http_code}\\n\" --max-time 12 "
      "-A 'Mozilla/5.0' \"$2\"; }\n"
      "chk 'ChatGPT   ' https://chat.openai.com/\n"
      "chk 'OpenAI API' https://api.openai.com/v1/models\n"
      "chk 'Claude    ' https://claude.ai/\n"
      "chk 'Gemini    ' https://gemini.google.com/app\n"
      "chk 'Copilot   ' https://copilot.microsoft.com/\n"
      "chk 'Perplexity' https://www.perplexity.ai/\n"
      "echo '--- 出口地区 ---'\n"
      "curl -s --max-time 10 https://www.cloudflare.com/cdn-cgi/trace "
      "| grep -E '^(ip|loc)='",
      desc="常见 AI 服务状态码 + 出口地区，判断是否被墙/限区。",
      tags=["ai", "综合", "解锁"]),

    X("ulk:region-script", "unlock", "完整地区检测脚本",
      "bash <(curl -sL https://Check.Place) -N",
      desc="社区常用的流媒体/AI 综合检测脚本，会联网下载并执行，"
           "结果最全但依赖第三方站点。",
      tags=["脚本", "综合"], danger=True,
      note="执行前可先访问该站点确认内容。"),
]


PRESETS = (
    SINGBOX + DOCKER + SSH + FTP + SMB + FILE + SYS + LOG + NET
    + MIRROR + PROBE + UNLOCK
)


# ---------------------------------------------------------------- 渲染
def render(preset: dict, values: dict | None = None, *, keep_missing=True) -> tuple[str, list[str]]:
    """把模板渲染成最终命令文本。

    只有**已声明**的参数名才会被替换，其余花括号原样保留 —— 这样
    curl -w '%{http_code}'、awk '{print $1}'、docker inspect -f '{{.Name}}'、
    Go 模板与 bash ${x} 都不会被误伤，模板里也无需额外转义。

    keep_missing=True 时未填值的已声明参数保留 `{name}` 原样，便于用户再编辑；
    False 时替换成空串。返回 (文本, 缺失参数名列表)。
    """
    values = {k: ("" if v is None else str(v)) for k, v in (values or {}).items()}
    declared = [p["name"] for p in preset.get("params") or []]
    missing: list[str] = []
    text = preset["cmd"]

    def cond(m: re.Match) -> str:
        flag = m.group(1)
        if flag not in declared:
            return m.group(0)          # 不是本指令的开关，原样保留
        on = values.get(flag, "")
        return m.group(2) if str(on).lower() in ("1", "true", "yes", "on") else ""

    text = _COND.sub(cond, text)

    def sub(m: re.Match) -> str:
        name = m.group(1)
        if name not in declared:
            return m.group(0)          # 不是本指令的参数（shell/awk/Go 语法），不动
        if name in values and values[name] != "":
            return values[name]
        missing.append(name)
        return m.group(0) if keep_missing else ""

    text = _PH.sub(sub, text)

    text = re.sub(r"\n{3,}", "\n\n", text).strip("\n")
    return text, sorted(set(missing))


def defaults(preset: dict) -> dict:
    return {p["name"]: p["default"] for p in preset["params"]}


def all_presets() -> list[dict]:
    return PRESETS


def index() -> dict:
    """按分组聚合，附带参数默认值，前端一次拉全。"""
    by_group: dict[str, list] = {g["id"]: [] for g in GROUPS}
    for p in PRESETS:
        by_group.setdefault(p["group"], []).append(p)
    groups = []
    for g in GROUPS:
        items = by_group.get(g["id"], [])
        groups.append({**g, "count": len(items), "items": items})
    return {"groups": groups, "total": len(PRESETS)}


def get(pid: str) -> dict | None:
    for p in PRESETS:
        if p["id"] == pid:
            return p
    return None


def search(q: str = "", group: str = "", os_name: str = "") -> list[dict]:
    q = (q or "").strip().lower()
    out = []
    for p in PRESETS:
        if group and p["group"] != group:
            continue
        if os_name and p["os"] not in (os_name, "any"):
            continue
        if q:
            hay = " ".join([p["title"], p["desc"], p["cmd"], " ".join(p["tags"]),
                            " ".join(x["label"] for x in p["params"])]).lower()
            if q not in hay:
                continue
        out.append(p)
    return out


# ---------------------------------------------------------------- 用户自定义指令
CUSTOM_GROUP = {"id": "mine", "name": "我的指令", "icon": "✎",
                "desc": "本账号自定义的快捷指令，只对自己可见"}

PARAM_TYPES = {"text", "int", "choice", "bool", "password"}
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def validate_custom(data: dict) -> dict:
    """校验并规范化用户提交的自定义指令。失败抛 ValueError（消息可直接展示）。"""
    title = (data.get("title") or "").strip()
    cmd = (data.get("cmd") or "").strip()
    if not title:
        raise ValueError("标题必填")
    if len(title) > 60:
        raise ValueError("标题最长 60 字")
    if not cmd:
        raise ValueError("命令内容必填")
    if len(cmd) > 8000:
        raise ValueError("命令过长（上限 8000 字符）")

    os_name = (data.get("os") or "linux").strip()
    if os_name not in ("linux", "windows", "any"):
        raise ValueError("平台只能是 linux / windows / any")

    params_in = data.get("params") or []
    if not isinstance(params_in, list):
        raise ValueError("参数必须是数组")
    if len(params_in) > 20:
        raise ValueError("参数最多 20 个")

    params: list[dict] = []
    seen = set()
    for raw in params_in:
        if not isinstance(raw, dict):
            raise ValueError("参数格式不正确")
        name = (raw.get("name") or "").strip()
        if not _NAME_RE.match(name):
            raise ValueError(f"参数名「{name}」不合法：需小写字母开头，只含小写字母/数字/下划线")
        if name in seen:
            raise ValueError(f"参数名「{name}」重复")
        seen.add(name)
        ptype = (raw.get("type") or "text").strip()
        if ptype not in PARAM_TYPES:
            raise ValueError(f"参数「{name}」类型不支持：{ptype}")
        default = raw.get("default", "")
        default = "" if default is None else str(default)
        choices = raw.get("choices") or []
        if not isinstance(choices, list):
            choices = []
        choices = [str(c) for c in choices if str(c).strip()][:40]
        if ptype == "choice":
            if not choices:
                raise ValueError(f"参数「{name}」是下拉类型，需要至少一个候选值")
            if default and default not in choices:
                raise ValueError(f"参数「{name}」的默认值不在候选值里")
        if ptype == "int" and default and not re.fullmatch(r"-?\d+", default):
            raise ValueError(f"参数「{name}」是数字类型，默认值必须是整数")
        params.append({
            "name": name,
            "label": (str(raw.get("label") or name).strip() or name)[:40],
            "default": default[:500],
            "help": str(raw.get("help") or "")[:200],
            "type": ptype,
            "choices": choices,
            "placeholder": str(raw.get("placeholder") or default)[:120],
            "secret": ptype == "password",
        })

    # 模板里引用了但没声明的参数，多半是写错了，提前拦住
    body = re.sub(r"\{\{[\s\S]*?\}\}", "", cmd)
    used = set(re.findall(r"\{\??([a-z][a-z0-9_]{0,31})\}", body))
    declared = {p["name"] for p in params}
    unknown = used - declared
    # 允许 shell/awk/curl 里常见的花括号，不做强校验
    IGNORE = {"print", "end", "http_code", "time_total", "time_namelookup",
              "time_connect", "time_appconnect", "time_starttransfer"}
    unknown -= IGNORE
    if unknown:
        raise ValueError("命令里用到但没声明的参数：" + "、".join(sorted(unknown)))

    # 形如 {Svc} / {bad-name} 的花括号不会被替换，是典型笔误。
    # 只挑「词形像参数名」的（纯字母数字下划线连字符），
    # 这样不会误伤 JSON {"a":1}、awk '{print $1}'、${VAR}、%{http_code}。
    wordy = re.findall(r"(?<![\$%{])\{([A-Za-z_][A-Za-z0-9_-]{0,31})\}", body)
    malformed = [t for t in wordy
                 if not re.fullmatch(r"[a-z][a-z0-9_]*", t) and t not in IGNORE]
    if malformed:
        raise ValueError(
            "这些花括号不是合法参数名：" + "、".join(sorted(set(malformed)))
            + "。参数名需小写字母开头，只含小写字母/数字/下划线")

    tags = data.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace("，", ",").split(",") if t.strip()]
    if not isinstance(tags, list):
        tags = []

    return {
        "title": title,
        "desc": (data.get("desc") or "").strip()[:200],
        "cmd": cmd,
        "os": os_name,
        "params": params,
        "tags": [str(t)[:20] for t in tags][:10],
        "danger": bool(data.get("danger")),
        "group": (data.get("group") or "custom").strip()[:24] or "custom",
        "note": (data.get("note") or "").strip()[:500],
    }


def merge_index(custom_items: list[dict]) -> dict:
    """把内置指令与当前用户的自定义指令合并成一份分组快照。"""
    groups = []
    for g in GROUPS:
        items = [p for p in PRESETS if p["group"] == g["id"]]
        groups.append({**g, "count": len(items), "items": items})
    custom_items = custom_items or []
    groups.append({**CUSTOM_GROUP, "count": len(custom_items),
                   "items": custom_items, "custom": True})
    total = len(PRESETS) + len(custom_items)
    return {"groups": groups, "total": total,
            "builtin_total": len(PRESETS), "custom_total": len(custom_items)}
