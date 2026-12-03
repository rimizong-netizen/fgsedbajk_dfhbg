# -*- coding: utf-8 -*-
"""回归: farm/loop.py 里 self._xxx(...) 调的每个方法必须真的存在

这条测试是为了抓 2026-11-17 那次崩溃:
    File "farm/loop.py", line 1047, in run
        self._mapid_start(frame)
    AttributeError: 'FarmLoop' object has no attribute '_mapid_start'
—— 调用点写了, 方法体没写进类。启动挂机 3 秒必崩。

做法: AST 静态分析, 不需要实例化 FarmLoop (它有采集卡/注入器依赖)。
      self.X(...) 里的 X 必须满足其一:
        1) 类里定义了 def X
        2) 类里 self.X = ... 赋过值 (可调用属性)
        3) 基类/模块级已知属性 (这里 FarmLoop 没有 mixin, 所以不做例外)
"""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

TARGETS = ("farm/loop.py",)


def analyse(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    cls = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "FarmLoop":
            cls = node
            break
    if cls is None:
        return None, None, None
    defined = set()
    assigned = set()
    for node in ast.walk(cls):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id == "self" and isinstance(node.ctx, ast.Store):
            assigned.add(node.attr)
    called = set()
    for node in ast.walk(cls):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == "self":
            called.add(node.func.attr)
    return defined, assigned, called


def main():
    bad_total = 0
    for rel in TARGETS:
        defined, assigned, called = analyse(rel)
        if defined is None:
            print(f"  [!] {rel}: 找不到 class FarmLoop")
            bad_total += 1
            continue
        # 只看私有方法调用 (公共属性往来自外部对象, 不查)
        calls = {c for c in called if c.startswith("_")}
        missing = sorted(calls - defined - assigned)
        print(f"  {rel}: 定义方法 {len(defined)}, 赋值属性 {len(assigned)}, "
              f"self._调用 {len(calls)}")
        if missing:
            bad_total += len(missing)
            for m in missing:
                print(f"    [缺] self.{m}(...)  —— 类里没有定义也没有赋值")
        else:
            print("    [OK] 没有悬空调用")
    print(f"\nLOOP SELF-CALL TEST {'PASS' if not bad_total else 'FAIL'}")
    return 0 if not bad_total else 1


if __name__ == "__main__":
    sys.exit(main())