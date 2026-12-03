"""端到端: 我们的执行端 + 真 UM + 真测谎帧，看 UM 会不会真的下发 move_px

执行端 dry=True（不碰 KMBOX），只验证协议闭环。
"""
import json
import os
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

TOKEN = os.environ.get("UM_TOKEN", "<在此填自己的 UM token>")
BASE = "http://127.0.0.1:8126"
PORT = 24910
SHM = "LocalKVM_Frame_v1"
DS = r"D:\sm_data"
SECONDS = float(os.environ.get("E2E_SECONDS", "35"))


def api(path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Unified-Token": TOKEN},
        method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:                             # noqa: BLE001
        return {"_error": repr(e)}


def publish(stop):
    import cv2
    import numpy as np
    from tools.lkvm_writer import Writer
    files = []
    with open(os.path.join(DS, "frames.jsonl"), encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i > 4000:
                break
            r = json.loads(line)
            if r.get("cx") is not None and int(r.get("round", 0)) == 0:
                files.append(os.path.join(DS, "images", r["file"] + ".png"))
    wr = None
    i = 0
    t_end = time.time() + SECONDS
    while not stop.is_set() and time.time() < t_end:
        img = cv2.imdecode(np.fromfile(files[i % len(files)], np.uint8),
                           cv2.IMREAD_COLOR)
        i += 1
        if img is None:
            continue
        if wr is None:
            wr = Writer(SHM, max_width=1920, max_height=1080, fmt_code=1, fps=20)
        wr.push(img)
        time.sleep(0.05)
    if wr is not None:
        wr.close()


def main():
    from farm.um_bridge import UmBridgeServer

    logs = []
    srv = UmBridgeServer({"listen": f"0.0.0.0:{PORT}",
                          "panel_box": [279, 164, 924, 614]},
                         log=lambda m: (logs.append(m), print("  " + m, flush=True)),
                         pointer=None, dry=True)
    if not srv.start():
        print("执行端启动失败:", srv.last_error)
        return 1

    stop = threading.Event()
    threading.Thread(target=publish, args=(stop,), daemon=True).start()
    time.sleep(1.0)

    print("[api] configure + ping (指向我们的执行端)")
    print("  ", json.dumps(api("/api/script_bridge",
                              {"action": "configure", "host": "127.0.0.1",
                               "port": PORT, "ping": True}),
                          ensure_ascii=False)[:220])

    t0 = time.time()
    while time.time() - t0 < SECONDS:
        time.sleep(1.0)
        st = srv.status()
        print(f"  t={time.time()-t0:4.1f}s state={st['state']} "
              f"takeover={st['takeover']} moves={st['moves']} "
              f"clicks={st['clicks']} pings={st['pings']} "
              f"takeovers={st['takeovers']} ends={st['ends']} "
              f"unknown={st['unknown']}", flush=True)

    stop.set()
    time.sleep(0.5)
    st = srv.status()
    srv.stop()
    print("\n=== 最终统计 ===")
    print(json.dumps({k: st[k] for k in ("state", "moves", "clicks", "pings",
                                        "takeovers", "ends", "unknown",
                                        "last_msg")},
                     ensure_ascii=False, indent=2))
    ok = (st["pings"] >= 1 and st["moves"] >= 1)
    print("\n" + ("端到端 PASS：UM 真的连上并下发了 move_px"
                  if ok else "端到端 FAIL：没有拿到 move_px"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())