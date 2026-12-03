"""M1-⑦ kmboxNET 连接测试 (仅握手, 零键鼠注入)

用法: python tools/test_kmbox_connect.py

- 读 config/device.yaml 的 ip/port/uuid
- 依次用 kmbox-universal / kmboxnet 两个库发起 CONNECT
- 测量握手 RTT, 至少一库连通即 PASS
"""
import sys
import time

import yaml

sys.path.insert(0, ".")


def load_cfg() -> dict:
    from core.devcfg import load as _load_dev
    cfg = _load_dev("config/device.yaml")["kmbox"]
    cfg["uuid"] = cfg.get("uuid") or cfg["mac"]  # device.yaml 字段名为 mac
    return cfg


def try_universal(cfg: dict) -> bool:
    print("--- kmbox_universal.KMBoxClient ---")
    try:
        from kmbox_universal import KMBoxClient
    except Exception as e:
        print("  import FAIL:", e)
        return False
    try:
        t0 = time.perf_counter()
        c = KMBoxClient(cfg["ip"], int(cfg["port"]), cfg["uuid"],
                        timeout=2.0, auto_connect=False)
        ok = c.connect()
        rtt = (time.perf_counter() - t0) * 1000
        print(f"  connect={ok}  RTT={rtt:.1f}ms")
        c.close()
        return bool(ok)
    except Exception as e:
        print(f"  EXC: {type(e).__name__}: {e}")
        return False


def try_kmboxnet(cfg: dict) -> bool:
    print("--- kmboxnet.KmboxNet ---")
    try:
        from kmboxnet import KmboxNet
    except Exception as e:
        print("  import FAIL:", e)
        return False
    try:
        t0 = time.perf_counter()
        box = KmboxNet(cfg["ip"], int(cfg["port"]), cfg["uuid"])
        rtt = (time.perf_counter() - t0) * 1000
        # 构造即握手成功的实现, 用无副作用的 debug 关闭查询确认会话活
        print(f"  constructed OK  init耗时={rtt:.1f}ms")
        try:
            box.debug(0, False)  # 无害状态命令, 验证 ACK 往返
            print("  roundtrip cmd OK")
        except Exception as e:
            print("  roundtrip cmd EXC:", e)
            return False
        return True
    except Exception as e:
        print(f"  EXC: {type(e).__name__}: {e}")
        return False


def main() -> None:
    cfg = load_cfg()
    print(f"target: {cfg['ip']}:{cfg['port']} uuid={cfg['uuid']}")
    r1 = try_universal(cfg)
    r2 = try_kmboxnet(cfg)
    print("RESULT:", {"kmbox_universal": r1, "kmboxnet": r2})
    if r1 or r2:
        primary = "kmbox_universal" if r1 else "kmboxnet"
        print(f"PASS: 主驱动建议 -> {primary}")
        sys.exit(0)
    print("FAIL: 两库均未连通")
    sys.exit(1)


if __name__ == "__main__":
    main()
