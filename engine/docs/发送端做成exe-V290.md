# V290：发送端做成**双击即用**的 exe（无命令行）＋ 模型先接 SM 的

## 一、发送端：一个 exe，双击就能用

**文件：`C:\Users\Administrator\Desktop\kingsman_sender.exe`**（65.9 MB，**无控制台窗口**）
也放在 `engine\kingsman_sender.exe`（同一份）。

### 界面长这样（全中文，填两个格就能跑）
```
┌ 接收端（机器人机） ─────────────────────────┐
│ IP [192.168.1.2]   端口 [24915]              │
│ （机器人机先开「接收端(本机)」，防火墙放行） │
└──────────────────────────────────────────────┘
┌ 采集来源 ────────────────────────────────────┐
│ ● 游戏窗口（推荐）      ○ 整个屏幕           │
│ 窗口标题关键字 [Game      ▾] 刷新窗口列表│
│ 裁切 x,y,w,h（留空=不裁）[            ]       │
└──────────────────────────────────────────────┘
┌ 画质 / 帧率 ─────────────────────────────────┐
│ 帧率[30▾]  JPEG质量[70▾]  缩放[1▾]            │
└──────────────────────────────────────────────┘
☑ 启动即发送（双击打开就自动开始，不用点按钮）
[▶ 开始发送]  [■ 停止]  [保存设置]
状态：发送中 · 1234 帧 · 29.9 fps · 34 KB/帧
────────────────── 日志 ──────────────────
```
- **设置自动保存**到 exe 同目录 `sender_config.json`（记事本带 BOM 也能读）
- 关掉再开，**IP/窗口/质量全部沿用**
- 连不上就**每 2 秒重试**（接收端晚点开也没关系），断开后**自动重连**
- 附 `sender_debug.log`（跟 exe 同目录）——出问题时把这文件发我

### 实测（本机环回，模拟两台机）
```
exe(自动发送, screen, scale=0.5) → 接收端 → LKVM 段 960×540
收到 25 帧，age 2.1~21.5 ms
```
真实局域网再加 1~3 ms；千兆网足够（面板裁切 ~2~4 MB/s）。

## 二、机器人机这边（KINGSMAN）

「测谎代打」页：
```
▶ 接收端(本机)   ← 双击/点一下，起 tools/lkvm_net.py recv（监听 24915）
▶ 开启测谎代打
```
状态行会显示 `帧源 LKVM=LocalKVM_Frame_v1 已连 960×540 fps=30 age=2ms` + `接收端 运行中 pid=…`

## 三、模型：现在默认就是 **SM 的**

配置已改成：
```yaml
minigame:
  yolo_model: weights/shape_trajectory_v7.onnx   # SM 的模型（已从备份恢复）
  model_kind: auto                                # auto | yolo | traj
  traj_blend: 0.35                                # 轨迹模型阻尼融合
```
`farm/minigame.py` 现在是**按模型签名自动分派**：
- 单输入 4D → YOLO 检测（`weights/star2.onnx`）
- `motion[1,3,224,320] + prior[1,2] → center[1,2]` → **SM 轨迹模型**（两帧光流 + 先验）

> 有一件事必须说清楚：**SM 里只有这一个模型，它是轨迹模型，不是 YOLO 检测器**
> （`ShapeMonitor\_internal_bigfish_v8_20261018\models\` 下只有 `shape_trajectory_v7.onnx`）。
> 它的设计前提是"已经有一个不错的先验"，所以：
>
> | 模型 | dataset 淡出段实测（鼠标-真值中位） |
> |---|---|
> | `shape_trajectory_v7.onnx`（SM，自回馈先验） | **89.2 px** |
> | `star2.onnx`（我们训的 YOLO，2 类 target/fake） | **5.1 px / <20px 88.4%** |
>
> 现在链路里**白星阶段仍走白星质心（0 px）**，SM 模型只在"白星看不见之后"接棒；
> 如果实战效果不满意，把 `yolo_model` 换回 `weights/star2.onnx` 即可（一行配置，无需改代码）。

## 四、交付

```
kingsman_sender.exe  65.9 MB  SHA256 36934F9F3DD81623   （Desktop + engine 各一份）
kingsman.exe(V290)  109.3 MB  SHA256 AAF7EA4A9EB27F14   （两处 exe 已更新）
DRY 自检 alive=True、无 startup_error · 89 测试全绿 · lint undefined name 0
```
新增/改动：
- `sender/app.py` + `sender/sender_config.json`（发送端 GUI，自动发送、自动重连、文件日志）
- `kingsman_sender.spec`（PyInstaller onefile/windowed）
- `farm/minigame.py`：**模型自动分派**（YOLO / SM 轨迹）+ `traj_blend` 阻尼
- `config/farm.yaml`：`yolo_model: weights/shape_trajectory_v7.onnx`、`model_kind: auto`、`traj_blend`
- 恢复 `weights/shape_trajectory_v7.onnx/.json`、`vision/traj_target.py`

## 五、到手使用三步（给最终用户的话）

1. **游戏机**：双击 `kingsman_sender.exe` → 填机器人机 IP → 完成（默认勾了"启动即发送"）
2. **机器人机**：打开 KINGSMAN →「测谎代打」→ **▶ 接收端(本机)** → **▶ 开启测谎代打**
3. 屏幕上出现测谎小游戏时它自己接管；结束自动恢复挂机

> 只有一处需要人工：机器人机首次监听 24915 端口时，Windows 防火墙弹窗点"允许"。
> 或者用管理员执行一次：
> `netsh advfirewall firewall add rule name="kingsman-lkvm" dir=in action=allow protocol=TCP localport=24915`