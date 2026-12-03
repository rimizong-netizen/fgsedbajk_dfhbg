# V289：双机架构下 LKVM 怎么落地 —— 游戏机只跑"发送端"，KINGSMAN 留在机器人机

## 一、我上一版把架构想错了（先认）

你们的底线是：**游戏机必须干净**（不装 KINGSMAN、不装任何注入/识别程序），
KINGSMAN + 采集卡 + KMBOX 都在机器人机。共享内存是本机对象，所以：

> ❌ 我上一条说"把 KINGSMAN 搬到游戏机" —— 违反你们的核心前提，撤回。

正确的落地方式是加一段**跨机桥**（你们记事本里那个
`SHM_COMPATIBILITY_INTERFACE_测谎的双机共享内存方案` 就是干这个的）：

```
【游戏机 A】必须干净，只跑一个最小的发送端（不注入、不读内存、不发键鼠）
   lkvm_net.py send  →  抓窗口(RGB) → JPEG → TCP

            │  局域网 TCP（默认 24915，TCP_NODELAY）
            ▼

【机器人机 B】KINGSMAN 在这台，一行代码不改
   lkvm_net.py recv  →  收 JPEG → 解码 → 写**本机** LKVM v1 段
                              ↓
   KINGSMAN  core/lkvm.py  只读本机段  →  测谎判定 → KMBOX 移动
```

这样：
- 游戏机只多一个**几 MB 的 python 进程**，只做"截自己窗口 + 发 JPEG"，风险等同录屏
- 共享内存只在机器人机内部用（协议不变，`core/lkvm.py` 不动）
- KMBOX 照旧：由机器人机经网络驱它

## 二、实测（本机环回模拟两机）

```
发送端: 960×540 JPEG q70 → 34 KB/帧 @30fps (≈1 MB/s)
接收端: LKVM 段已创建 (BGR)
KINGSMAN 读: seq=111/130 … 收到 33 帧，age 1.3~18 ms
recv 日志: 端到端≈3.1~3.4 ms
```

带宽估算（1 Gbps = 125 MB/s 上限）：

| 采集范围 | JPEG q70 单帧 | 30 fps 带宽 | 结论 |
|---|---|---|---|
| 小游戏面板 915×611 | ~60~120 KB | 2~4 MB/s | ✅ 最省，推荐 |
| 游戏窗口 1200×800 | ~150~250 KB | 5~8 MB/s | ✅ 轻松 |
| 全屏 1920×1080 | ~250~450 KB | 8~14 MB/s | ✅ 千兆够 |
| 全屏 raw BGR（不用 JPEG） | 6.2 MB | 187 MB/s | ❌ 不可行 |

所以**不需要买任何设备**，千兆网就够；延迟 3 ms（环回）+ 局域网 1~3 ms。

## 三、两台机器各一条命令

### 游戏机（A，保持干净，只跑这个）
```powershell
# 把 engine 里的两个文件拷到游戏机任意目录即可（只需 python + numpy + opencv + pywin32）
#   tools\lkvm_writer.py   （抓屏/抓窗口）
#   tools\lkvm_net.py      （发送端）
python tools\lkvm_net.py send --host <机器人机IP> --port 24915 ^
       --source window --window "Game" --crop 0,0,1200,800 ^
       --fps 30 --quality 70
# 不知道窗口标题 / 想省事：
python tools\lkvm_net.py send --host <机器人机IP> --source screen --fps 30 --quality 70 --scale 0.6
```

### 机器人机（B，KINGSMAN 所在）
```powershell
# 1) 接收端（也可以点界面「▶ 接收端(本机)」）
.venv\Scripts\python.exe tools\lkvm_net.py recv --listen 0.0.0.0:24915 --name LocalKVM_Frame_v1
# 2) KINGSMAN →「测谎代打」→ ▶ 开启测谎代打
```

界面按钮（「测谎代打」页）：
```
▶ 开启测谎代打   ■ 停止   📐 框选面板   💾 保存配置
▶ 接收端(本机)   ■ 接收端   ▶ 写入端(同机测试)
```
- **接收端(本机)** = 起 `lkvm_net.py recv`（双机场景用这个）
- **写入端(同机测试)** = 起 `lkvm_writer.py run`（只有游戏也在这台时才用）

## 四、协议细节（发送端 ↔ 接收端）

```
b"KVL1" | u32 seq | u16 w | u16 h | u64 ts_ns | u32 jpeg_len | jpeg bytes
```
- 大端、紧凑、TCP_NODELAY；接收端**按 seq 去重**，只把新帧写进 LKVM 段
- `ts_ns` 用 `perf_counter_ns()`，接收端日志会打**端到端耗时**（就是上面那个 3.1 ms）
- 发送端断开 → 接收端**不退出**，继续等重连（游戏重启不用重开）
- 接收端退出时会写 `writer_pid=0`（符合 LKVM 指南）

## 五、交付

```
V289  SHA256 BA999C8FB6B43B4A  109.3 MB（两处 exe 已更新）
DRY 自检 alive=True、无 startup_error
89 测试全绿 · lint undefined name 0
```
新增/改动：
- **`tools/lkvm_net.py`**（新）：`send`（游戏机）/ `recv`（机器人机），KVL1 帧协议
- `ui/pages_mini.py`：新增「▶ 接收端(本机)」「■ 接收端」，说明文字改成双机口径
- `config/farm.yaml`：`bridge_listen: 0.0.0.0:24915`
- `core/lkvm.py` 不变（本来就只读本机段）

## 六、防火墙/权限两条提醒

1. 机器人机首次监听会弹 Windows 防火墙授权 —— 允许"专用网络"即可；
   也可手动：`netsh advfirewall firewall add rule name="kingsman-lkvm" dir=in action=allow protocol=TCP localport=24915`
2. 两机都**用普通用户**跑（不要一边管理员一边普通，共享内存/网络 ACL 会不一致）

## 七、下一步

你在游戏机跑 `send`，机器人机点「▶ 接收端(本机)」+「▶ 开启测谎代打」，
把「测谎代打」页状态行（`age_ms` / `fps`）和 `logs\lkvm_net.log` 发我；
我据此调 `--scale` / `--quality` / `--crop` 三件套把延迟和清晰度调到你机器的最优。