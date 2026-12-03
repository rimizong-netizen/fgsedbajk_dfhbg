# 轨迹变乱 + 要求"瞬移到位"：move_auto 用短时长（V322）

## 一、你的两点反馈
1. **轨迹乱了** —— V321 把定位改成 `move_auto(…, 180~400ms)`，它会让光标沿贝塞尔**滑动**过去；
   而跟手时每帧都调用它 → 光标一直在"追动画"，跟随轨迹自然乱。
2. **要的是瞬移到初始位置** —— 不要滑动。

## 二、真因（用游戏机探针实测）

| 方案 | 到位精度 | 观感 |
|---|---|---|
| 裸 `move()`（瞬时） | 连发会被固件吞 → 落点随机（极差 60~200px） | ✅ 瞬移 |
| `move_auto(dur=180~400ms)` | **3/3 精确** | ❌ 可见滑动 |
| **`move_auto(dur=30~60ms)`** | **3/3 精确（(960,540) 极差 0px）** | ✅ 30~60ms 肉眼就是瞬移 |

实测数据（真实光标坐标）：
```
--- move_auto dur=30ms ---   #1 (960,540)  #2 (960,540)  #3 (960,540)
--- move_auto dur=60ms ---   #1 (960,540)  #2 (960,540)  #3 (960,540)
--- move_auto dur=100ms ---  #1/#2 (960,540)  #3 撞角(-1,-1) 仍 (960,540)
```
→ **可靠性来自"固件按帧铺开"，跟时长无关**。把时长压到 30~60ms 就既精确又瞬移。

## 三、修复（V322）
```python
# core/injector.py::abs_snap
if abs_auto_move:                     # 现在默认对所有位移启用
    _base = abs_auto_dur_ms           # 60
    _d = clamp(30, _base + max(|dx|,|dy|)/120, 120)   # 30~120ms，近瞬移
    _fire_auto(dx/gain, dy/gain, _d)
```
配置：
```yaml
abs_auto_move: true        # 用 move_auto（固件铺帧，落点确定）
abs_auto_dur_ms: 60        # 60ms 基础时长：肉眼瞬移 + 3/3 精确
abs_step_px: 3             # 阈值极小 -> 几乎所有位移都走 move_auto
abs_pace_ms: 250           # 兜底路径的分块间隔（实测 <200ms 会丢）
```
撞角仍用两组 `move_auto`（X 段 + Y 段，各 60ms）→ 约 0.2 秒顶死 `(0,0)`。

## 四、实机验证（真实坐标）
```
① 撞角后真实坐标 = (0, 0)              ✓
② 指令 (600,0) -> 实际 (600,12)  增益 1.000  ✓
③ 3 次撞角 -> (960,540)
   #1 (960,540)  #2 (960,540)  #3 (960,540)
   极差 x 0px / y 0px   ✅ 重合
```
```
103 项测试全绿 · lint undefined name 0
V322 SHA256 7EE58E4CE3192B33 · DRY alive=True 无 startup_error
```

## 五、你现在可以直接挂机
- 复用同一个探针窗口（如果关了，重跑 `game_cursor_probe.ps1` 即可）
- 想再验落点：
  ```powershell
  cd C:\Users\Administrator\Desktop\kingsman\engine
  .venv\Scripts\python.exe tools\remote_abs_calibrate.py --repeat 3
  ```
  末行应为 `极差 0, 0 px`

## 六、如果观察到的效果仍有偏差
| 现象 | 处理 |
|---|---|
| 光标"甩过头再回来" | `abs_auto_dur_ms` 60 → 40（更瞬） |
| 少数情况下落点差几十 px | `abs_auto_dur_ms` 60 → 90（更稳，但略微可见滑动） |
| 跟随时抖动 | `abs_deadband_px` 2 → 4（1~2px 抖动不再发指令） |