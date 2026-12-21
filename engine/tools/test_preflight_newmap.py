# -*- coding: utf-8 -*-
"""预检：newmap 生效时不再误报 legacy route.file 不存在"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.runner import load_config, validate_config     # noqa: E402


def main():
    cfg = load_config("config/farm.yaml")
    probs = validate_config(cfg)
    hits = [p for p in probs if "[route.file]" in p]
    assert not hits, f"newmap 生效时仍误报 route.file: {hits}"
    print("[1] newmap 生效 -> 不检查 legacy route.file PASS")

    cfg.setdefault("route", {})["source"] = "legacy"
    cfg["route"]["file"] = "不存在的路线xyz"
    probs = validate_config(cfg)
    hits = [p for p in probs if "[route.file]" in p]
    assert hits, "legacy 缺失路线仍应报警"
    print("[2] legacy 缺失路线仍报警 PASS", hits[0])
    print("PREFLIGHT NEWMAP PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
