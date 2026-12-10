# -*- coding: utf-8 -*-
"""作用域感知的"未定义名字"静态检查 (只读, 用于验证机械搬移后没有漏导入)

对每个文件: 收集模块级定义/导入 + 每个函数的参数与局部赋值 + 内建名,
然后报告每个函数体里"既非局部、也非模块级、也非内建"的名字。
"""
import ast
import builtins
import io
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
FILES = [
    "nav/plan.py", "nav/penalties.py", "nav/intent.py", "nav/executor.py",
    "nav/actions/walk.py", "nav/actions/jump.py", "nav/actions/drop.py",
    "nav/actions/climb.py", "nav/actions/edge.py", "nav/actions/portal.py",
    "nav/actions/teleport.py",
    "farm/potion.py", "farm/input_guard.py", "farm/dot_track.py", "farm/reconnect.py",
    "combat/hold_policy.py", "combat/turn_context.py", "combat/intent.py",
    "core/action.py", "farm/loop.py", "combat/controller.py",
]
BI = set(dir(builtins)) | {"__name__", "__file__", "__doc__", "self", "nav"}

problems = []
for rel in FILES:
    p = os.path.join(ROOT, rel.replace("/", os.sep))
    if not os.path.exists(p):
        problems.append((rel, ["<文件缺失>"]))
        continue
    try:
        tree = ast.parse(io.open(p, encoding="utf-8").read())
    except SyntaxError as e:
        problems.append((rel, [f"<语法错误 {e.lineno}: {e.msg}>"]))
        continue
    top = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                top.add((a.asname or a.name).split(".")[0])
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    top.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            top.add(node.target.id)
    bad = {}
    for fn in [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        local = {a.arg for a in fn.args.args}
        local |= {a.arg for a in getattr(fn.args, "kwonlyargs", [])}
        if fn.args.vararg:
            local.add(fn.args.vararg.arg)
        if fn.args.kwarg:
            local.add(fn.args.kwarg.arg)
        for node in ast.walk(fn):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                local.add(node.id)
        local |= {"__class__"}
        for node in ast.walk(fn):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                n = node.id
                if n not in local and n not in top and n not in BI:
                    bad.setdefault(fn.name, set()).add(n)
    if bad:
        problems.append((rel, {k: sorted(v) for k, v in bad.items()}))

if not problems:
    print("全部文件: 无未定义名字")
for rel, info in problems:
    print("\n==", rel)
    print("  ", info)