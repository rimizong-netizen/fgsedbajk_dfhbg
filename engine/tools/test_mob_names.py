# -*- coding: utf-8 -*-
"""回归: 怪目录命名/预览 的三条约束 (用户 2026-11-22 报的问题)

1) 名字 -> 编号 能查 ("木妖" -> 0130100)
2) 清单落盘规范成**目录名**(带名字), 不允许只剩编号
3) dir_match 支持纯名字反查 (<编号>_<名字>)
4) 顶部那个「✂ 框选加模板」按钮已删除 (行内 ✂ 保留)
"""
import io
import os
import sys

os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


print("=== 1) 名字 -> 编号 ===")
from vision.mapmobs import mob_id_by_name   # noqa: E402

for name, want in (("木妖", "0130100"), ("蓝蜗牛", "0100101"),
                   ("野猪", "2230102")):
    got = mob_id_by_name(name)
    chk(got == want, f"{name} -> {got} (期望 {want})")
chk(mob_id_by_name("根本没有这个怪") == "", "查不到时返回空串")

print("=== 2) dir_match 支持纯名字 ===")
from vision.mimi_mob import MimiMobDetector as M   # noqa: E402

chk(M.dir_match("木妖", "0130100_木妖"), "dir_match(木妖, 0130100_木妖)")
chk(M.dir_match("蓝蜗牛", "0100101_蓝蜗牛"), "dir_match(蓝蜗牛, 0100101_蓝蜗牛)")
chk(M.dir_match("0130100", "0130100_木妖"), "dir_match(编号, 目录)")
chk(not M.dir_match("木妖", "0100101_蓝蜗牛"), "不串味")

print("=== 3) 清单落盘规范成目录名 ===")
from vision import moblib                          # noqa: E402

lib = moblib.lib_dir({})
print(f"  库: {lib}")
dirs = [d for d in os.listdir(lib)
        if os.path.isdir(os.path.join(lib, d)) and not d.startswith("_")]
print(f"  现有目录: {dirs}")
_old = moblib.get_selection(lib)
try:
    # 混着写: 纯编号 / 纯名字 / 完整目录名
    moblib.set_selection(lib, ["0130100", "木妖", "0100101_蓝蜗牛"])
    sel = moblib.get_selection(lib)
    print(f"  规范化后: {sel}")
    chk(all("_" in str(s) for s in sel) or not dirs,
        f"每条都带名字/编号: {sel}")
    chk(len(sel) == len({str(s).split('_')[0] for s in sel}),
        "没有重复编号")
finally:
    moblib.set_selection(lib, _old)

print("=== 4) 顶部 ✂ 按钮已删, 行内 ✂ 保留 ===")
pm = io.open(os.path.join(ROOT, "ui", "pages_mob.py"), encoding="utf-8").read()
chk("框选加模板" not in pm, "pages_mob.py 里没有「框选加模板」按钮")
pg = io.open(os.path.join(ROOT, "ui", "pages.py"), encoding="utf-8").read()
chk('text="✂"' in pg, "清单每行仍有 ✂")

print(f"\nMOB NAMES/UX TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)