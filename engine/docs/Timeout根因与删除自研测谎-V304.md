# V304：TimeoutError 的真凶找到了（接收端一起来就崩），并按你要求删掉自研测谎

## 一、`连接失败 TimeoutError` 的真正原因（一个字符导致的）

`logs\lkvm_net.log` 里躺着证据：
```
UnicodeEncodeError: 'gbk' codec can't encode character '\xab' in position 28
  File tools\lkvm_net.py, line 137, in cmd_recv
    print(f"接收端监听 {host}:{port}  发布到 LKVM «{a.name}»")
```
链条：
1. UI 点「▶ 接收端(本机)」→ 用 `.venv\python.exe tools\lkvm_net.py recv …` 拉起子进程，**stdout 重定向到日志文件**
2. Windows 下子进程 stdout 默认 **GBK**，而第一行 print 里有 `«` `»` → **编码异常**
3. 这行 print 在 `bind()+listen()` **之后** → 进程当场退出 → **端口随即关闭**
4. 游戏机发送端此刻再连 → 无监听 → 反复 `TimeoutError`

这解释了为什么"我手动起的接收端能通、你点按钮就超时"——我手动加过 `-X utf8`。

### 修复
1. `tools/lkvm_net.py`、`tools/lkvm_writer.py` 开头强制 UTF-8（`stream.reconfigure(encoding="utf-8", errors="replace")`）
2. 把所有 `« »` 换成 ASCII `< >`
3. UI 拉起子进程时加 `-X utf8` + 环境 `PYTHONIOENCODING=utf-8` / `PYTHONUTF8=1`

**验证**（用和 UI 相同的方式，不加 -X utf8、重定向 stdout）：
```
进程存活: True   443 监听: TCP 0.0.0.0:443   日志: 接收端监听 0.0.0.0:443 发布到 LKVM <LocalKVM_Frame_v1>
```

## 二、按你要求：删掉自研测谎，只留 UM 桥接 + LKVM 共享内存

### 已删除（备份在项目外）
```
D:\kingsman_removed_local_minigame_20261130_020045.zip   (10.17 MB)
```
| 删掉的 | 说明 |
|---|---|
| `farm/minigame.py` | 白星 + 轨迹/检测的本地判定 |
| `farm/minigame_service.py` | 本地测谎服务（含 `InjectorPointer`） |
| `vision/minigame_yolo.py`、`vision/traj_target.py`、`vision/kalman2d.py` | 本地识别依赖 |
| `weights/star2.onnx`、`weights/shape_trajectory_v7.onnx/.json` | 两个模型 |
| `tools/test_mini_lkvm.py`、`tools/bench_model_domain.py`、`tools/um_bridge_probe.py` | 对应测试/探针 |

### 保留下来的（就是你要的两块）
| 保留 | 作用 |
|---|---|
| `core/lkvm.py` | **LKVM v1 共享内存**：只读 attach、抗撕裂双读、自动发现、probe、`LkvmFrameSource` |
| `farm/um_bridge.py` | **UM 明文桥接执行端**：ping/start/move_px/click/release_all、坐标换算、接管时暂停挂机 |
| `tools/lkvm_net.py` | 游戏机 `send` / 机器人机 `recv`（JPEG→TCP→写本机段） |
| `tools/lkvm_writer.py` | 同机测试用的 LKVM 写入端（抓屏） |
| `tools/um_bridge_capture.py` / `um_bridge_e2e.py` / `test_um_bridge.py` | 抓协议 / 端到端自测 / 单测 |

### 代码与配置改动
- `farm/loop.py`：删掉本地测谎接线（`MinigameService`、`_mg_stop_quiet`），只启停 `um_bridge`
- `ui/pages_mini.py`：页面**重写为「UM 桥接」页**（接收端 / 自动发现 / UM 桥接 / 状态行 / 日志）
- `ui/pages.py`、`ui/app.py`：侧栏与页签名改为 **「UM 桥接」**
- `config/farm.yaml`：
```yaml
lkvm:
  auto_discover: true
  name: LocalKVM_Frame_v1
  listen: 0.0.0.0:443        # 接收端监听（发送端连这里）
  capture_fps: 60

um_bridge:
  enabled: true
  listen: 0.0.0.0:24910      # UM 的『桥接地址与端口』指这里
  panel_box: [0, 0, 0, 0]    # move_px 面板坐标 -> 屏幕坐标 的换算框（框选/填数）
  dry: false
```
> `minigame:` 段已整段删除。

## 三、现在的完整链路（就这么一套）
```
游戏机: InputHost（全屏 1920×1080 → JPEG → TCP 443）
机器人机: ①「UM 桥接」页 → ▶ 接收端(本机)   → 本机 LKVM 段 LocalKVM_Frame_v1
         ② UM：采集=共享内存(LocalKVM_Frame_v1)，控制模式=🔗挂机脚本明文桥接(127.0.0.1:24910)
         ③「UM 桥接」页 → ▶ UM 桥接            → 收 move_px → KMBOX 执行
```
- 日志里看到 `[umb] UM 已连接` 才算 UM 接上（**UM 每次操作会连一下再断，属正常**；只有真正接管时才持续保持连接并连续发 `move_px`）
- 状态行：`UM 桥接 connected · 移动 N · 点击 M · 接管 K`

## 四、交付
```
V304  SHA256 7E8CE75CEC7E12BD  109.3 MB（两处 exe 已更新）
DRY alive=True、无 startup_error · 89 测试全绿 · lint undefined name 0
侧栏页签: … 高级参数 | UM 桥接 | 挂机运行日志 | 设置
```

## 五、你接下来三步
1. 机器人机：打开 KINGSMAN →「UM 桥接」→ **▶ 接收端(本机)**（日志应是 `recv --listen 0.0.0.0:443`，且不再有 UnicodeEncodeError）
2. 游戏机：`InputHost` 填 `192.168.31.142`、端口 443 → 保存 → 开始发送（应显示"已连接接收端"）
3. UM：采集=共享内存 `LocalKVM_Frame_v1`；控制模式=🔗挂机脚本明文桥接 `127.0.0.1:24910` → 保存 → **测试连通**
   然后 KINGSMAN 点 **▶ UM 桥接**；打一局测谎看状态行 `移动 N` 是否增长