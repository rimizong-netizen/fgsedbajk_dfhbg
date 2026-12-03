# -*- coding: utf-8 -*-
"""暂停来源登记 (core/pause.py) 离线测试 — 对齐 KING pause(holder)/resume(holder)"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.pause import PauseHolders  # noqa: E402


def test_basic():
    h = PauseHolders()
    assert h.is_paused() is False
    h.pause("gate")
    assert h.is_paused() and h.active() == ["gate"]
    assert h.held("gate") is True
    # 只有同来源能恢复
    assert h.resume("other") is False
    assert h.is_paused() is True
    assert h.resume("gate") is True
    assert h.is_paused() is False
    print("[1] 登记/同来源恢复 PASS")


def test_multi_source_no_clobber():
    """A 暂停后 B 又暂停, B 恢复不能把 A 的暂停一起解掉 (bool 版的老 bug)"""
    h = PauseHolders()
    h.pause("gate")
    h.pause("both_sides")
    assert h.active() == ["both_sides", "gate"], h.active()
    h.resume("both_sides")
    assert h.active() == ["gate"], h.active()
    assert h.is_paused() is True          # gate 仍然生效
    h.resume("gate")
    assert h.is_paused() is False
    print("[2] 多来源互不覆盖 PASS")


def test_ttl():
    h = PauseHolders()
    h.pause("temp", 0.05)
    assert h.is_paused() is True
    h.pause("temp", 0.05)                 # 刷新 TTL
    time.sleep(0.02)
    assert h.is_paused() is True          # 刷新后仍在
    time.sleep(0.06)
    assert h.is_paused() is False, h.active()   # 自动过期
    print("[3] TTL 刷新/过期 PASS")


def test_text():
    h = PauseHolders()
    assert h.text() == "-"
    h.pause("gate")
    h.pause("both_sides")
    assert h.text() == "both_sides,gate", h.text()
    print("[4] text PASS")


if __name__ == "__main__":
    test_basic()
    test_multi_source_no_clobber()
    test_ttl()
    test_text()
    print("PAUSE TEST PASS")
