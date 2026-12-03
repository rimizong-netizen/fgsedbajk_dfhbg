# -*- coding: utf-8 -*-
"""UI 死按钮 / 死配置 / 死变量 审计 (静态 + 运行期清单)

跑法: python tools/audit_ui.py            # 静态检查
      python tools/audit_ui.py --dump      # 额外打印每个页面所有按钮/勾选清单

检查:
  [1] 回调指向不存在的方法 (lambda 里 self._xxx)
  [2] 控件没有 command (纯展示, 或忘了接)
  [3] cfg.get('sec') 用了 farm.yaml 里不存在的段 (死配置)
  [4] 变量只创建从不读取 (点了没反应的勾选/输入框)
  [5] farm.yaml 里的键在代码里没人读 (死配置项)

退出码 0 = 没有问题
"""
from __future__ import annotations

import ast
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")
sys.path.insert(0, ROOT)

problems, notes = [], []


def add(kind, where, msg):
    (problems if kind == "BUG" else notes).append((kind, where, msg))


def ui_files():
    for n in sorted(os.listdir(UI)):
        if n.endswith(".py"):
            yield os.path.join(UI, n)


def all_py_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in
                   ("eval", "logs", "frames", "dist", "build", ".venv",
                    "fj-research", "_removed_oldlib", "mob", "docs", "tools")]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(base, f)


def scan_defs():
    """全 ui/*.py: 方法名 + self 属性 (含 setattr 动态赋值)"""
    meth, attrs = set(), set()
    for p in ui_files():
        src = io.open(p, encoding="utf-8").read()
        try:
            tree = ast.parse(src)
        except SyntaxError as e:
            add("BUG", os.path.basename(p), f"语法错误: {e}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                meth.add(node.name)
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
                            and t.value.id == "self"):
                        attrs.add(t.attr)
            if isinstance(node, ast.AnnAssign):
                t = node.target
                if (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
                        and t.value.id == "self"):
                    attrs.add(t.attr)
        # setattr(self, "v_x", ...)
        for m in re.finditer(r"setattr\(\s*self\s*,\s*[\"']([\w]+)[\"']", src):
            attrs.add(m.group(1))
        # getattr(self, "v_x", ...) 也算"存在" (宽松: 避免误报)
        for m in re.finditer(r"getattr\(\s*self\s*,\s*[\"']([\w]+)[\"']", src):
            attrs.add(m.group(1))
    attrs |= {"root", "cfg", "session", "nb", "log", "feat_vars", "worker"}
    return meth, attrs


def check_callbacks(path, src, meth, attrs):
    name = os.path.basename(path)
    for m in re.finditer(r"command\s*=\s*(?:lambda[^,\n]*?)?(self\.[A-Za-z_]\w*)", src):
        tgt = m.group(1).split(".", 1)[1]
        line = src[:m.start()].count("\n") + 1
        if tgt not in meth and tgt not in attrs:
            add("BUG", f"{name}:{line}", f"回调 self.{tgt} 不存在")


def check_no_command(path, src):
    name = os.path.basename(path)
    for m in re.finditer(r"(PillButton|CheckSquare)\((.{0,400}?)\)\s*\n", src, re.S):
        body = m.group(2)
        line = src[:m.start()].count("\n") + 1
        if "command" in body:
            continue
        # CheckSquare 绑 BooleanVar 通常是"保存后生效", 允许; 但要列出来人工核
        kind = m.group(1)
        add("NOTE", f"{name}:{line}", f"{kind} 无 command (靠变量保存后生效?)")


_ALL_UI_SRC = None


def _all_ui_src():
    global _ALL_UI_SRC
    if _ALL_UI_SRC is None:
        _ALL_UI_SRC = "\n".join(io.open(p, encoding="utf-8").read() for p in ui_files())
    return _ALL_UI_SRC


def check_dead_var(path, src):
    """找出"控件绑的变量"从不被读取的情况 (点了没反应)

    只看**可交互控件** (CheckSquare / Entry / Scale / Spinbox) 绑定的变量:
      - 纯显示用的 label (textvariable 且一直 .set) 不算死控件
      - 判定标准: 该变量在整个 ui/ 里**没有任何 .get()** 被逻辑读走
    """
    name = os.path.basename(path)
    blob = _all_ui_src()
    created = {}
    for m in re.finditer(r"self\.(v_[A-Za-z_0-9]+)\s*=\s*tk\.(BooleanVar|StringVar|IntVar|DoubleVar)", src):
        created[m.group(1)] = src[:m.start()].count("\n") + 1
    for var, line in created.items():
        # 该变量是否作为"可交互控件"的绑定值出现 (位置参数或 textvariable=)
        interactive = re.search(
            r"(CheckSquare|Scale|Spinbox|Entry)\([^)]*self\.%s\b" % re.escape(var), src)
        if not interactive:
            continue          # 只是显示/上传参用, 跳过
        # "被读"的判定要宽松: 除了 .get(), 传给辅助函数也算读
        #   如 sx = _num(self.v_rt_sx, 1.0)  ->  算被读
        uses = 0
        for m in re.finditer(r"(?:self\.%s\b|getattr\(self,\s*[\"']%s[\"'])"
                             % (re.escape(var), re.escape(var)), blob):
            ctx = blob[max(0, m.start() - 60):m.end() + 40]
            if ".set(" in ctx.split("self." + var, 1)[-1][:20]:
                continue                      # 只被 set
            if "textvariable=self." + var in ctx:
                continue                      # 只做显示绑定
            if "= tk." in ctx and "Var(" in ctx:
                continue                      # 定义行
            if any(w + "(" in ctx for w in
                   ("CheckSquare", "Entry", "Scale", "Spinbox")):
                continue                      # 只是把变量绑给控件, 不算读
            uses += 1
        if uses == 0:
            add("BUG", f"{name}:{line}",
                f"{var} 绑在 {interactive.group(1)} 上但全程序都没读 (点了没反应)")


def check_dead_cfg(path, src, cfg_sections):
    name = os.path.basename(path)
    for m in re.finditer(r"(?:self\.)?cfg\.get\(\s*[\"']([a-z_0-9]+)[\"']", src):
        sec = m.group(1)
        line = src[:m.start()].count("\n") + 1
        if sec not in cfg_sections:
            add("BUG", f"{name}:{line}", f"cfg.get('{sec}') 但 farm.yaml 没有 [{sec}] 段")


def walk_cfg(d, prefix=""):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            key = f"{prefix}{k}"
            out[key] = v
            if isinstance(v, dict):
                out.update(walk_cfg(v, key + "."))
    return out


def check_unused_cfg_keys(cfg):
    """farm.yaml 里存在的键, 在代码里一次都没出现 -> 死配置"""
    blob = []
    for p in all_py_files():
        try:
            blob.append(io.open(p, encoding="utf-8").read())
        except Exception:  # noqa: BLE001
            pass
    text = "\n".join(blob)
    for key in walk_cfg(cfg):
        leaf = key.split(".")[-1]
        if len(leaf) < 3:
            continue
        if leaf in text:
            continue
        add("NOTE", "config/farm.yaml", f"配置项 {key} 在代码里没人读 (死配置?)")


def dump_runtime():
    """真跑一遍 UI, 打印每个按钮: 页面 / 文字 / 回调名 / 是否可用"""
    os.environ.setdefault("KINGSMAN_DRY", "1")
    os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
    import queue
    from ui.app import KingsmanUI
    app = KingsmanUI(queue.Queue())
    app.root.withdraw()
    app.root.update_idletasks()
    nb = app.nb
    from ui.widgets import CheckSquare, PillButton
    rows = []
    _n = len(nb.tabs())
    for i in range(_n):
        nb.select(i)             # 页面是懒建的: 必须切过去才会生成控件
        app.root.update()
        pname = nb.tab(i, "text")
        page = app.root.nametowidget(nb.tabs()[i])

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, PillButton):
                    cmd = getattr(c, "_cmd", None)
                    name = getattr(cmd, "__name__", "") or (
                        "<lambda>" if cmd is not None else "")
                    rows.append((pname, "PillButton:" + str(getattr(c, "_text", ""))[:24],
                                 name[:44],
                                 "on" if getattr(c, "_enabled", True) else "disabled"))
                elif isinstance(c, CheckSquare):
                    _lbl = ""
                    try:
                        _lbl = str(c._lb.cget("text"))
                    except Exception:  # noqa: BLE001
                        pass
                    rows.append((pname, "Check:" + _lbl[:26],
                                 "cmd" if getattr(c, "_cmd", None) else "var-only", "on"))
                else:
                    cls = c.winfo_class()
                    if cls in ("Button", "TButton", "Checkbutton", "TCheckbutton"):
                        try:
                            txt = str(c.cget("text") or "")
                        except Exception:  # noqa: BLE001
                            txt = ""
                        try:
                            cmd = str(c.cget("command") or "")
                        except Exception:  # noqa: BLE001
                            cmd = ""
                        rows.append((pname, txt[:26], cmd[:44] or "-", "-"))
                walk(c)
        walk(page)
    app.root.destroy()
    print(f"\n=== 运行期控件清单: {len(rows)} 个 ===")
    for pname, txt, cmd, state in rows:
        flag = "" if cmd or state == "disabled" else "  ← 无回调"
        print(f"  [{pname}] {txt:<28} cmd={cmd:<34} state={state}{flag}")
    return rows


def main():
    import yaml
    cfg = yaml.safe_load(io.open(os.path.join(ROOT, "config", "farm.yaml"),
                                 encoding="utf-8"))
    sections = set(cfg.keys())
    meth, attrs = scan_defs()
    for p in ui_files():
        src = io.open(p, encoding="utf-8").read()
        check_callbacks(p, src, meth, attrs)
        check_no_command(p, src)
        check_dead_var(p, src)
        check_dead_cfg(p, src, sections)
    check_unused_cfg_keys(cfg)

    print(f"=== UI 审计: {len(problems)} 个问题 / {len(notes)} 条提示 ===")
    for k, where, msg in problems:
        print(f"  [{k}] {where}: {msg}")
    for k, where, msg in notes:
        print(f"  [{k}] {where}: {msg}")
    if "--dump" in sys.argv:
        dump_runtime()
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())