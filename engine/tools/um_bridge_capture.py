"""抓 UM「挂机脚本明文桥接」的真实 NDJSON 报文

做法:
  1) 在 127.0.0.1:24910 起一个 TCP 服务端（UM 是客户端，会连过来）
  2) 用 UM 的本地 API（带 X-Unified-Token）调 /api/script_bridge {action: configure|ping}
  3) 把收到的每一行原样落盘 + 打印，并尝试回几种可能的 ACK
"""
import json
import os
import socket
import threading
import time
import urllib.request

TOKEN = os.environ.get("UM_TOKEN", "<在此填自己的 UM token>")
BASE = "http://127.0.0.1:8126"
CFG = {"host": "127.0.0.1", "port": 24910}


def api(path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Unified-Token": TOKEN},
        method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:                             # noqa: BLE001
        body_txt = ""
        try:
            body_txt = e.read().decode("utf-8", "ignore")[:200]
        except Exception:                              # noqa: BLE001
            pass
        return {"_error": repr(e), "_body": body_txt}


LINES = []
LOCK = threading.Lock()


def serve(stop_evt):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((CFG["host"], CFG["port"]))
    srv.listen(1)
    srv.settimeout(1.0)
    print(f"[listen] {CFG['host']}:{CFG['port']}", flush=True)
    while not stop_evt.is_set():
        try:
            conn, peer = srv.accept()
        except socket.timeout:
            continue
        print(f"[conn] {peer}", flush=True)
        conn.settimeout(2.0)
        buf = b""
        try:
            while not stop_evt.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    txt = line.decode("utf-8", "ignore").strip()
                    if not txt:
                        continue
                    with LOCK:
                        LINES.append(txt)
                    print(f"[recv] {txt}", flush=True)
                    # 尝试回应: 有 id 就回 ok
                    try:
                        obj = json.loads(txt)
                        if isinstance(obj, dict) and "id" in obj:
                            ack = json.dumps({"id": obj["id"], "ok": True,
                                              "hid_connected": True}) + "\n"
                            conn.sendall(ack.encode())
                            print(f"[sent] {ack.strip()}", flush=True)
                    except Exception:              # noqa: BLE001
                        pass
        finally:
            try:
                conn.close()
            except Exception:                      # noqa: BLE001
                pass
            print("[conn closed]", flush=True)
    srv.close()


def main():
    stop_evt = threading.Event()
    th = threading.Thread(target=serve, args=(stop_evt,), daemon=True)
    th.start()
    time.sleep(0.6)

    print("\n=== GET /api/status（看 bridge 字段） ===")
    st = api("/api/status")
    if isinstance(st, dict):
        print(json.dumps(st.get("script_bridge", {}), ensure_ascii=False)[:600])

    print("\n=== configure(host=127.0.0.1, port=24910, ping=true) ===")
    r1 = api("/api/script_bridge", {"action": "configure",
                                    "host": CFG["host"], "port": CFG["port"],
                                    "ping": True})
    print(json.dumps(r1, ensure_ascii=False)[:800])

    print("\n=== ping ===")
    r2 = api("/api/script_bridge", {"action": "ping"})
    print(json.dumps(r2, ensure_ascii=False)[:800])

    print("\n=== 切 control_mode=script_bridge（若不生效再试 mouse_control_enabled） ===")
    r3 = api("/api/settings", {"control_mode": "script_bridge"})
    print(json.dumps(r3, ensure_ascii=False)[:400])
    time.sleep(1.5)

    stop_evt.set()
    th.join(timeout=3)
    print(f"\n=== 一共抓到 {len(LINES)} 行报文 ===")
    for ln in LINES[:20]:
        print("  ", ln[:300])


if __name__ == "__main__":
    main()