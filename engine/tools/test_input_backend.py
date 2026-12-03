# -*- coding: utf-8 -*-
"""Interception 输入后端 回归测试 (core/input_interception.py)

本机没装内核驱动 -> 只能测"离线可验证"的部分, 但这些都是真会出事的点:

[1] 依赖缺失时不抛异常: available() 返回 (False, 人话原因), 且带下载链接
[2] 键名映射覆盖 config/keybinds.yaml 里用到的全部键
[3] input.backend=interception 但驱动缺失 -> make_input_backend 明确报错 (不能静默用 KMBox)
[4] input.backend=auto 且驱动缺失 -> 回退 KMBox, 并说明原因
[5] input.backend=kmbox -> 直接 KMBox (不尝试 Interception)
[6] 安装指引里必须有 install-interception.exe /install 和"重启"
[7] InterceptionInjector 在驱动缺失时构造即抛, 且异常文本是人话
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import yaml  # noqa: E402

from core import input_interception as II  # noqa: E402


def main():
    # [1]
    ok, detail = II.available()
    assert isinstance(ok, bool) and isinstance(detail, str) and detail
    if not ok:
        assert ("interception" in detail.lower()
                or "驱动" in detail or "pip" in detail), detail
    print(f"[1] available() 不抛异常 PASS (ok={ok}, {detail[:60]}...)")

    # [2] 键映射覆盖
    kb = yaml.safe_load(open("config/keybinds.yaml", encoding="utf-8"))
    names = list(kb.keys()) if isinstance(kb, dict) else [k for k, _ in kb]
    bad = [n for n in names if not II.keymap(n)]
    assert not bad, f"这些键没有映射: {bad}"
    # 键位**值** (LEFT_CTRL / NUM3 / Z ...) 也必须能映射
    vals = list(kb.values()) if isinstance(kb, dict) else [v for _k, v in kb]
    badv = [v for v in vals if not II.keymap(v)]
    assert not badv, f"这些键位值没有映射: {badv}"
    assert II.keymap("LEFT_CTRL") == "left_ctrl"
    assert II.keymap("NUM3") == "num_3"
    assert II.keymap("z") == "z"
    print(f"[2] 键名/键位值映射 PASS ({len(names)} 个动作 -> {vals})")

    # [3] backend=interception 且驱动缺失 -> 必须明确报错
    cfg = {"input": {"backend": "interception"}}
    if not ok:
        try:
            II.make_input_backend(cfg, None, verbose=False)
            raise AssertionError("驱动缺失时 backend=interception 竟然没报错")
        except RuntimeError as e:
            assert "Interception" in str(e) or "驱动" in str(e), e
            print(f"[3] 缺失即报错 PASS ({str(e)[:50]}...)")
    else:
        print("[3] SKIP (本机竟然装了 Interception)")

    # [4] auto -> 回退 kmbox (只验证选择逻辑, 不真连盒子)
    if not ok:
        import core.injector as inj
        called = {}

        class _Fake:
            def __init__(self, *a, **k):
                called["kmbox"] = True

        _orig = inj.Injector
        inj.Injector = _Fake
        try:
            obj, name, why = II.make_input_backend(
                {"input": {"backend": "auto"}}, None, verbose=False)
            assert name == "kmbox", name
            assert called.get("kmbox"), "没有真的回退到 KMBox"
            print(f"[4] auto 回退 PASS ({why[:40]}...)")
        finally:
            inj.Injector = _orig

    # [5] kmbox -> 不碰 interception
    import core.injector as inj
    _orig = inj.Injector
    hit = {}

    class _Fake2:
        def __init__(self, *a, **k):
            hit["ok"] = True

    inj.Injector = _Fake2
    try:
        obj, name, _why = II.make_input_backend(
            {"input": {"backend": "kmbox"}}, None, verbose=False)
        assert name == "kmbox" and hit.get("ok")
        print("[5] backend=kmbox 直连 PASS")
    finally:
        inj.Injector = _orig

    # [6] 安装指引
    guide = II.how_to_install()
    assert "install-interception.exe /install" in guide
    assert "重启" in guide
    assert II.DRIVER_URL in guide
    print("[6] 安装指引 PASS")

    # [7] 驱动缺失时构造即抛
    if not ok:
        try:
            II.InterceptionInjector(verbose=False)
            raise AssertionError("构造竟然没抛")
        except RuntimeError as e:
            assert "Interception" in str(e) or "驱动" in str(e), e
            print("[7] 构造即抛(人话) PASS")

    print("INTERCEPTION BACKEND TEST PASS")


if __name__ == "__main__":
    main()
