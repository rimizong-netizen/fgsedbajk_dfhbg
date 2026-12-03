# -*- coding: utf-8 -*-
"""P1-8 回归：配置原子写 + 安全读

[1] load_yaml_safe: 缺失/空/坏 YAML 都返回 (None, 原因), 不抛
[2] dump_yaml_atomic: 正常写 + 不留 .tmp + 内容可解析
[3] dump 失败时原文件**保持不变**（不留半截配置）
[4] farm.runner.load_config: 坏文件抛带原因的异常（不再静默 None）
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import yaml  # noqa: E402

from core.configio import dump_yaml_atomic, load_yaml_safe  # noqa: E402


def _tmpdir():
    return tempfile.mkdtemp(prefix="cfgtest_")


def test_load_safe():
    d = _tmpdir()
    p = os.path.join(d, "x.yaml")
    data, err = load_yaml_safe(p)
    assert data is None and "找不到" in err, (data, err)
    open(p, "w", encoding="utf-8").write("")
    data, err = load_yaml_safe(p)
    assert data is None and "空" in err, (data, err)
    open(p, "w", encoding="utf-8").write("a: [1, 2\nb: :\n")
    data, err = load_yaml_safe(p)
    assert data is None and "YAML" in err, (data, err)
    print("[1] load_yaml_safe 缺失/空/坏都给出原因 PASS")


def test_atomic_ok():
    d = _tmpdir()
    p = os.path.join(d, "cfg.yaml")
    dump_yaml_atomic(p, {"a": 1, "b": [1, 2]})
    assert os.path.isfile(p)
    assert yaml.safe_load(open(p, encoding="utf-8")) == {"a": 1, "b": [1, 2]}
    left = [f for f in os.listdir(d) if f.startswith(".tmp_cfg_")]
    assert not left, f"残留临时文件: {left}"
    print("[2] 原子写正常 + 无残留 PASS")


def test_atomic_failure_keeps_old():
    d = _tmpdir()
    p = os.path.join(d, "cfg.yaml")
    dump_yaml_atomic(p, {"keep": True})
    before = open(p, encoding="utf-8").read()

    class BadYaml:
        def dump(self, data, f):
            f.write("半截")          # 写一点然后炸
            raise RuntimeError("boom")

    try:
        dump_yaml_atomic(p, {"a": 1}, BadYaml())
        raise AssertionError("应该抛异常")
    except RuntimeError:
        pass
    after = open(p, encoding="utf-8").read()
    assert after == before, "dump 失败时原配置被改坏了"
    left = [f for f in os.listdir(d) if f.startswith(".tmp_cfg_")]
    assert not left, f"失败后残留临时文件: {left}"
    print("[3] dump 失败原文件不变 + 清理临时文件 PASS")


def test_runner_load_config_error():
    from farm.runner import load_config
    d = _tmpdir()
    p = os.path.join(d, "bad.yaml")
    open(p, "w", encoding="utf-8").write("a: [1, 2\nb: :\n")
    try:
        load_config(p)
        raise AssertionError("坏配置应该抛异常")
    except RuntimeError as e:
        assert "YAML" in str(e), e
    print("[4] runner.load_config 坏文件明确报错 PASS")


if __name__ == "__main__":
    test_load_safe()
    test_atomic_ok()
    test_atomic_failure_keeps_old()
    test_runner_load_config_error()
    print("CONFIG IO TEST PASS")
