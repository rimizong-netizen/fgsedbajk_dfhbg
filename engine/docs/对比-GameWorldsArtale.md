# 对比：game-worlds-automation（MSWA） vs 我们（kingsman）

> 采集时间：2026-11-16　·　对方仓库：https://github.com/tingwei1111/game-worlds-automation
> 已读：README.md、config.yaml、requirements.txt、docs/使用說明.md、
> auto.py（788 行）、start.py（398 行）、monitoring/monitor_plus.py（611 行）、tools/check_optimization.py（246 行）
> 源码拷到 `_ref/mswa/`（只读参考，未进我们的仓库）

---

## 0. 它是什么

| 项 | 值 |
|---|---|
| 目标游戏 | **Game Worlds（Artale 阿爾泰）** —— 与我们做的 079/083 国服怀旧服**不是一个客户端** |
| 方案 | 纯 YOLO v8 检测 + pyautogui 鼠标键盘（`ultralytics` + `torch`） |
| 规模 | 27 个文件，9 个 py，约 **2,050 行**（auto.py 788 / start.py 398 / monitor_plus 611） |
| 热度 | **169 ★ / 67 fork**，创建 2025-06-07，最后推送 2026-01-16 |
| 仓库体积 | **0.12 MB** —— 只有代码 |
| 许可证 | 无 |
| 依赖 | ultralytics、torch、torchvision、opencv、mss、pyautogui、pandas、matplotlib、seaborn、numba、joblib（重 ML 栈） |

### 关键发现：模型不在仓库里

`weights/best.pt` 和 `weights/best.onnx` 在仓库中**都只有 0.1 KB**（占位文件），
而 `docs/使用說明.md` 声称 "best.pt 6.2MB / best.onnx 12.1MB"。
→ **按仓库现状拉下来跑不起来**，必须自己训练或另外拿到权重。

---

## 1. 架构

`auto.py::start_automation` 是一个**单线程 while 循环**：

```
抓屏 (mss -> np BGR)
  -> YOLO 推理 (ultralytics, conf=0.6, iou=0.45)
  -> 每个检测算「到画面中心的距离」
  -> 按 (优先级, 距离) 排序
  -> 逐个执行动作（每轮最多 3 个）
       mob  -> moveTo(检测框中心) + press('z') -> sleep(0.5)
       item / npc / character / ui -> 只打日志
  -> 2 秒没看到 mob -> 进入「主動尋找怪物」：按住 left/right 0.3 秒、每 3 次换向、最多 10 秒
  -> cv2.imshow 预览 + waitKey(1) 读 q(暂停)/Esc(退出)
  -> sleep(scan_interval=0.1)
```

| 维度 | MSWA | 我们 |
|---|---|---|
| 形态 | **单机前台**（mss 截本机窗口，pyautogui 抢本机键鼠） | **双机**：采集卡 HDMI + KMBox Net 物理注入 |
| 引擎 | 单线程轮询循环 | 8 条线程（采集/扫怪/攻击/黄点/喝药/拾取/buff/掉线）+ 主循环 |
| UI | `cv2.imshow` 窗口 + q/Esc | Tk 10 页 GUI（控制中心/监视/预览/路线/诊断/模板/战斗/高级/日志/设置） |
| 检测 | **只有 YOLO**（ultralytics） | MIMI 模板三层校验（边缘/颜色/连续帧）+ YOLO(onnxruntime) + hybrid 融合 + 排除区 + 血条辅助 |
| 定位 | **无**（不知道角色在哪，只按画面中心算距离） | 名牌 + 头顶灯泡 + 小地图黄点，三通道互校 |
| 导航 | **无**（没怪就左右乱走 10 秒） | 平台图 + 类型化边 + A* 规划 + 颜色线 + 6 类路线审计 |
| 补给 | **无**（config 有 potion 键位，代码 0 处引用，`hp` 0 处） | 独立 50Hz 喝药线程 + latch/rearm/retry/warmup 状态机 |
| 掉线 | 无 | K2 自动登录（对话框 → 大区/频道/角色 → 回游戏） |
| 拾取 | **文档说有，代码只打日志**（`elif class_name == 'item': logger.info(...僅記錄)`） | 独立 20Hz 拾取线程 |
| 安全 | `max_runtime_hours`(2h) + pyautogui.FAILSAFE（鼠标甩角落）；config 里 `emergency_stop_corner` **0 处引用 = 没实现** | 门禁（画面丢失/模板失配立即停手）+ 看门狗 + 运行期开关 + 暂停来源 |
| 监控 | 独立进程读 psutil（CPU/内存）+ matplotlib 出图，**与 bot 无数据通道** | UI 内实时状态页（帧率/命中/喝药/攻击计数）+ 日志页 |
| 代码量 | ~2,050 行 | **27.6k 行** |
| 测试 | 4 个自检脚本（`check_optimization` 等，非断言式） | **57 个断言式测试** + `ui_smoke` |
| 配置校验 | 无（`ConfigManager` 只做 get 和默认值兜底） | `validate_config()` 区间/枚举/交叉/文件，保存后回显 |
| 崩溃自愈 | 无 | `RestartPolicy` 退避重启 |
| 启动 | 需装 torch 全栈 | onedir 热启 **0.87s** |

---

## 2. 它比我们强的地方

核心能力上**一项都没有**。值得记一笔的只有 3 个小角度：

| # | 点 | 说明 | 我们的现状 |
|---|---|---|---|
| 1 | **用 ultralytics 而不是裸 ONNX** | 训练/微调/换类直接 `YOLO(pt)`，改数据集就能重训 | 我们只吃 `best.onnx`，**要重训必须另外搭 ultralytics 环境** |
| 2 | **按类别配行为** | `detection_behavior.{mob,item,npc,ui,character}.{action,log,max_distance}` 一张表决定"看到什么做什么" | 我们硬编码分支，加新类别要改代码 |
| 3 | **按类别配距离门限** | `mob.max_distance: 200`、`item.max_distance: 150` 分别独立 | 我们只有一套 `engage_range`（420px）+ band，所有目标同一门限 |

> 另：169 ★ 说明"简单 + 能跑 + 中文文档"对传播很有用，但这跟工程质量无关。

---

## 3. 我们比它强的地方

1. **导航**：它是"没怪就左右乱走 10 秒"，我们是平台图 + A* + 6 类审计（45 张图扫出 P0 109 条）
2. **角色定位**：它完全不知道角色在哪；我们三通道互校
3. **补给**：它 `potion` 键位在 config 里躺着、代码 0 处引用 —— 低血不会喝药
4. **拾取**：它文档写"自動按鍵撿取"，代码只打日志
5. **注入方式**：它 pyautogui 抢本机键鼠（游戏必须前台），我们物理注入可后台
6. **掉线重连 / buff / AOE / 逐图参数**：它都没有
7. **工程化**：57 测试 + 配置校验 + 崩溃自愈 + 0.87s 启动，它都没有

---

## 4. 结论与可借鉴项

- **不可复用**：目标游戏不同（Artale vs 079/083），YOLO 权重是 Artale 画风；且仓库里的权重是空占位，本来也拿不到。
- **可借鉴 P2（低成本）**：
  1. **类别行为表**：把"类别 → 动作 / 距离 / 是否记日志"外置到 `config/farm.yaml`，
     以后加"捡特定物品 / 打特定怪 / 绕开 NPC"不用改代码。
  2. **分类距离门限**：现在所有目标共用 `engage_range`，可按 mob / item / npc 分设。
  3. **保留一条 ultralytics 重训路径**：写个 `tools/train_yolo.py`（可选依赖），
     说明"用 pt 训 → 导出 onnx → 我们直接吃"，避免重训时从零搭环境。
- **不建议学**：单线程轮询循环、`cv2.imshow` 当 UI、torch 全栈依赖、文档与实现不符。

---

## 5. 六个功能逐条判定（能不能借鉴）

### ① 战斗逻辑 —— ❌ 不借鉴（我们是超集）

对方 `auto.py:274-321 perform_action`：

```python
max_distance = self.config.get(f'detection_behavior.{class_name}.max_distance', 200)
if detection.distance_from_center > max_distance:
    return False
pyautogui.moveTo(abs_x, abs_y, duration=0.1)
if attack_method == 'key':
    pyautogui.press(attack_key)
time.sleep(self.config.get('detection_behavior.mob.attack_delay', 0.5))
```

本质：**把鼠标移到怪身上 → 按一次攻击键 → 睡 0.5 秒**。每轮最多 3 个动作（`actions_this_cycle >= 3 break`）。

我们的 [combat/controller.py](../combat/controller.py)：
目标锁 + 获取帧数 + 丢失帧数 + 朝向锁 + 转身保护窗 + 反向退步（`reverse_hold_ms`）
+ 接近步（`approach_step_interval_s`）+ 站桩打（`stand_and_attack`）+ 打不着释放
（`tick_unreachable`）+ AOE（`aoe_min_mobs`）+ 攻击间隔抖动（`attack_jitter`）+ 击杀确认
（血条消失 N 帧 + 伤害数字）+ 换目标立刻打（`lock_serial`）。

对方那套"移鼠标+按一下+睡 0.5s"在割草场景里就是**每秒 2 下**，我们现在是 20Hz 攻击线程 +
300ms 间隔 + 抖动。**没有可抄的东西**。

唯一微弱的点：**按类别分设距离门限**（mob 200 / item 150）。但只有在"能检测物品"时才有意义 —— 见 ②。

---

### ② 智能物件侦测 —— ⚠️ 概念可借，模型必须自训

对方的配置表（`config.yaml:105-127`）是这个项目里**唯一真正值得抄的设计**：

```yaml
detection_behavior:
  mob:  {action: attack, log: true, max_distance: 200, attack_delay: 0.5}
  item: {action: ignore, log: true, max_distance: 150}
  npc:  {action: ignore, log: true, interaction_delay: 1.0}
  ui / character / environment: {action: ignore}
```

"检测出什么 → 做什么"整张表外置，加类别不改代码。**我们现在是硬编码**：
只有怪（`mob`）和角色（名牌/灯泡），拾取是**盲按 pickup 键**（定时按，不看地上有没有东西）。

**但**：它的模型是 6 类（mob/item/npc/ui/character/environment），权重不在仓库
（`best.pt`/`best.onnx` 都是 0.1KB 占位），而且画风是 Artale。要在 079/083 上做"检测物品"，
等于**从零建数据集 + 标注 + 训练 + 导出 onnx**，这是一件独立工程（不是抄几行代码）。

**建议拆两步**：
- **P2（先做，~120 行）**：把"类别 → 行为 / 距离 / 日志"表外置到 `config/farm.yaml`，
  先只接 `mob`，预留 `item/npc` 挂接点。将来有模型，配置一填就生效。
- **P3（后置）**：收集物品截图 → 训练小模型 → 导出 onnx → 接进 `vision/moblib.py` 的引擎选择。
  收益：拾取从"盲按"变成"看见才按"，少按空键、少漏捡。

---

### ③ 主动找怪 —— ✅ 可借"触发条件"，实现要用我们的平台图

对方 `auto.py:323-336`：

```python
time_since_last_mob = time.time() - self.last_mob_detection_time
return time_since_last_mob > search_delay          # 默认 2 秒
```

然后 `_horizontal_search`：按住 left/right **0.3 秒**、每 3 次换向、最多 10 秒、可选回原位。
就是"没怪 → 左右乱蹭"。

我们已有：导航巡逻点序（`p0@23 → p0@63 → p1@76 …`）+ `travel_due()`
（射程内无怪就轮流放赶路技能）+ 看门狗（位移<阈值 → 随机跳/走）。**比它强得多**。

**真正缺的一块**：巡逻点附近**长时间没怪**时，没有"换片区"的判断 —— 看门狗只管"卡住了"，
不管"这片没怪了"。它的 `no-mob timeout` 思路正好补这个洞。

**建议**：加 `route.no_mob_timeout_s`（默认 0=关，建议 45s）：连续 N 秒无怪 → 让导航
**沿平台图跳到下一个巡逻点**（不是左右乱按），并避开刚判定"没怪"的平台。
约 60 行，落在 `farm/loop.py` + `nav/executor.py`。中等价值（换图/打偏时很有用）。

---

### ④ 优先级系统 —— ✅ 可借，但我们有更好玩的东西

对方 `auto.py:264-272`：

```python
priority_map = {name: i for i, name in enumerate(cfg.get('automation.priority_targets', []))}
sort_key = lambda d: (priority_map.get(d.class_name, 999), d.distance_from_center)
```

就是"配置里排前面的类别优先，同类按离画面中心距离"。

我们 `combat/controller.py::select_target` 是：**交战线内 + 朝向侧 + 曼哈顿最近**。
有朝向门控（它没有），但**没有可配置优先级**。

注意一个差异：它的"优先级"是**类别**级（mob 永远比 item 优先）；
而我们需要的是**怪种**级 —— 我们 MIMI 引擎**能给出怪名**（野猪 / 幼魔精灵 / 黑斧木妖），
它做不到（YOLO 只有一个 mob 类）。

**建议**：加 `mob.kill_first: [黑斧木妖]`（优先打威胁大的怪），在 `select_target`
排序键里插一档：`(是否优先怪种, 是否同层, 距离)`。约 50 行。
价值：想"先清远程怪/先打会推人的"时有用，其余场景现状够用。

---

### ⑤ 性能监控 —— ✅ 值得补，成本最低

对方 `auto.py:106-132 PerformanceMonitor`：

```python
def update_fps(self):                 # 1 秒窗口的帧计数
def record_detection_time(self, t):   # 环形保留最近 100 次
    if len(self.detection_times) > 100: self.detection_times.pop(0)
def get_avg_detection_time(self):     # 只算平均
```

我们已有（比它全）：`farm/loop.py::_status()` 每 10 秒打**圈速 Hz** + 4 段累计耗时
（`_sec["dbg"/"vis"/"combat"/"nav"]`）+ 全部计数器；监视页有 门禁分 / fps / 圈速 / HP·MP 条 / 计数器。

**我们缺的正好是它有的那点**：**单次检测耗时分布**。现在我们只能看 `_sec` 累计，
查不出"某次扫描花了 300ms"这种毛刺。

**建议**：`combat/controller` 的扫描线程里加环形缓冲（最近 200 次），
算 **p50 / p95 / 最大 / 扫描帧率 / 背压丢帧数**，显示在监视页「判定指标」里。
约 60 行。**这是六个功能里性价比最高的一个** —— 排查"为什么打不到怪"直接受益。

---

### ⑥ 增强监控 —— ⚠️ 概念可借，实现要重做（它那套跟 bot 是断的）

对方 `monitor_plus.py`（611 行）：独立进程 → `psutil` 找 Game 进程 → 读 CPU/内存
→ `SystemSnapshot` 历史 → `PerformanceAnalyzer` 告警 → JSON 归档 → matplotlib 出折线图。

**关键事实**：它跟 bot **零连接** —— 全文件 `bot` 出现 **0 次**、`auto.py` 出现 **0 次**。
也就是说它根本不知道 bot 在打什么怪、命中多少、帧率多少；它只是一个"系统资源看板"。

**值得借的是两个概念，不是它的代码**：
1. **趋势曲线**：最近 60 点画折线（FPS / 圈速 / 扫描耗时 / HP%）。
   我们能画 —— Tk `Canvas.create_line` 就够，**不需要 matplotlib**（它为了画图拖了 pandas+seaborn+numba 一堆依赖）。
2. **资源占用**：本进程 CPU / 内存 / 线程数。判断"是不是机器带不动"
   （灌机时扫描线程 + 采集线程 + 攻击线程同时跑，CPU 打满是常见根因）。
   取法：`psutil`（要加依赖）或 `pywin32`（**我们已经有**，`GetProcessMemoryInfo`/`GetProcessTimes`）。

**建议**：**同进程内**做，在监视页加一张「趋势」卡片：3 条折线（圈速、扫描 p95、HP%）
+ 一行资源（CPU%/内存 MB/线程数），60 点环形缓冲。约 150 行，无新依赖。
价值：中等 —— 掉帧、卡顿、越跑越慢这类问题，有曲线才看得见。

---

### 汇总

| # | 功能 | 判定 | 借什么 | 预估 | 价值 |
|---|---|---|---|---|---|
| ① | 战斗逻辑 | ❌ 不借 | 无（我们是超集） | 0 | — |
| ② | 智能物件侦测 | ⚠️ 分两步 | **类别行为表外置**（先做骨架） | ~120 行 | 中（建模后高） |
| ③ | 主动找怪 | ✅ 借触发条件 | `no_mob_timeout_s` → 按平台图换片区 | ~60 行 | 中 |
| ④ | 优先级系统 | ✅ 借思路 | `mob.kill_first` 怪种优先（它做不到，我们能） | ~50 行 | 中低 |
| ⑤ | 性能监控 | ✅ **最值得** | 扫描耗时 p50/p95/背压丢帧 | ~60 行 | **高** |
| ⑥ | 增强监控 | ⚠️ 重做 | 趋势曲线 + 进程资源（同进程，Tk Canvas） | ~150 行 | 中 |

**推荐落地顺序**：⑤ → ③ → ④ → ②（骨架）→ ⑥。前三个合计约 170 行，一天内能做完且都有实测价值。

---

## 附：本次读取的对方源码（只读）
`_ref/mswa/`：README.md、config.yaml、requirements.txt、auto.py、start.py、
monitoring/monitor_plus.py、tools/check_optimization.py、docs/使用說明.md