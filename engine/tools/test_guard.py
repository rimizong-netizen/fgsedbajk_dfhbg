# -*- coding: utf-8 -*-
"""tools/_guard.py 用户数据快照守卫 的安全测试

事故背景 (两条都真出过):
  A) 测试中途失败 -> 收尾没跑 -> 用户文件被留成测试数据 (farm.yaml/route)。
  B) 守卫自己上一版删了用户 37 个路线文件: 快照 copytree 中途失败被 except:pass
     静默吞掉 -> 快照残缺; 还原时 rmtree(现场) 后拷回残缺内容 -> 数据没了。

本测试只在**临时沙箱目录**里跑, 不碰真实项目数据。
用法: python tools/test_guard.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import _guard as G  # noqa: E402


def _mk_scene(root):
    """造一份"用户数据" (config + routes + 门禁模板 + 角色模板)"""
    os.makedirs(os.path.join(root, "config"))
    with open(os.path.join(root, "config", "farm.yaml"), "w", encoding="utf-8") as f:
        f.write("route:\n  file: 猪的海岸\n")
    os.makedirs(os.path.join(root, "routes"))
    for n in ("甲.json", "乙.json"):
        with open(os.path.join(root, "routes", n), "w", encoding="utf-8") as f:
            f.write('{"平台": 9}')
    os.makedirs(os.path.join(root, "vision", "templates", "player"))


def _scene_files(root):
    got = set()
    for base, _d, files in os.walk(root):
        for fn in files:
            got.add(os.path.relpath(os.path.join(base, fn), root))
    return got


def _reset():
    """清掉守卫状态 (测试用例之间隔离; 快照里没东西时 restore 也会自己跳过)"""
    if G._snap:
        shutil.rmtree(G._snap, ignore_errors=True)
    G._snap = None
    G._root = "."


def test_roundtrip():
    """正常路径: 快照 -> 现场被改/删/新增 -> 还原 -> 完全回到快照状态"""
    _reset()
    root = tempfile.mkdtemp(prefix="guard_rt_")
    _mk_scene(root)
    before = _scene_files(root)
    G.install(root)
    with open(os.path.join(root, "routes", "甲.json"), "w", encoding="utf-8") as f:
        f.write("测试污染")
    os.remove(os.path.join(root, "routes", "乙.json"))
    with open(os.path.join(root, "routes", "新文件.json"), "w", encoding="utf-8") as f:
        f.write("x")
    G.restore()
    after = _scene_files(root)
    assert after == before, f"还原不干净: 多={after - before} 少={before - after}"
    with open(os.path.join(root, "routes", "甲.json"), encoding="utf-8") as f:
        assert f.read() == '{"平台": 9}', "甲.json 没还原"
    shutil.rmtree(root, ignore_errors=True)
    print("[1] 快照->污染->还原 完全一致 PASS")


def test_incomplete_snapshot_disables_guard():
    """事故 B 的前半: 快照拷到一半 -> 守卫必须**作废**, 绝不注册还原"""
    _reset()
    root = tempfile.mkdtemp(prefix="guard_part_")
    _mk_scene(root)
    real_copytree = shutil.copytree

    def _half(src, dst, *a, **kw):
        real_copytree(src, dst, *a, **kw)
        # 模拟"拷完一部分就失败": 把快照里的 routes 挖掉一半
        p = os.path.join(dst, "甲.json")
        if os.path.isfile(p):
            os.remove(p)
        raise IOError("模拟快照中途失败")

    shutil.copytree = _half
    try:
        G.install(root)
    finally:
        shutil.copytree = real_copytree
    assert G._snap is None, "残缺快照必须作废 (否则还原时会覆盖现场)"
    shutil.rmtree(root, ignore_errors=True)
    print("[2] 快照不完整 -> 守卫作废(不还原) PASS")


def test_failed_restore_keeps_scene():
    """事故 B 的后半: 还原时拷贝失败 -> **现场必须原样保留** (这是吃过亏的那条)"""
    _reset()
    root = tempfile.mkdtemp(prefix="guard_keeps_")
    _mk_scene(root)
    before = _scene_files(root)
    G.install(root)
    real_copytree = shutil.copytree

    def _boom(*a, **kw):
        raise IOError("模拟还原拷贝失败")

    shutil.copytree = _boom
    try:
        G.restore()
    finally:
        shutil.copytree = real_copytree
    after = _scene_files(root)
    assert after == before, f"还原失败却动了现场: 多={after - before} 少={before - after}"
    with open(os.path.join(root, "routes", "甲.json"), encoding="utf-8") as f:
        assert f.read() == '{"平台": 9}', "现场文件被破坏"
    shutil.rmtree(root, ignore_errors=True)
    print("[3] 还原拷贝失败 -> 现场原样保留 PASS")


def test_register_only_when_reliable():
    """守卫不可靠时不该挂 atexit (否则进程退出又来一次破坏性还原)"""
    _reset()
    root = tempfile.mkdtemp(prefix="guard_atexit_")
    _mk_scene(root)
    real_copytree = shutil.copytree

    def _boom(*a, **kw):
        raise IOError("x")

    shutil.copytree = _boom
    try:
        G.install(root)
    finally:
        shutil.copytree = real_copytree
    assert G._snap is None, "作废时不应保留快照"
    # 作废后即使再调 restore 也必须是 no-op
    before = _scene_files(root)
    G.restore()
    assert _scene_files(root) == before, "作废后的 restore 不该碰现场"
    shutil.rmtree(root, ignore_errors=True)
    print("[4] 作废后 restore 为空操作 PASS")
    _reset()


if __name__ == "__main__":
    test_roundtrip()
    test_incomplete_snapshot_disables_guard()
    test_failed_restore_keeps_scene()
    test_register_only_when_reliable()
    atexit.unregister(G.restore)     # 测试结束不给主套件留钩子
    print("GUARD TEST PASS")
