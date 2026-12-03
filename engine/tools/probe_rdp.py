"""探测游戏机的 RDP 服务到底要求什么（不改对方配置，只做 X.224 协商握手）

原理: RDP 连接第一步是 X.224 Connection Request/Confirm，里面带 RDP_NEG_REQ/RSP，
服务端会告诉我们它要求哪种安全协议（标准 RDP / TLS / NLA），或者直接拒绝并给原因码。
"""
import socket
import struct
import sys

HOST = "192.168.31.182"
PORT = 3389

PROTO_STD = 0x00000000
PROTO_TLS = 0x00000001
PROTO_HYBRID = 0x00000002       # NLA
PROTO_HYBRID_EX = 0x00000008

NAMES = {0: "标准RDP(无加密协商)", 1: "TLS", 2: "NLA(CredSSP)", 8: "NLA-EX",
         0x0B: "TLS|NLA|NLA-EX"}

FAIL_REASONS = {
    1: "SSL_REQUIRED_BY_SERVER（服务端要求 TLS，客户端不支持）",
    2: "SSL_NOT_ALLOWED_BY_SERVER（服务端不允许纯 TLS）",
    3: "SSL_CERT_NOT_ON_SERVER",
    4: "INCONSISTENT_FLAGS",
    5: "HYBRID_REQUIRED_BY_SERVER（服务端要求 NLA）",
    6: "SSL_WITH_USER_AUTH_REQUIRED_BY_SERVER",
    7: "SSL_NOT_ALLOWED_BY_SERVER（只允许标准 RDP）",
}


def neg_req(protocols: int) -> bytes:
    # X.224 Connection Request + RDP Negotiation Request
    neg = struct.pack("<BBHI", 0x01, 0x00, 8, protocols)      # type/flags/len/proto
    x224 = bytes([0x0E, 0xE0, 0x00, 0x00, 0x00, 0x00, 0x00]) + neg  # LI=14 + CR + dst/src/class
    tpkt = struct.pack(">BBH", 0x03, 0x00, 4 + len(x224))      # version/len
    return tpkt + x224


def probe(protocols: int, label: str):
    s = socket.socket()
    s.settimeout(5)
    try:
        s.connect((HOST, PORT))
        s.sendall(neg_req(protocols))
        data = s.recv(1024)
    except Exception as e:                       # noqa: BLE001
        print(f"  [{label}] 连接/收发失败: {e.__class__.__name__}: {e}")
        return None
    finally:
        s.close()
    if not data:
        print(f"  [{label}] 服务端直接关闭（可能被策略/防火墙中间件拒绝）")
        return None
    print(f"  [{label}] 收到 {len(data)} 字节: {data.hex()}")
    # 解析: TPKT(4) + X224 CC(7) + RDP_NEG_*
    off = 11
    if len(data) < off + 8:
        print(f"  [{label}] 没有 RDP 协商结构（老式服务器？）")
        return None
    ntype = data[off]
    flags = data[off + 1]
    nlen = struct.unpack("<H", data[off + 2:off + 4])[0]
    val = struct.unpack("<I", data[off + 4:off + 8])[0]
    if ntype == 0x02:
        print(f"  [{label}] RDP_NEG_RSP: 选中协议 = 0x{val:08X} "
              f"({NAMES.get(val, '未知')})  flags=0x{flags:02X} len={nlen}")
    elif ntype == 0x03:
        print(f"  [{label}] RDP_NEG_FAILURE: 原因码 {val} -> "
              f"{FAIL_REASONS.get(val, '未知')}")
    else:
        print(f"  [{label}] 未知协商类型 0x{ntype:02X} 值=0x{val:08X}")
    return data


def main():
    print(f"目标 {HOST}:{PORT}")
    print("\n1) 请求 TLS + NLA（和 mstsc 默认一致）")
    probe(PROTO_TLS | PROTO_HYBRID, "TLS|NLA")
    print("\n2) 只请求 NLA")
    probe(PROTO_HYBRID, "NLA only")
    print("\n3) 只请求 TLS")
    probe(PROTO_TLS, "TLS only")
    print("\n4) 请求标准 RDP（不加密协商，老客户端用）")
    probe(PROTO_STD, "STD only")
    return 0


if __name__ == "__main__":
    sys.exit(main())