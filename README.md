# KINGSMAN

双机结构下的**采集 → 识别 → 注入**引擎：一台机器负责画面采集与识别，另一台只负责注入与游戏运行。

```
分析机（装 KINGSMAN）                         游戏机（零软件）
┌──────────────────────────┐   采集卡/共享内存   ┌──────────────┐
│ capture(采卡) → vision   │ ───────────────►   │   游戏客户端  │
│        ↓                 │                    │              │
│ combat / nav / farm 循环 │   注入端(USB 键鼠)  │              │
└──────────────────────────┘ ───────────────►   └──────────────┘
```

## 目录

| 路径 | 说明 |
|---|---|
| `core/` | 采集卡封装、注入器(KMBOX)、共享内存帧协议(LKVM v1)、暂停闸、性能探针 |
| `vision/` | 怪物模板匹配 / YOLO、名牌与灯泡定位、小地图门禁、HUD 读数 |
| `combat/` | 目标选取、攻击框、朝向与转身、攻击节奏 |
| `nav/` | 路线执行、卡点检测、跳跃/爬梯/传送 |
| `farm/` | 主循环、运行时装配、脚本桥接(UM 桥接)、发送端 |
| `ui/` | 控制台界面（GDI 直刷预览、参数页、日志） |
| `tools/` | 基准测试、自检脚本、离线工具 |
| `docs/` | 逐版本的修复与分析记录 |
| `config/` | 设备参数 / 行为参数 / 键位（示例值，需按自己环境改） |

## 环境

- Windows 10/11，Python 3.13，`.venv` 内安装依赖：
  ```powershell
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  ```
- 采集卡走 MSMF（`config/device.yaml` 的 `capture.backend: msmf`），USB 链路建议 MJPG 1080p30
- 注入端为 KMBOX（`config/device.yaml` → `kmbox.ip/mac`，示例值请替换）

## 构建

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm kingsman.spec
# 产物: dist\kingsman.exe
```

## 运行

```powershell
.\kingsman.exe            # 图形界面
$env:KINGSMAN_DRY="1"; .\kingsman.exe     # 演练模式：只读不发键，适合验证链路
```

## 自检

```powershell
.venv\Scripts\python.exe tools\test_lint.py                  # 静态检查
.venv\Scripts\python.exe tools\bench_capture_fps.py --sec 6  # 采集/发布帧率
.venv\Scripts\python.exe tools\verify_abs_repeat.py --times 3 # 注入落点可复现性
```

## 配置要点

| 键 | 含义 |
|---|---|
| `capture.size / fps / backend` | 采集分辨率、目标帧率、后端（msmf 优先） |
| `lkvm_shm.enabled / name` | 采集帧是否写入共享内存（供本机识别程序读取） |
| `kmbox.ip / mac / abs_step_px / abs_pace_ms` | 注入盒地址、绝对定位步长与节拍 |
| `mob.*` | 识别阈值、扫描频率、攻击框、站桩打 |
| `ui.preview_fps_farm` | 挂机时预览帧率上限 |

## 说明

- 仓库只包含源码与文档；模型权重、帧库、可执行文件不进仓库（用 Releases 分发）。
- 配置里的 IP/MAC 均为示例值，部署前请改成自己的。

## 资源文件（不入库说明）

为控制仓库体积，以下内容**不进 git**（本地放回即可运行）：

| 路径 | 内容 | 恢复方式 |
|---|---|---|
| engine/vision/templates/**/*.png | 怪物模板帧库 | 用工程里的标注/采集工具重新生成，或从备份解压 |
| engine/docs/**/*.png | 历史诊断截图 | 无需，仅文档配图 |
| engine/frames_label/ | 标注中间产物 | 重新标注生成 |
| engine/mob/_frames/ | 运行期帧库 | 由模板工具生成 |
| engine/server/ | 授权后端（不公开） | 本地保留 |

engine/vision/templates/monster_names.json（名字表）是文本，**已入库**。

### 本机真实参数（不进仓库）

engine/config/device.yaml 里是**示例值**。本机真实值放：

`yaml
# engine/config/device.local.yaml（已被 .gitignore 忽略）
kmbox:
  ip: 192.168.2.188
  mac: "CA5B5C53"
  host_ip: 192.168.2.100
`

core/injector.py 启动时会把它**深合并**到 device.yaml 之上，所以仓库可保持脱敏、本机可用真值。
