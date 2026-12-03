# -*- coding: utf-8 -*-
"""配置读写工具：**原子落盘** + 安全读取（2026-10-24 审查修 P1-8）

背景：`ui/params.py` / `farm/runner.py` 都是 `open("w")` 直接覆盖 farm.yaml
（先截断再 dump）。dump 抛异常、进程被杀、或两个写者（UI 保存 + 后台 mapid 回写）
撞在一起时，会留下**半截/空配置**；读侧再遇到坏 YAML 只 catch ValueError ->
保存/启动静默失败（windowed exe 连控制台都没有）。

这里统一：
  · `dump_yaml_atomic(path, data, yaml_obj)` —— 写同目录临时文件 + fsync + os.replace
  · `load_yaml_safe(path, default=None)` —— 坏 YAML 返回 (None, 错误信息) 而不是抛
"""
from __future__ import annotations

import os
import tempfile
import threading

import yaml

_WRITE_LOCK = threading.Lock()


def dump_yaml_atomic(path: str, data, yaml_obj=None) -> str:
    """把 data 原子写到 path（先 .tmp 再 os.replace），返回最终路径。

    yaml_obj = ruamel.yaml.YAML() 实例（保留注释）；不给就用 pyyaml（不保留注释）。
    """
    path = os.path.abspath(path)
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    with _WRITE_LOCK:
        fd, tmp = tempfile.mkstemp(prefix=".tmp_cfg_", suffix=".yaml", dir=d)
        os.close(fd)
        try:
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                if yaml_obj is not None:
                    yaml_obj.dump(data, f)
                else:
                    yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return path
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def load_yaml_safe(path: str, default=None):
    """-> (data|default, err|None)。文件缺失/空/坏 YAML 都不抛。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        return default, f"找不到配置文件: {path}"
    except yaml.YAMLError as e:
        return default, f"配置文件 YAML 语法错误: {path}: {e}"
    except UnicodeDecodeError as e:
        return default, (f"配置文件不是 UTF-8 编码 (用记事本「另存为 UTF-8」): "
                         f"{path}: {e}")
    except OSError as e:
        return default, f"读配置失败: {path}: {e}"
    if data is None:
        return default, f"配置文件是空的: {path}"
    if not isinstance(data, dict):
        return default, f"配置文件顶层不是字典: {path}"
    return data, None
