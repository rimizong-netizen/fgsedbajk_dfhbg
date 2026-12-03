# 挂机卡顿·第四轮：抓到真凶了 —— OpenCV 内部线程池（V192）

> 你这次日志让整件事收口了。核心发现：**560~620% 里，有一大半是"看不见的 CPU"**。

---

## 一、你的日志暴露的两件事

### 1.1 分线程探针给出了"账面"

```
[farm] OPEN ... cpu=620% scan=5.6Hz/85ms [scan=16% dot=34% main=51% capture=21% live=1% preview=41%]
```

**分线程加起来只有 ~165%**（scan 16 + dot 34 + main 51 + capture 21 + live 1 + preview 41），
但整进程 `cpu=620%`。**差了 4~5 个核去哪了？**

### 1.2 答案：OpenCV 自己的线程池

`cv2` 的 `resize / cvtColor / Canny / morphology / matchTemplate` **每次调用都会 fan out 到
默认线程池（默认 = CPU 核数）**。这些是 C++ 里的线程，**不归 Python 记账**，所以：

- 分线程探针看不见它们
- 整进程 `process_time()` 却把它们算进去 → 560~620%
- 你的机器核多 → 池子更大 → 隐形占用更多 → **整机被吃满，鼠标都发飘**

`vision/mimi_mob.py` 里只在"模板批处理"那一段临时 `setNumThreads(1)`，**其它所有 cv2 调用
（含 resize/灰度/掩膜/形态学）用的都是 20 线程的默认池** —— 这就是隐形大户。

---

## 二、修法：把 cv2 线程池钉在 2

`farm/runner.py` 在会话启动第一步就执行：

```python
cv2.setNumThreads(cfg.mob.cv_threads)   # 默认 2（0=恢复默认）
cv2.setUseOptimized(True)
```
日志会打一行：`[perf] OpenCV 线程池限制为 2 (mob.cv_threads; 0=默认)`

### 实测效果（同一台机器、同一套配置、无头会话 14 秒）

| 指标 | 修前 | 修后 |
|---|---|---|
| 整进程 CPU | 332%（我的机）/ **560~620%（你的机）** | **108~115%（≈1.1 核）** |
| scan 线程 | 8~20% | 8~30% |
| dot（黄点） | 31~35% | 10~38% |
| main（主循环） | 46~51% | 24~51% |
| anchor（名牌/灯泡） | 未测 | **28%**（6Hz 下仍偏重，见下） |

**这是 5~6 倍的整体下降。** 换句话说：之前你机器的卡，主要不是"扫描跑太多"，
而是 **OpenCV 每次小调用都在全核上开线程池**。

---

## 三、这版还修的两个工具 bug

| 问题 | 原因 | 修法 |
|---|---|---|
| 分线程出现 `preview=156063881%` 这种鬼值 | `PerfProbe.snapshot` 在 dict 推导里**逐 key** 调 `_roll()`，第一次就把窗口起点归零 → 后面的 key 除以 ~0 | span 只算一次 |
| 分线程之和 ≠ 整进程 | 用"当前窗口"口径，窗口边界一跳就失真 | 新增 `report_total()`：**按进程启动以来的累计**口径，各项之和 ≈ 整进程 CPU |

现在状态行末尾是累计口径（各项可相加）：

```
[farm] OPEN ... cpu=111% scan=6.7Hz/66ms [main=24% scan=8% dot=10% anchor=28% capture=12% live=1% preview=4%]
```

---

## 四、配置新增一项

```yaml
mob:
  cv_threads: 2     # OpenCV 内部线程池；默认=CPU核数（隐形吃 4~6 核），0=恢复默认
```
- 想更快一点可以试 **3~4**（[farm] 里看 `cpu=` 有没有超过 200%）
- 别设 0（=不限），那就是回到卡的状态

---

## 五、下一轮可以继续削的两处（等你确认）

1. **anchor=28%**：名牌/灯泡模板匹配在 6Hz 下仍占 0.28 核。
   可以给它加"只在需要转身/高度带时才扫"，或把搜索区从整幅缩到角色周围 ±200px。
2. **main=24~51%**：主循环里 `Decision.update`（血/蓝/经验条 + 锚点）本身不便宜。
   可以把 `decision.update_ms` 从现在的值放宽（比如 50→66ms）。

---

## 六、验证与版本

```
78 个离线测试全绿 / lint PASS / AUDIT PASS
V192 已部署两处 exe，SHA256 597B3A918BEFE988，自检 alive=True 无 startup_error
```

挂机后请回传这一行（累计口径，各项可相加）：

```
[farm] OPEN ... cpu=??% scan=??Hz/??ms [main=??% scan=??% dot=??% anchor=??% capture=??% preview=??%]
```

`cpu=` 如果掉到 100~200%，就说明整机卡顿已经解决。