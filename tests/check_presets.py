# -*- coding: utf-8 -*-
"""快捷指令库结构审计 + 渲染器自检。

    python tests/check_presets.py

渲染语义：只有**已声明**的参数名会被替换，其余花括号（curl -w 的 %{http_code}、
awk 的 {print}、Go 模板 {{.Name}}、PowerShell 的 ${{x}}）原样保留。
所以这里只检查「已声明参数是否都在模板里用到」和「用到了但没声明」。
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
VENDOR = os.path.join(ROOT, "vendor")
if os.path.isdir(VENDOR):
    sys.path.insert(0, VENDOR)

from sshpilot import presets  # noqa: E402

problems: list[str] = []


def fail(msg: str):
    problems.append(msg)


TOKEN = re.compile(r"\{\??([a-z][a-z0-9_]{0,31})\}")

ids = set()
for p in presets.PRESETS:
    if p["id"] in ids:
        fail(f"重复 id: {p['id']}")
    ids.add(p["id"])
    if p["group"] not in {g["id"] for g in presets.GROUPS}:
        fail(f"{p['id']}: 未知分组 {p['group']}")
    if p["os"] not in ("linux", "windows", "any"):
        fail(f"{p['id']}: 非法 os {p['os']}")
    if not p["cmd"].strip():
        fail(f"{p['id']}: 命令为空")

    declared = [x["name"] for x in p["params"]]
    if len(set(declared)) != len(declared):
        fail(f"{p['id']}: 参数名重复")

    # 模板里所有「看起来像参数」的 token
    body = re.sub(r"\{\{[\s\S]*?\}\}", "", p["cmd"])     # 去掉 Go / bash 双花括号
    tokens = set(TOKEN.findall(body))
    # 已声明但没用到
    for d in set(declared) - tokens:
        fail(f"{p['id']}: 参数 {d} 未在模板中使用")
    # 用到但没声明：排除已知的 shell / awk / curl 内部标记
    KNOWN_FOREIGN = {
        "print", "end", "http_code", "time_total", "time_namelookup", "time_connect",
        "time_appconnect", "time_starttransfer", "range", "json", "Names", "Status",
        "Ports", "Image", "CPUPerc", "MemUsage", "NetIO", "BlockIO", "ID", "Size",
        "Repository", "Tag", "Action", "Attributes", "Time", "Mounts", "Type",
        "Source", "Destination", "Networks", "IPAddress", "Name", "f", "opt",
    }
    for t in tokens - set(declared) - KNOWN_FOREIGN:
        fail(f"{p['id']}: 占位符 {{{t}}} 没有对应参数（若为 shell 语法请加进 KNOWN_FOREIGN）")

    # 条件块配对
    opens = re.findall(r"\{\?([a-z][a-z0-9_]{0,31})\}", p["cmd"])
    closes = re.findall(r"\{/([a-z][a-z0-9_]{0,31})\}", p["cmd"])
    if sorted(opens) != sorted(closes):
        fail(f"{p['id']}: 条件块开闭不匹配 {opens} vs {closes}")
    for o in opens:
        if o not in declared:
            fail(f"{p['id']}: 条件块 {o} 未声明为参数")

    for x in p["params"]:
        if x["type"] == "bool" and x["name"] not in opens:
            fail(f"{p['id']}: bool 参数 {x['name']} 未用作条件块")
        if x["type"] == "choice":
            if not x["choices"]:
                fail(f"{p['id']}: choice 参数 {x['name']} 没有候选值")
            elif x["default"] and x["default"] not in x["choices"]:
                fail(f"{p['id']}: choice 参数 {x['name']} 默认值不在候选内")
        if x["type"] == "int" and x["default"] and not str(x["default"]).isdigit():
            fail(f"{p['id']}: int 参数 {x['name']} 默认值非数字")

# 渲染：默认值全填 -> 不应残留任何已声明参数的占位符
for p in presets.PRESETS:
    out, missing = presets.render(p, presets.defaults(p), keep_missing=False)
    declared = {x["name"] for x in p["params"]}
    left = [t for t in TOKEN.findall(out) if t in declared]
    if left:
        fail(f"{p['id']}: 渲染后仍残留已声明占位符 {left}")
    # 必填参数本来就没有合理默认值（例如用户自己的公网 IP），允许为空
    required = {x["name"] for x in p["params"] if x.get("required")}
    if missing and (set(missing) - required):
        fail(f"{p['id']}: 默认值渲染报告缺失参数 {missing}")

# 条件块开/关两种状态都要能渲染，且开关真正生效
for p in presets.PRESETS:
    bools = [x["name"] for x in p["params"] if x["type"] == "bool"]
    on = {x["name"]: ("true" if x["type"] == "bool" else x["default"]) for x in p["params"]}
    off = {x["name"]: ("" if x["type"] == "bool" else x["default"]) for x in p["params"]}
    on_txt, _ = presets.render(p, on, keep_missing=False)
    off_txt, _ = presets.render(p, off, keep_missing=False)
    if bools and on_txt == off_txt:
        fail(f"{p['id']}: 勾选布尔开关后输出没有变化（{bools}）")

# 花括号原样保留
p = presets.get("net:curl-debug")
out, _ = presets.render(p, presets.defaults(p), keep_missing=False)
if "%{http_code}" not in out or "%{time_total}" not in out:
    fail("curl -w 的 %{...} 被误替换: " + out[:160])

p = presets.get("dk:inspect")
out, _ = presets.render(p, presets.defaults(p), keep_missing=False)
if "{{json" not in out or "{{end}}" not in out:
    fail("docker Go 模板 {{...}} 被误替换: " + out[:160])

p = presets.get("log:nginx-5xx")
out, _ = presets.render(p, presets.defaults(p), keep_missing=False)
if "{print}" not in out:
    fail("awk {print} 被误替换: " + out[:160])

sample = presets.X("_t", "net", "t", "awk '{print $1}' {f}", params=[presets.P("f", "f", "x")])
out, _ = presets.render(sample, {"f": "a.log"}, keep_missing=False)
if out != "awk '{print $1}' a.log":
    fail(f"awk 花括号渲染错误: {out!r}")

sample = presets.X("_t2", "net", "t", "echo {a} {b}", params=[presets.P("a", "a", "1")])
out, missing = presets.render(sample, {"a": "1", "b": "2"}, keep_missing=False)
if out != "echo 1 {b}" or missing:
    fail(f"未声明 token 应原样保留: {out!r} missing={missing}")

print(f"指令总数: {len(presets.PRESETS)}  分组: {len(presets.GROUPS)}")
for g in presets.index()["groups"]:
    print(f"  {g['icon']} {g['name']:<12} {g['count']:>3} 条")
if problems:
    print(f"\n发现 {len(problems)} 个问题:")
    for x in problems:
        print("  -", x)
    sys.exit(1)
print("\n全部检查通过 ✔")
