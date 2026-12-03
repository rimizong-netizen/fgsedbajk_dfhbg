# V219：采集 fps 只有 5.7 的真正原因（限速算法算错 + 挂机没登记满速）

> 你这次的日志已经把最后一块拼图露出来了：
> ```
> [gate] 采集 6.2fps < min_fps 10 -> 暂停注入
> [farm] ... fps=5.7 ... hold=gate ... [preview=19%]
> ```
> **预览已经降到 19%（V218 生效了），但采集 fps 还是 5.7** —— 说明不是预览抢 CPU，是**采集自己限速算错**。

---

## 一、真因（两个，都在 `core/capture.py` / `farm/runner.py`）

### ① 限速睡眠没有扣掉 `read()` 的时间 → 目标 10fps 实际只有 5.7fps

```python
now = time.monotonic()          # ← 这是"读完之后"的时间
_tgt = self._effective_fps()    # 10
_want = 1.0/_tgt - (time.monotonic() - now)   # ≈ 1/10 - 0 = 100ms
time.sleep(min(_want, 0.2))     # 再睡 100ms
```
而 MSMF 一次 `read()` 本身就要 ~75ms → 每帧 75+100 = 175ms → **5.7fps**。
门禁判据 `fps_ema >= min_fps(10)` 永远为假 → `hold=gate` → **人物原地不动**。

**修法**：睡眠要按"从**开始读**算起"的周期补足：
```python
_t_read0 = time.monotonic()
... cap.read() ...
_spend = time.monotonic() - _t_read0
_want = 1.0/_tgt - _spend
```

### ② 挂机从来没登记过"我要满速" → 被预览的 10fps 拖着

`_fps_want` 里只有 `preview: 10`（预览页不可见时省 CPU 用），
挂机线程虽然同读一条流，却**没往这个 dict 里写过任何值** → 生效的就是 10fps。
即便算法修好，挂机也只有 10fps，贴着 `min_fps` 走，稍一抖动又掉下线。

**修法**：挂机 `acquire("farm")` 之后立刻 `set_fps(None, "farm")`（None = 不限速），
关挂机时 `release("farm")` 自动清掉。

### ③ 顺带修掉一处白吃的 20ms/帧

上一版加的"无信号（纯黑）判定"里用了 `frame.mean()` / `frame.std()` **对 1080p 全帧**算，
每帧白吃 ~20ms（等于又白送 20% CPU），实测把 10fps 打成 8.4fps。
改成用已有的 1/256 采样 `frame[::16, ::16]`（120×68）算，代价可忽略。

---

## 二、离线实测（假设备，`tools/test_capture_fps.py` 5 项全过）

模拟 `read()` 固定耗 60ms：

```
=== 1) 预览限速 10fps ===
   fps_ema = 10.3      ← 修之前这里是 5.7
=== 2) 挂机登记满速后 ===
   fps_ema = 15.8      ← 立刻回升（假设备上限 ~16.7）
=== 3) 两个消费方同时存在 ===
   [OK] 预览要 10 + 挂机要满速 -> 不限制
   [OK] 两边都限速 -> 取较大值 10.0
```

---

## 三、交付

```
V219  SHA256 A7F4A62AE0033044  120 MB（两处 exe 一致）
90 个测试全绿 · lint PASS · UI 审计 0 问题 · DRY 自检 alive=True 无 startup_error
新增 tools/test_capture_fps.py（5 项）
C 盘剩 20.43 GB
```

---

## 四、你这次验证只要盯一个数

启动挂机后等 20 秒，看状态行的 `fps=`：

| 看到 | 含义 |
|---|---|
| `fps=20~30` 且 `hold=none`，出现 `[gate] 恢复注入` | **好了**，人物会走会打 |
| `fps=10~15` 且 `hold=none` | 也可以；若要更快把预览页 FPS 调低或关预览 |
| `fps` 仍 <10 | 说明设备本身没吐满帧（USB 带宽/线材/游戏机输出），这时把 `min_fps` 调到 6 可先跑起来 |

如果 `fps` 上去了但**仍然** `hold=gate`，那就只剩地图门禁本身的问题：
日志里那句 `[map] 门禁模板 227x96 与当前小地图 180x103 尺寸不符` +
`[roi] 逐图小地图裁剪 rect=(10,72,114,90)（来自 遗迹发掘地3）` 与实际
`minimap=(5,72,186,175)` 不一致 —— 底图的小地图框是旧的，到「地图诊断」页按当前画面重存一次即可。