# V285：测谎小游戏代打已接进 KINGSMAN（LKVM 共享内存版）

只做一件事：**真假图形（测谎）小游戏**的识别 + 跟随。帧源换成 **LKVM v1 共享内存**，
执行端仍是 KMBOX。**不碰采集卡、不加任何代码路径到挂机主链路之外**。

---

## 一、新增 / 改动的文件

| 文件 | 作用 |
|---|---|
| `core/lkvm.py` | **LKVM v1 只读客户端**：64 字节头解析、双缓冲抗撕裂双读、seq 去重/回退重置、BGRA/BGR/RGB/NV12/I420/YUY2 等 11 种格式解码、`LkvmFrameSource`（后台线程 + `latest()` + `status().age_ms`） |
| `farm/minigame.py` | **判定与跟随**：白星测量（低饱和高亮 + 整块星形 + 锚点门）→ YOLO 检测（就近选点 + 跳变门 + 白核/星形二次验证）→ 保持（速度阻尼 ≤0.35s）；状态机 armed/follow/cooldown |
| `farm/minigame_service.py` | **接入层**：帧源 + runner + 挂机让位（`holds.pause("minigame")`）、`InjectorPointer`（`abs_snap` 绝对落点，失败退 `move_rel`） |
| `ui/pages_mini.py` + `ui/pages.py` + `ui/app.py` | 新增「测谎代打」页（开关 / 框选面板 / 保存配置 / 实时日志 / 状态行） |
| `tools/lkvm_writer.py` | **写入端**（跑在游戏那台机器）：PrintWindow 抓窗口客户区 → 写 LKVM 共享内存；支持 `--crop` 只传小游戏面板、`list` 列窗口 |
| `tools/test_mini_lkvm.py` | 验收：SHM 层 9 项 + 真实帧跟随误差 |
| `config/farm.yaml` | 新增 `minigame:` 段（29 个键） |

---

## 二、配置（`config/farm.yaml`）

```yaml
minigame:
  enabled: true
  lkvm_name: LocalKVM_Frame_v1   # 写入端的共享内存名
  capture_fps: 60
  panel_box: [0, 0, 0, 0]        # 0=自动找棕褐岩板；框选后写实际值
  follow_hz: 30
  deadzone_px: 3
  smooth_abs: 1.0                # 绝对定位时不平滑（平滑会滞后 +24px，实测）
  timeout_s: 30
  cooldown_s: 6
  lose_frames: 60
  predict_hold_s: 0.35
  # 白星
  star_v_min: 200
  star_s_max: 60
  star_min_area: 700
  star_fill_min: 0.33
  star_aspect_lo: 0.55
  star_aspect_hi: 1.85
  ws_gate_px: 120
  ws_gate_growth: 40
  # 检测
  yolo_model: weights/star2.onnx
  yolo_class: 0
  yolo_conf: 0.45
  yolo_imgsz: 512
  yolo_device: auto
  det_trust_conf: 0.80
  det_max_jump_px: 80
  det_persist_frames: 2
  det_white_frac: 0.15
```

---

## 三、怎么用（两步）

### 1) 游戏那台机器：启动写入端
```powershell
cd C:\Users\Administrator\Desktop\kingsman\engine
.venv\Scripts\python.exe tools\lkvm_writer.py list
.venv\Scripts\python.exe tools\lkvm_writer.py run --name LocalKVM_Frame_v1 --fps 60 ^
    --window "Game" --crop 496,193,915,613
```
- `--crop` 是**客户区坐标**（相对游戏窗口左上角），只写小游戏面板：带宽最小、无 HUD 干扰
- 不写 `--crop` 就写整个客户区
- 游戏窗口最小化/被遮挡也能抓（`PrintWindow` + `PW_RENDERFULLCONTENT`）

### 2) KINGSMAN：开「测谎代打」页
- 点 **▶ 开启测谎代打**（或直接开挂机 —— 挂机启动时会自动起这份服务）
- 面板框不用手动框（自动识别棕褐岩板）；要精确定位就点 **📐 框选面板** → **💾 保存配置**
- 日志会打印 `tgt=(x,y) src=ws|det`，状态行显示 `LKVM 已连 / fps / age_ms`

---

## 四、验收结果（`tools/test_mini_lkvm.py`）

```
① LKVM 共享内存层（9 项全过）
  attach / 头部解析 / BGR 通道顺序 / 连续 20 帧全收 /
  seq 去重 / 生产者重启(seq 回退)继续读 / 帧源线程 / age_ms
  → age_ms ≈ 54 ms 是"写入端每 1/60 秒推 + 读取线程 60Hz 轮询"的正常值

② 真实帧跟随（dataset 淡出段 240 帧）
  鼠标-真值：中位 5.1 px | <20px 88.4%
```

> 修复的关键点：**绝对定位时不做平滑**。原来 `smooth=0.45` 让光标滞后目标 1~2 帧，
> 实测把误差从 5 px 拖到 26 px；改成 `smooth_abs=1.0` 后立刻回到 5 px。

全套测试：**89 个全绿**；lint `undefined name 0`。

---

## 五、交付

```
V285  SHA256 578CFCDD79F76ABF  109.3 MB
  · C:\Users\Administrator\Desktop\kingsman\kingsman.exe        已更新 ✓
  · C:\Users\Administrator\Desktop\kingsman\engine\kingsman.exe 被一个残留句柄锁住，
    新版本另存为 kingsman.exe.V285（重启后替换即可）
DRY 自检 alive=True、无 startup_error
```

## 六、后续可调的三处

1. **写入端只传面板**（`--crop`）：面板 915×611 BGRA = 2.2 MB/帧，60fps 走共享内存无压力；
   若以后要跨机，再在写入端加 JPEG（q70 → 约 80~120 KB/帧）
2. **`panel_box` 固定**后，白星搜索和检测都只在面板内做，CPU 占用再降一档
3. 想要"绝不乱动"的保守档：把 `star_v_min: 190`、`yolo_conf: 0.55`、
   `det_trust_conf: 0.90` 一起调严（代价是淡出段更早进入"保持"）