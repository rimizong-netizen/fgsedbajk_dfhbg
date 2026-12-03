"""device.yaml + device.local.yaml 深合并（仓库放示例值，本机真值放 local）"""
import os
import yaml


def load(path: str = "config/device.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        dev = yaml.safe_load(f) or {}
    local = os.path.join(os.path.dirname(path), "device.local.yaml")
    if os.path.exists(local):
        try:
            with open(local, encoding="utf-8") as lf:
                ov = yaml.safe_load(lf) or {}
            for sec, kv in (ov or {}).items():
                if isinstance(kv, dict) and isinstance(dev.get(sec), dict):
                    dev[sec].update(kv)
                else:
                    dev[sec] = kv
        except Exception as e:
            print(f"[devcfg] device.local.yaml 读取失败(忽略): {e!r}")
    return dev
