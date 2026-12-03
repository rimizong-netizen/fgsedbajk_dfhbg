# -*- coding: utf-8 -*-
"""Ed25519 (RFC 8032) —— 纯 Python 实现，供服务端签名 / 客户端验签共用

为什么不用 cryptography / PyNaCl:
  - 客户端（PyInstaller 打包的 kingsman.exe）**一个依赖都不想加**，否则体积/杀软误报都上升；
  - 本实现只依赖 hashlib，验签实测 3~6 ms，启动时验一次完全可以接受；
  - 服务端用它签名（几十毫秒一次，发卡时才有），两边同一份代码 = 不会有格式分歧。

安全提示:
  - 这是**参考实现级别**（非恒定时间），用于"签发票据/卡密"这种离线凭据足够；
    不要用它做需要抗侧信道的场景。
"""
from __future__ import annotations

import hashlib

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


def _recover_x(y: int, sign: int):
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _I % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _P
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _P
    C = 2 * P[3] * Q[3] * _D % _P
    D = 2 * P[2] * Q[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _equal(P, Q) -> bool:
    if (P[0] * Q[2] - Q[0] * P[2]) % _P != 0:
        return False
    if (P[1] * Q[2] - Q[1] * P[2]) % _P != 0:
        return False
    return True


def _compress(P) -> bytes:
    zinv = _inv(P[2])
    x = P[0] * zinv % _P
    y = P[1] * zinv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _hint(m: bytes) -> int:
    return int.from_bytes(_sha512(m), "little") % _L


# ---------------- 公开 API ----------------
def seed_to_keypair(seed: bytes):
    """32 字节种子 -> (私钥 64B, 公钥 32B)；与 OpenSSH/NaCl 的 ed25519 一致"""
    if len(seed) != 32:
        raise ValueError("seed 必须 32 字节")
    h = _sha512(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    A = _compress(_mul(a, _G))
    return seed + A, A


def sign(seed: bytes, msg: bytes) -> bytes:
    """用 32 字节种子对 msg 签名 -> 64 字节签名"""
    priv, pub = seed_to_keypair(seed)
    h = _sha512(priv[:32])
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    r = _hint(h[32:64] + msg)
    R = _compress(_mul(r, _G))
    k = _hint(R + pub + msg)
    S = (r + k * a) % _L
    return R + int.to_bytes(S, 32, "little")


def verify(pub: bytes, msg: bytes, sig: bytes) -> bool:
    """验签: 公钥 32B + 消息 + 签名 64B"""
    if len(pub) != 32 or len(sig) != 64:
        return False
    A = _decompress(pub)
    if A is None:
        return False
    R = _decompress(sig[:32])
    if R is None:
        return False
    S = int.from_bytes(sig[32:], "little")
    if S >= _L:
        return False
    k = _hint(sig[:32] + pub + msg)
    left = _mul(S, _G)
    right = _add(R, _mul(k, A))
    return _equal(left, right)