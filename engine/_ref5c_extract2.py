# -*- coding: utf-8 -*-
"""通用动作抽取器 v2 (修签名): python _ref5c_extract2.py <method> <target.py> <func>
规则: 目标文件里的函数名 = <func>(nav, 其余参数); executor 委托保持原签名 (self, ...)
"""
import io
import os
import re
import sys
import py_compile

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
P_NAV = os.path.join(ROOT, "nav", "executor.py")
ACT = os.path.join(ROOT, "nav", "actions")

method, target, func = sys.argv[1], sys.argv[2], sys.argv[3]
src = io.open(P_NAV, encoding="utf-8").read()
lines = src.splitlines(True)
consts = set(re.findall(r"^(_[A-Z0-9_]+)\s*=", src, re.M))

i0 = next(k for k, l in enumerate(lines) if l.strip().startswith("def " + method + "("))
j = i0 + 1
while j < len(lines) and not (lines[j].startswith("    def ") and j > i0 + 3):
    j += 1
body = "".join(lines[i0 + 1:j])
sig_line = lines[i0].strip()                      # def _x(self, now, dot, plat):
params = sig_line[sig_line.find("(") + 1:sig_line.rfind(")")]
params_nav = params.replace("self", "nav", 1)
call_args = ", ".join(p.split("=")[0].strip() for p in params.split(",") if p.strip())

ded = []
for ln in body.splitlines(True):
    ded.append(ln[4:] if ln.startswith("    ") else ln)
fn_body = "".join(ded).replace("self.", "nav.")
used = sorted(c for c in consts
              if re.search(r"(?<![A-Za-z0-9_])" + c + r"(?![A-Za-z0-9_])", fn_body))

header = ('# -*- coding: utf-8 -*-\n'
          f'"""{func}: 从 Navigator.{method} 机械搬出 (重构 Step 5c)\n\n'
          '语句逐字符等价, 只把 self. 换成 nav. 句柄; 生命周期独立成文件。\n"""\n'
          "from __future__ import annotations\n\nimport time\n\n"
          + (f"from nav.executor import {', '.join(used)}\n" if used else "")
          + "\n\n")
out_fn = header + f"def {func}({params_nav}):\n" + fn_body.rstrip() + "\n"

delegate = (f"    def {method}({params}):\n"
            f'        """{target[:-3]} 动作状态机 (Step 5c: 逻辑在 nav/actions/{target[:-3]}.{func})。"""\n'
            f"        from nav.actions.{target[:-3]} import {func}\n"
            f"        return {func}(self, {call_args.replace('self, ', '')})\n")

os.makedirs(ACT, exist_ok=True)
io.open(os.path.join(ACT, target), "w", encoding="utf-8", newline="\n").write(out_fn)
io.open(P_NAV, "w", encoding="utf-8", newline="\n").write(
    "".join(lines[:i0]) + delegate + "".join(lines[j:]))
for p in (os.path.join(ACT, target), P_NAV):
    py_compile.compile(p, doraise=True)
print(f"{method} 行数={j - i0} -> {target} ({len(out_fn.splitlines())} 行); 常量={used}")