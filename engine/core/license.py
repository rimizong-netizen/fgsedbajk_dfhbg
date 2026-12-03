# -*- coding: utf-8 -*-
"""授权 / 卡密（客户端）

设计目标（与 docs/云端卡密-*.md 一致）
    1) **离线优先**：服务器签发的票据（ticket）自带签名与 6h 寿命，断网凭它继续跑
    2) **服务端是闸门**：票据过期必须回来心跳换新；封禁最迟一个票据周期生效
    3) **不闪退**：任何异常都退化成"只读模式"，绝不抛给主流程
    4) **零依赖**：只用 urllib + 自带纯 Python Ed25519（不打 cryptography/PyNaCl）

状态一览（state()["status"]）
    bypass        演练/测试（KINGSMAN_DRY=1 或 KINGSMAN_NO_LICENSE=1）
    ok            正常（票据有效）
    warn          票据有效但 ≤3 天到期（照跑，界面上提醒续费）
    offline       票据有效、最近心跳失败（照跑，日志提醒）
    expired       票据过期（禁挂机，其余只读可用）
    unauthorized  无本地授权/机器码不符/签名不对（禁挂机，弹激活）
    banned        服务端封禁（禁挂机）
    clock_anomaly 本机时间明显倒退（禁挂机，提示校准时钟）

本地存储
    %LOCALAPPDATA%\\Kingsman\\license.dat  —— DPAPI(CryptProtectData) 加密，绑定当前用户
    复制到别的电脑解不开；损坏则当作"未激活"，不影响程序启动。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import threading
import time
import urllib.error
import urllib.request

import core.ed25519 as ed25519

# ---------------- 常量（改这里即可换服务器/换公钥） ----------------
# 多地址: 依次尝试, 第一个通了就用它（子域名优先, 老路径兜底）
#   - 子域名上线后: 只需确认 api.* 在列表最前（本文件已按此顺序）
#   - 老地址仍可用, 所以换服务器的过渡期不会中断
BASE_URLS = (
    "https://api.ribeirobrewing.top",        # 子域名（加 A 记录 + certbot 后生效）
    "https://ribeirobrewing.top/license",    # 路径挂载（一直可用，兜底）
)
BASE_URL = BASE_URLS[0]                      # 兼容旧引用
PUBKEY_HEX = "0f8f3de34d8b3171a274d4996ddffe120148caaeef2c9510b37a67e1c22d81ed"

TICKET_TTL_S = 6 * 3600          # 与服务器一致：断网容忍 6 小时
HEARTBEAT_S = 15 * 60            # 心跳间隔
NET_TIMEOUT_S = 6.0
WARN_DAYS = 3.0
APP_TAG = "kingsman"
VER = "0.10"
SALT = "kingsman"                # 参与机器码哈希，换一次=全客户端机器码变，勿改

_CACHE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                          "Kingsman")
_CACHE_FILE = os.path.join(_CACHE_DIR, "license.dat")

_DPAPI_PREFIX = b"DPAPI1:"
_PLAIN_PREFIX = b"PLAIN1:"


# ---------------- 小工具 ----------------
def _now() -> float:
    return time.time()


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _b64d(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def pubkey() -> bytes:
    return bytes.fromhex(PUBKEY_HEX)


# ---------------- 机器码 ----------------
def machine_guid() -> str:
    """HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid（免管理员，重装系统不变）"""
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r"SOFTWARE\Microsoft\Cryptography")
        return str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except Exception:                    # noqa: BLE001 — 非 Windows / 权限异常
        return ""


def hwid() -> str:
    """32 hex = sha256(MachineGuid|CPU|salt)[:32]

    **与服务器端约定一致**（客户端/服务端必须同算法，否则一卡一机会误判）。
    """
    raw = "|".join((machine_guid(), platform.processor() or "", SALT))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


# ---------------- 本地加密存储 (DPAPI) ----------------
def _dpapi(data: bytes, protect: bool) -> bytes:
    """Windows DPAPI：绑定当前用户；失败时返回原数据（外层用 PLAIN1: 标记）"""
    if os.name != "nt":
        raise OSError("dpapi 仅 Windows")
    import ctypes
    import ctypes.wintypes as wt

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return DATA_BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    name = "CryptProtectData" if protect else "CryptUnprotectData"
    fn = getattr(crypt32, name)
    fn.argtypes = [ctypes.POINTER(DATA_BLOB), wt.LPCWSTR,
                   ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
                   wt.DWORD, ctypes.POINTER(DATA_BLOB)]
    fn.restype = wt.BOOL
    bin_, keep = _blob(data)
    bout = DATA_BLOB()
    if not fn(ctypes.byref(bin_), None, None, None, None, 0, ctypes.byref(bout)):
        raise OSError("%s 失败 (err=%s)" % (name, ctypes.windll.kernel32.GetLastError()))
    try:
        return ctypes.string_at(bout.pbData, bout.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(bout.pbData)
        del keep


def _read_cache_raw() -> dict:
    try:
        with open(_CACHE_FILE, "rb") as f:
            blob = f.read()
    except Exception:                    # noqa: BLE001
        return {}
    payload = blob
    if blob.startswith(_DPAPI_PREFIX):
        try:
            payload = _dpapi(blob[len(_DPAPI_PREFIX):], protect=False)
        except Exception:                # noqa: BLE001
            return {}
    elif blob.startswith(_PLAIN_PREFIX):
        payload = blob[len(_PLAIN_PREFIX):]
    else:
        return {}
    try:
        return json.loads(payload.decode("utf-8"))
    except Exception:                    # noqa: BLE001
        return {}


def _write_cache(data: dict) -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
        try:
            blob = _DPAPI_PREFIX + _dpapi(payload, protect=True)
        except Exception:                # noqa: BLE001 — 非 Windows/失败 -> 明文标记
            blob = _PLAIN_PREFIX + payload
        tmp = _CACHE_FILE + ".tmp"
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, _CACHE_FILE)
    except Exception as e:               # noqa: BLE001
        print(f"[lic] 写本地授权失败(忽略): {e!r}")


# ---------------- HTTP ----------------
class NetError(Exception):
    pass


_ACTIVE_BASE = {"url": ""}          # 最近一次成功的地址（下次优先用它）


def _candidates(base_url: str = None) -> list:
    if base_url:
        return [base_url.rstrip("/")]
    cands = []
    if _ACTIVE_BASE.get("url"):
        cands.append(_ACTIVE_BASE["url"].rstrip("/"))
    for u in BASE_URLS:
        u = u.rstrip("/")
        if u not in cands:
            cands.append(u)
    return cands


def _post(path: str, body: dict, base_url: str = None) -> dict:
    last = None
    for base in _candidates(base_url):
        try:
            return _post_one(base.rstrip("/") + path, body)
        except NetError as e:
            last = e
            continue
    raise last or NetError("no endpoint")


def _post_one(url: str, body: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "User-Agent": f"Kingsman/{VER} ({APP_TAG})"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=NET_TIMEOUT_S) as r:
            _ACTIVE_BASE["url"] = url.rsplit("/api/", 1)[0]
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        _ACTIVE_BASE["url"] = url.rsplit("/api/", 1)[0]      # 服务器活着（业务性错误）
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:                # noqa: BLE001
            raise NetError(f"HTTP {e.code}") from e
    except Exception as e:               # noqa: BLE001
        raise NetError(repr(e)) from e


def _get(path: str, base_url: str = None) -> dict:
    last = None
    for base in _candidates(base_url):
        url = base + path
        req = urllib.request.Request(
            url, headers={"User-Agent": f"Kingsman/{VER} ({APP_TAG})"})
        try:
            with urllib.request.urlopen(req, timeout=NET_TIMEOUT_S) as r:
                _ACTIVE_BASE["url"] = base
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:           # noqa: BLE001
            last = NetError(repr(e))
            continue
    raise last or NetError("no endpoint")


# ---------------- 票据 ----------------
def parse_ticket(ticket: str) -> tuple:
    """-> (valid, info, reason) 只验签名 + 结构（不看是否过期）"""
    if not ticket:
        return False, {}, "empty"
    try:
        raw = _b64d(ticket)
    except Exception:                    # noqa: BLE001
        return False, {}, "bad-b64"
    if not raw:
        return False, {}, "empty"
    n = raw[0]
    head, sig = raw[1:1 + n], raw[1 + n:]
    if len(sig) != 64:
        return False, {}, "bad-sig-len"
    if not ed25519.verify(pubkey(), head, sig):
        return False, {}, "bad-signature"
    try:
        info = json.loads(head.decode("utf-8"))
    except Exception:                    # noqa: BLE001
        return False, {}, "bad-json"
    if int(info.get("v") or 0) != 1:
        return False, info, "bad-version"
    if str(info.get("h") or "") != hwid()[:16]:
        return False, info, "hwid-mismatch"
    return True, info, "ok"


def ticket_left_s(info: dict, now: float = None) -> int:
    now = _now() if now is None else now
    return int(info.get("u") or 0) - int(now)


# ---------------- 主状态机 ----------------
class License:
    def __init__(self, base_url: str = None, cache_file: str = None):
        self.base_url = base_url          # None = 用 BASE_URLS 多地址列表
        self.cache_file = cache_file or _CACHE_FILE
        self._lock = threading.RLock()
        self._hb_thread = None
        self._hb_stop = threading.Event()
        self._last_net_err = ""
        self._last_hb = 0.0

    # ---- bypass ----
    @staticmethod
    def bypassed() -> bool:
        env = os.environ
        if str(env.get("KINGSMAN_NO_LICENSE", "")).lower() in ("1", "true", "yes", "on"):
            return True
        return str(env.get("KINGSMAN_DRY", "")).lower() in ("1", "true", "yes", "on")

    # ---- 缓存 ----
    def _cache(self) -> dict:
        if self.cache_file != _CACHE_FILE:      # 测试用其它路径
            try:
                with open(self.cache_file, "rb") as f:
                    blob = f.read()
            except Exception:                   # noqa: BLE001
                return {}
            if blob.startswith(_PLAIN_PREFIX):
                blob = blob[len(_PLAIN_PREFIX):]
            elif blob.startswith(_DPAPI_PREFIX):
                try:
                    blob = _dpapi(blob[len(_DPAPI_PREFIX):], protect=False)
                except Exception:               # noqa: BLE001
                    return {}
            try:
                return json.loads(blob.decode("utf-8"))
            except Exception:                   # noqa: BLE001
                return {}
        return _read_cache_raw()

    def _store(self, data: dict) -> None:
        if self.cache_file == _CACHE_FILE:
            _write_cache(data)
            return
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.cache_file)) or ".", exist_ok=True)
            with open(self.cache_file, "wb") as f:
                f.write(_PLAIN_PREFIX + json.dumps(data, ensure_ascii=False,
                                                   sort_keys=True).encode("utf-8"))
        except Exception:                       # noqa: BLE001
            pass

    # ---- 时间回拨 ----
    def _clock_ok(self, cache: dict) -> bool:
        try:
            seen = float(cache.get("max_seen") or 0)
        except (TypeError, ValueError):
            seen = 0.0
        return not (seen and _now() < seen - 3600)

    def _touch_clock(self, cache: dict) -> dict:
        try:
            cache["max_seen"] = max(float(cache.get("max_seen") or 0), _now())
        except Exception:                        # noqa: BLE001
            cache["max_seen"] = _now()
        return cache

    # ---- 状态 ----
    def state(self) -> dict:
        if self.bypassed():
            return {"status": "bypass", "ok": True, "tier": "bypass",
                    "expire_at": 0, "days_left": 999.0, "msg": "演练/测试模式（不校验授权）",
                    "hwid": hwid(), "ticket_left_s": TICKET_TTL_S}

        cache = self._cache()
        base = {"hwid": hwid(), "tier": cache.get("tier") or "",
                "expire_at": int(cache.get("expire_at") or 0),
                "token": cache.get("token") or "",
                "card": cache.get("card") or ""}

        if not cache.get("token"):
            return {**base, "status": "unauthorized", "ok": False,
                    "days_left": 0.0, "ticket_left_s": 0,
                    "msg": "未激活：到「设置 → 授权」输入卡密"}

        if cache.get("status") == "banned":
            return {**base, "status": "banned", "ok": False, "days_left": 0.0,
                    "ticket_left_s": 0, "msg": "该卡已被封禁，请联系卖家"}

        if not self._clock_ok(cache):
            return {**base, "status": "clock_anomaly", "ok": False,
                    "days_left": 0.0, "ticket_left_s": 0,
                    "msg": "本机时间明显异常（可能被改过）：请校准系统时间后重试"}

        exp = int(cache.get("expire_at") or 0)
        days_left = 999.0 if not exp else max(0.0, (exp - _now()) / 86400.0)

        ok_t, info, why = parse_ticket(cache.get("ticket") or "")
        left = ticket_left_s(info) if ok_t else 0
        if not ok_t:
            # 票据无效（换机器/被篡改/格式坏）—— 后台心跳会尝试救，这里只报告
            self.ensure_heartbeat()
            return {**base, "status": "unauthorized", "ok": False,
                    "days_left": days_left, "ticket_left_s": 0,
                    "msg": f"授权票据无效（{why}）：请重新激活或换绑"
                           + (f"；联网失败: {self._last_net_err}" if self._last_net_err else "")}

        if exp and _now() > exp:
            self.ensure_heartbeat()
            return {**base, "status": "expired", "ok": False, "days_left": 0.0,
                    "ticket_left_s": max(0, left),
                    "msg": "卡已到期：续费后可继续挂机（当前只读模式）"}

        if left <= 0:
            self.ensure_heartbeat()
            return {**base, "status": "expired", "ok": False, "days_left": days_left,
                    "ticket_left_s": 0,
                    "msg": "离线票据已过期（超过 6 小时未联网）：请连网后重启挂机"}

        if exp and days_left <= WARN_DAYS:
            return {**base, "status": "warn", "ok": True, "days_left": days_left,
                    "ticket_left_s": left,
                    "msg": f"还有 {days_left:.1f} 天到期，记得续费"}
        if self._last_net_err and (_now() - self._last_hb) > HEARTBEAT_S * 1.5:
            return {**base, "status": "offline", "ok": True, "days_left": days_left,
                    "ticket_left_s": left,
                    "msg": f"离线运行（凭票据，最长 {left / 3600:.1f}h 后需联网）"}
        return {**base, "status": "ok", "ok": True, "days_left": days_left,
                "ticket_left_s": left, "msg": "授权正常"}

    def allow_farm(self) -> tuple:
        """-> (allowed, state_dict)；这是 Session.run() 的硬门"""
        try:
            st = self.state()
        except Exception as e:                   # noqa: BLE001 — 授权模块坏了不许拦用户
            return True, {"status": "error", "ok": True, "msg": f"授权模块异常(放行): {e!r}",
                          "days_left": 0.0, "tier": "", "expire_at": 0, "ticket_left_s": 0,
                          "hwid": ""}
        return bool(st.get("ok")), st

    # ---- 激活 / 换绑 ----
    def activate(self, card: str) -> dict:
        card = str(card or "").strip()
        if not card:
            return {"ok": False, "status": "error", "msg": "卡密不能为空"}
        try:
            r = _post("/api/v1/activate",
                      {"card": card, "hwid": hwid(), "ver": VER, "app": APP_TAG},
                      self.base_url)
        except NetError as e:
            self._last_net_err = str(e)
            return {"ok": False, "status": "net_error",
                    "msg": f"连接授权服务器失败：{e}（检查网络/域名/时间）"}
        if not r.get("ok"):
            return {"ok": False, "status": r.get("code") or "failed",
                    "msg": r.get("msg") or "激活失败", "raw": r}
        cache = self._touch_clock(self._cache())
        cache.update({"token": r.get("token") or "", "ticket": r.get("ticket") or "",
                      "expire_at": int(r.get("expire_at") or 0),
                      "tier": r.get("tier") or "", "card": card,
                      "status": "ok", "updated": _now()})
        self._store(cache)
        self._last_net_err = ""
        self._last_hb = _now()
        self.ensure_heartbeat()
        return {"ok": True, "status": r.get("code") or "ok",
                "msg": r.get("msg") or "激活成功",
                "expire_at": cache["expire_at"], "tier": cache["tier"]}

    def rebind(self, card: str = "", reason: str = "换电脑") -> dict:
        card = str(card or "").strip() or (self._cache().get("card") or "")
        if not card:
            return {"ok": False, "status": "error", "msg": "需要卡密（本地没有记录）"}
        try:
            r = _post("/api/v1/rebind",
                      {"card": card, "hwid_new": hwid(), "reason": reason,
                       "app": APP_TAG}, self.base_url)
        except NetError as e:
            return {"ok": False, "status": "net_error", "msg": f"连接失败：{e}"}
        if not r.get("ok"):
            return {"ok": False, "status": r.get("code") or "failed",
                    "msg": r.get("msg") or "换绑失败", "raw": r}
        cache = self._touch_clock(self._cache())
        cache.update({"token": r.get("token") or "", "ticket": r.get("ticket") or "",
                      "expire_at": int(r.get("expire_at") or 0), "card": card,
                      "status": "ok", "updated": _now()})
        self._store(cache)
        return {"ok": True, "msg": r.get("msg") or "换绑成功"}

    def logout(self) -> dict:
        tok = self._cache().get("token") or ""
        try:
            if tok:
                _post("/api/v1/logout", {"token": tok}, self.base_url)
        except NetError:
            pass
        cache = self._cache()
        cache.pop("token", None)
        cache.pop("ticket", None)
        cache["status"] = "ok"
        self._store(cache)
        return {"ok": True, "msg": "已退出（绑定保留）"}

    # ---- 心跳 ----
    def heartbeat(self, force: bool = False) -> bool:
        if self.bypassed() and not force:
            return True
        cache = self._cache()
        tok = cache.get("token") or ""
        if not tok:
            return False
        if (not force) and (_now() - max(self._last_hb, float(cache.get("updated") or 0))
                            < HEARTBEAT_S):
            return True
        try:
            r = _post("/api/v1/heartbeat",
                      {"token": tok, "hwid": hwid(), "ver": VER, "app": APP_TAG},
                      self.base_url)
        except NetError as e:
            self._last_net_err = str(e)
            return False
        self._last_hb = _now()
        if not r.get("ok"):
            code = str(r.get("code") or "")
            _m = str(r.get("msg") or "").strip()
            self._last_net_err = (f"{code}: {_m}" if _m else (code or "heartbeat failed"))
            if code in ("banned",):
                cache["status"] = "banned"
                self._store(cache)
            if code in ("expired",):
                cache["expire_at"] = int(r.get("expire_at") or cache.get("expire_at") or 0)
                self._store(cache)
            return False
        self._last_net_err = ""
        cache = self._touch_clock(cache)
        cache.update({"ticket": r.get("ticket") or cache.get("ticket") or "",
                      "expire_at": int(r.get("expire_at") or 0),
                      "tier": r.get("tier") or cache.get("tier") or "",
                      "status": "ok", "updated": _now()})
        self._store(cache)
        notices = r.get("notices") or []
        for n in notices:
            print(f"[lic] {n}")
        return True

    def ensure_heartbeat(self, interval_s: int = HEARTBEAT_S) -> None:
        """后台心跳线程（幂等）"""
        if self.bypassed():
            return
        if self._hb_thread is not None and self._hb_thread.is_alive():
            return
        self._hb_stop.clear()

        def _stale() -> bool:
            """本地票据是否已经不能用了（需要立刻联网换新）"""
            try:
                cache = self._cache()
                if not (cache.get("token") or ""):
                    return False
                ok_t, info, _why = parse_ticket(cache.get("ticket") or "")
                if not ok_t:
                    return True
                return ticket_left_s(info) <= 60
            except Exception:                     # noqa: BLE001
                return False

        def _run():
            while not self._hb_stop.is_set():
                try:
                    self.heartbeat(force=_stale())
                except Exception as e:            # noqa: BLE001
                    print(f"[lic] 心跳异常(已忽略): {e!r}")
                self._hb_stop.wait(min(15.0, max(5.0, interval_s)))

        self._hb_thread = threading.Thread(target=_run, daemon=True, name="license-hb")
        self._hb_thread.start()

    def stop_heartbeat(self) -> None:
        self._hb_stop.set()

    # ---- 服务器时间 ----
    def server_time(self) -> int:
        try:
            return int(_get("/api/v1/time", self.base_url).get("server_time") or 0)
        except NetError:
            return 0


# ---------------- 单例 ----------------
LIC = License()


def state() -> dict:
    return LIC.state()


def allow_farm() -> tuple:
    return LIC.allow_farm()


def status_line(st: dict = None) -> str:
    """给界面/日志用的一行中文摘要"""
    st = st or state()
    name = {"bypass": "演练模式", "ok": "正常", "warn": "即将到期",
            "offline": "离线运行", "expired": "已到期", "unauthorized": "未激活",
            "banned": "已封禁", "clock_anomaly": "时间异常",
            "error": "授权模块异常"}.get(st.get("status"), str(st.get("status")))
    tier = {"month": "月卡", "forever": "永久", "bypass": "-"}.get(st.get("tier") or "", "")
    extra = ""
    if st.get("status") in ("ok", "warn", "offline"):
        if st.get("tier") == "forever":
            extra = " 永久"
        elif st.get("expire_at"):
            extra = f" 剩 {st.get('days_left', 0):.1f} 天"
    return f"{name}{(' · ' + tier) if tier else ''}{extra}"