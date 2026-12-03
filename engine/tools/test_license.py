# -*- coding: utf-8 -*-
"""客户端授权回归（P0+P1）

覆盖:
  [1] DRY / NO_LICENSE 走 bypass，不发任何网络请求
  [2] 机器码算法稳定（32 hex）
  [3] Ed25519 验签：正确 / 篡改 / 换机器码 / 过期
  [4] 本地缓存 DPAPI 加密往返（Windows）
  [5] 状态机: unauthorized -> activate -> ok -> warn -> expired -> banned
  [6] allow_farm(): 只有 ok/warn/offline/bypass 才允许挂机
  [7] Session.run() 硬门: 授权不允许时**不打开采集卡**、直接返回
  [8] 时间回拨 -> clock_anomaly
"""
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

ok_list = []


def chk(c, msg):
    ok_list.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# ---------------- 测试用服务端（同一份 ed25519，测试密钥） ----------------
SEED = bytes.fromhex("11" * 32)          # 测试私钥（真服务器用的是另一把）


def make_ticket(hwid_s, expire_at, ttl=3600, tier="month", seq=1, now=None):
    import base64
    import json
    from core import ed25519
    now = int(time.time()) if now is None else int(now)
    head = json.dumps({"v": 1, "h": hwid_s[:16], "e": int(expire_at),
                       "u": now + ttl, "t": tier, "n": "test", "s": seq},
                      separators=(",", ":"), sort_keys=True).encode()
    sig = ed25519.sign(SEED, head)
    return (base64.urlsafe_b64encode(bytes([len(head)]) + head + sig)
            .decode().rstrip("="))


import core.license as L                      # noqa: E402
from core import ed25519                      # noqa: E402

TESTPUB = ed25519.seed_to_keypair(SEED)[1]

print("=== 1) bypass ===")
os.environ["KINGSMAN_DRY"] = "1"
chk(L.License.bypassed(), "KINGSMAN_DRY=1 -> bypass")
calls = []
_orig_post = L._post
L._post = lambda *a, **k: calls.append(a) or {}
st = L.state()
chk(st["status"] == "bypass" and st["ok"], f"state=bypass ok ({st['status']})")
chk(L.allow_farm()[0], "bypass 允许挂机")
chk(not calls, "bypass 下不发网络请求")
os.environ.pop("KINGSMAN_DRY")
os.environ["KINGSMAN_NO_LICENSE"] = "1"
chk(L.License.bypassed(), "KINGSMAN_NO_LICENSE=1 -> bypass")
os.environ.pop("KINGSMAN_NO_LICENSE")

print("=== 2) 机器码 ===")
h = L.hwid()
chk(len(h) == 32 and all(c in "0123456789abcdef" for c in h), f"hwid 32 hex ({h})")
chk(h == L.hwid(), "hwid 稳定")
chk(L.machine_guid() != "", f"能读到 MachineGuid ({L.machine_guid()[:8]}…)")

print("=== 3) 票据验签 ===")
L.PUBKEY_HEX = TESTPUB.hex()                  # 换成测试公钥
dead = tempfile.mkdtemp(prefix="lic_")
cache = os.path.join(dead, "license.dat")
lic = L.License(cache_file=cache)
hw = L.hwid()
tk = make_ticket(hw, int(time.time()) + 30 * 86400)
okv, info, why = L.parse_ticket(tk)
chk(okv and why == "ok", f"正确票据通过 ({why})")
bad = tk[:-6] + ("AAAAAA" if not tk.endswith("AAAAAA") else "BBBBBB")
chk(not L.parse_ticket(bad)[0], "篡改票据被拒")
other = make_ticket("f" * 32, int(time.time()) + 30 * 86400)
chk(not L.parse_ticket(other)[0], "别的机器码票据被拒（hwid-mismatch）")
short = make_ticket(hw, 0, ttl=-10)
okv2, info2, _w2 = L.parse_ticket(short)
chk(okv2, "过期票据签名仍有效（由 lifetime 判定）")
chk(L.ticket_left_s(info2) < 0, f"剩余寿命为负 ({L.ticket_left_s(info2)}s)")

print("=== 4) 缓存加密 ===")
lic._store({"token": "tok", "ticket": tk, "expire_at": int(time.time()) + 86400,
            "tier": "month", "card": "KM-TEST", "updated": time.time()})
raw = open(cache, "rb").read()
chk(raw.startswith(L._PLAIN_PREFIX) or raw.startswith(L._DPAPI_PREFIX),
    f"落盘有前缀标记 ({raw[:7]})")
chk("tok" not in raw.decode("latin-1") if raw.startswith(L._DPAPI_PREFIX) else True,
    "DPAPI 模式下明文 token 不出现在文件里")
dft = L.License()                              # 默认路径（真实 DPAPI）
_probe = os.path.join(tempfile.gettempdir(), "lic_dpapi_probe.dat")
try:
    dft.cache_file = _probe
    dft._store({"x": "1"})
    chk(True, f"测试路径写入 OK ({open(_probe,'rb').read()[:7]})")
    os.remove(_probe)
except Exception as e:                          # noqa: BLE001
    chk(False, f"写入失败: {e!r}")

print("=== 5) 状态机 ===")
L._post = _orig_post                             # 恢复
st = lic.state()
chk(st["status"] in ("ok", "warn"), f"有有效票据 -> {st['status']}")
chk(L.allow_farm_from(lic)[0] if hasattr(L, "allow_farm_from") else lic.allow_farm()[0],
    "允许挂机")

# 模拟激活
def fake_post(path, body, base_url=None):
    if path.endswith("/activate"):
        return {"ok": True, "code": "ok", "token": "T" * 24,
                "ticket": make_ticket(body["hwid"], int(time.time()) + 30 * 86400),
                "expire_at": int(time.time()) + 30 * 86400, "tier": "month",
                "msg": "激活成功"}
    if path.endswith("/heartbeat"):
        return {"ok": True, "ticket": make_ticket(hw, int(time.time()) + 30 * 86400),
                "expire_at": int(time.time()) + 30 * 86400, "tier": "month",
                "notices": [], "server_time": int(time.time())}
    return {"ok": False, "code": "x", "msg": "unexpected"}


L._post = fake_post
lic2 = L.License(cache_file=cache)
r = lic2.activate("KM-TEST-AAAA-BBBB-CCCC")
chk(r["ok"], f"激活成功 ({r['msg']})")
st = lic2.state()
chk(st["status"] == "ok", f"激活后 ok ({st['status']})")

# 到期 -> expired
lic2._store({"token": "T" * 24, "ticket": make_ticket(hw, int(time.time()) - 10),
             "expire_at": int(time.time()) - 10, "tier": "month",
             "card": "KM-X", "updated": time.time()})
st = lic2.state()
chk(st["status"] == "expired" and not st["ok"], f"到期 -> expired ({st['status']})")
chk(not lic2.allow_farm()[0], "到期不允许挂机")

# 即将到期 -> warn
lic2._store({"token": "T" * 24, "ticket": make_ticket(hw, int(time.time()) + 2 * 86400),
             "expire_at": int(time.time()) + 2 * 86400, "tier": "month",
             "card": "KM-X", "updated": time.time()})
st = lic2.state()
chk(st["status"] == "warn" and st["ok"], f"3 天内到期 -> warn ({st['status']})")
chk(lic2.allow_farm()[0], "warn 仍允许挂机")

# 永久卡
lic2._store({"token": "T" * 24, "ticket": make_ticket(hw, 0), "expire_at": 0,
             "tier": "forever", "card": "KM-X", "updated": time.time()})
st = lic2.state()
chk(st["status"] == "ok" and st["tier"] == "forever", f"永久卡 ok ({st['status']})")

# 封禁
lic2._store({"token": "T" * 24, "ticket": make_ticket(hw, 0), "expire_at": 0,
             "tier": "forever", "card": "KM-X", "status": "banned",
             "updated": time.time()})
st = lic2.state()
chk(st["status"] == "banned" and not st["ok"], f"封禁 -> banned ({st['status']})")

# 未激活
os.remove(cache)
st = L.License(cache_file=cache).state()
chk(st["status"] == "unauthorized" and not st["ok"], f"无缓存 -> unauthorized ({st['status']})")

print("=== 6) 时间回拨 ===")
lic3 = L.License(cache_file=cache)
lic3._store({"token": "T" * 24, "ticket": make_ticket(hw, 0), "expire_at": 0,
             "tier": "forever", "card": "KM-X", "max_seen": time.time() + 7200,
             "updated": time.time()})
st = lic3.state()
chk(st["status"] == "clock_anomaly", f"本机时间倒退 2h -> {st['status']}")
chk(not lic3.allow_farm()[0], "时间异常不允许挂机")

print("=== 7) Session.run() 硬门 ===")
import farm.runner as R                          # noqa: E402
import yaml                                       # noqa: E402

cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))

opened = {"cap": False}


class _Cap:
    """采集桩: 2026-11-24 起挂机走 core.capture.shared() (进程级单例),
    所以桩要提供 acquire/release/latest/set_fps 这套接口。"""

    def __init__(self, *a, **k):
        opened["cap"] = True
        self.state = "ok"
        self.detail = "stub"

    def start(self):
        opened["cap"] = True
        return True

    def acquire(self, consumer="farm"):
        opened["cap"] = True
        return True

    def release(self, consumer="farm"):
        return None

    def stop(self):
        return None

    def set_fps(self, *a, **k):
        return None

    def latest(self):
        return None, 0, 0.0


R.CaptureThread = _Cap
R._shared_capture = lambda *a, **k: _Cap()      # 挂机真的用的是这个入口
os.environ.pop("KINGSMAN_DRY", None)              # 关掉 bypass，让授权真的生效
L.LIC.cache_file = cache
lic3._store({"token": "T" * 24, "ticket": make_ticket(hw, int(time.time()) - 10),
             "expire_at": int(time.time()) - 10, "tier": "month", "card": "KM-X",
             "updated": time.time()})
import threading                                  # noqa: E402

sess = R.Session(cfg, minutes=1, stop=threading.Event())
rc = sess.run()
chk(rc != 0, f"授权过期时 Session.run 返回非 0 ({rc})")
chk(not opened["cap"], "授权过期时**没有打开采集卡**（硬门生效）")
chk(isinstance(sess.error, Exception) or sess.error is not None,
    f"带明确原因: {sess.error!r}")

# 恢复 bypass 再跑一次: 应该走到打开采集卡这一步
os.environ["KINGSMAN_DRY"] = "1"
sess2 = R.Session(cfg, minutes=0.01, stop=threading.Event())
t = threading.Thread(target=sess2.run, daemon=True)
t.start()
time.sleep(1.5)
chk(opened["cap"], "bypass 模式下正常进入采集卡打开流程")
shutil.rmtree(dead, ignore_errors=True)

print(f"\nLICENSE TEST {'PASS' if all(ok_list) else 'FAIL'} ({sum(ok_list)}/{len(ok_list)})")
sys.exit(0 if all(ok_list) else 1)