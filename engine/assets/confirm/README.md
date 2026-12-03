# 确认按钮模板（放这里）

引擎会在小游戏结束（`end`）后，用这些模板在 `confirm_roi` 区域做灰度模板匹配，
命中就 `abs_snap` 把光标滑过去并单击，然后复检；最多重试 `confirm_max_retries` 次。

## 怎么截（重要）

1. 让结算弹窗**停在画面上**（别点掉），在分析机 `engine` 目录执行：
   ```powershell
   .venv\Scripts\python.exe tools\snap_frame.py
   ```
   会保存到 `logs\snap_<时间>.png`，并打印分辨率（应为 **1920x1080**，与 `device.yaml` 的 `screen` 一致）。

2. 量出按钮外框（用画图/PS 的选区，或者先用 `--pad` 试裁），执行：
   ```powershell
   .venv\Scripts\python.exe tools\crop_confirm.py --in logs\snap_xxx.png --box 900,770,170,56
   ```
   - `--box x,y,w,h` 是**整帧坐标**（左上角 + 宽高）
   - 想同时留高亮态：把鼠标悬停在按钮上再抓一帧，裁成 `--name confirm_hover`
   - 工具会立刻用裁出的模板在整帧里回测，打印 **最高分与命中中心**；分数 ≥0.9 最好

3. 把文件名写进 `config/farm.yaml`：
   ```yaml
   um_bridge:
     confirm_templates:
       - assets/confirm/confirm_normal.png
       - assets/confirm/confirm_hover.png
   ```

## 裁剪注意事项

| 要点 | 说明 |
|---|---|
| 分辨率 | 必须与采集分辨率一致（1920×1080）。若弹窗是 2x 放大或采集被缩放，用 `--scale` 调整模板，或把 `device.yaml` 的采集设成同一分辨率 |
| 只截按钮本体 | 不要把按钮外的文字/边框/动画光效带进来（背景一变分数就掉） |
| 别截到鼠标指针 | 指针可能压在按钮上；先移开再截 |
| 两种状态各一张 | 普通态 + 悬停高亮态；引擎取**所有模板的最高分** |
| 不要太小 | 建议 ≥120×40；太小容易误匹配（聊天框、图标） |
| 不要压缩/改色 | 用 PNG 原样保存，不要截图后再缩放/加滤镜 |

## 相关配置（`config/farm.yaml` → `um_bridge`）

```yaml
auto_confirm_enabled: true
confirm_templates: [assets/confirm/confirm_normal.png, assets/confirm/confirm_hover.png]
confirm_threshold: 0.82          # 命中阈值（不稳可提到 0.86）
confirm_roi: [560, 520, 800, 460] # 只搜中下部；[0,0,0,0] = 全屏
confirm_timeout_ms: 2200         # 最长等待（超时也会正常恢复挂机）
confirm_max_retries: 2           # 点完复检仍在 -> 重试次数
confirm_poll_ms: 60              # 轮询间隔
confirm_min_hits: 2              # 连续命中几帧才点（防抖）
```
