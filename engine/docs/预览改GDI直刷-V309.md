# 预览渲染改 GDI StretchDIBits（V309）

## 一、先定位（你要的第 2 步）

**当前链路**（`ui/preview.py`）
```
_pv_tick()            L870   自适应限帧: _ceil = 1000/(_pv_ms_ema*1.15)
                             挂机时 preview_fps_farm(默认25) 封顶
                             不可见且未挂机 -> 2Hz
_pv_render()          L1305  ① cv2.resize 1920x1080 -> 显示尺寸（AREA）
                             ② 叠加框全部用 cv2 画进同一张 img（怪框/名牌/灯泡/黄点/ROI/HUD）
                             ③ cv2.imencode(".ppm", img)      ← CPU 编码
                             ④ tk.PhotoImage(data=..., format="PPM")  ← **Tk 软解码（硬瓶颈）**
                             ⑤ canvas.itemconfigure/coords 复用同一个 image item
```
**实测每帧成本（1187×690 预览区，同一窗口）**
| 阶段 | Tk(改造前) | GDI(改造后) |
|---|---|---|
| cv2.resize AREA→LINEAR | 2.9 ms | **0.9 ms** |
| 叠加框（20 框 + HUD） | 0.2 ms | 0.2 ms |
| 3→4 通道复合 | 无 | **0.08 ms**（`cvtColor(dst=预分配)`） |
| PPM 编码 + Tk PhotoImage 解析 | **~29 ms** | **0**（不再有） |
| StretchDIBits 上屏 | 无 | **0.7 ms** |
| **合计** | **33.5 ms** | **3.5~4.0 ms** |

> 结论：瓶颈就是 `PhotoImage` 的 PPM 解析（36ns/px，1187×690 ≈ 29ms），和 `3→4 通道 paste`（5.17ms，已用 `cvtColor(dst=…)` 消掉）。

## 二、改造方案（已实施）

### 1) 新增 `ui/gdi_surface.py`
- `blit_to_hdc(hdc, bgra, x, y, w, h)`：`SetStretchBltMode(COLORONCOLOR)` + `StretchDIBits`
- `BITMAPINFOHEADER`：`biHeight = -height`（top-down，不倒立）、`biBitCount=32`（BGRA 4 字节天然对齐）、`biSizeImage=stride*h`
- `GdiSurface(hwnd)`：每次 blit `GetDC` → `StretchDIBits` → **`ReleaseDC`**（不持有 HDC，不泄漏 GDI 句柄）
- `available()`：非 Windows / 无 user32,gdi32 → False，调用方自动回退
- `blit_to_memory_dc()`：测试用（内存 DC 刷图后 `GetDIBits` 读回）

### 2) `ui/preview.py` 接线
| 位置 | 改动 |
|---|---|
| `_pv_gdi_ok()` | 首次使用时在 canvas 上 `create_window` 挂一个**纯黑子 Frame** 专用于 GDI 刷图（Tk 不在里面画东西 → 不会被 Tk 重绘擦掉，也不闪）；建失败 → `_pv_gdi_off=True` 永久回退 |
| `_pv_gdi_blit()` | `cv2.cvtColor(img, BGR2BGRA, dst=预分配buf)`（0.08ms）→ 居中目标矩形 → `StretchDIBits`（letterbox 留黑边由黑 Frame 提供） |
| `_pv_render()` | 预算阶段：GDI 时**取消挂机 12Hz 压帧**，改按 `ui.preview_fps_farm`（默认 25）；resize 用 `INTER_LINEAR`；收尾阶段走 GDI，失败自动落到原 Tk 分支 |
| `_pv_msg()` | GDI 模式下提示文字改用 Frame 内的 `Label`（canvas 文字会被子窗口盖住）；原 canvas 文字逻辑保留为 `_pv_msg_tk` |
| `_pv_close()` | `_pv_gdi_release()`：关闭 surface、销毁 Label/Frame/window item、置空缓存 |

### 3) 保留不变（你要求的三条约束）
- **叠加框全保留**：怪框/名牌/灯泡/黄点/ROI/HUD 仍是同一份 cv2 绘制进 `img`，再整帧直刷 —— 每帧只画一遍，不重复
- **鼠标/坐标校准**：主预览本来**没有**鼠标绑定（框选/标定走独立的 `_pick_*` 窗口，仍用 Tk，未改动）；`_pv_geom`（canvas↔帧映射）语义不变，测试断言画布中心 → 帧中心误差 ≤2px
- **不可见 2Hz**：`_pv_tick` 逻辑未动，测试断言不可见且未挂机时 `_pv_fps_now == 2`

## 三、改造前后对比（同一台机器、同一张卡、同一窗口）

| 指标 | 改造前（Tk） | 改造后（GDI） | 变化 |
|---|---|---|---|
| 单帧渲染耗时 | **33.5 ms** | **3.5~4.0 ms** | **↓ 8.4x** |
| 单帧 blit | — | **0.7 ms** | — |
| 目标 25Hz 实测 | 24.7 fps（CPU 113%） | **24.7 fps（CPU 53%）** | **CPU −53%** |
| 目标 60Hz 实测 | 达不到（上限 ≈30Hz） | **60.0 fps** | 上限解除 |
| 挂机预览（`preview_fps_farm=25`） | 若按 25 目标：单帧占预算 84% | **占预算 14%** | 有富余 |
| 理论帧率上限 | ≈30 Hz | **≈250 Hz**（3.97ms/帧） | — |

> 实测命令：`tools\bench_preview_render.py`（GDI 3.97ms / Tk 33.54ms）、CPU 对比脚本 25Hz：GDI 53% vs Tk 113% 单核。

## 四、验证（第 4 步）

**`tools/test_gdi_preview.py`（新增，18 项 PASS）**
```
BITMAPINFOHEADER: biSize=40 / biWidth=1920 / biHeight=-1080(top-down) / planes=1 / bpp=32
                  biSizeImage=1920*1080*4；24bpp 时 stride=((w*3+3)//4)*4 且 %4==0
内存 DC 刷图: 顶行仍红、底行仍蓝（没倒立）；113x71 逐像素一致（无斜纹/错位）
目标矩形偏移 (10,6) 生效（letterbox 定位正确）
坏输入不抛异常；无效 HWND -> ok=False、blit=False（触发回退）
源码检查: 引用 GdiSurface / 有 blit 调用 / 保留 PhotoImage 回退 / 有可用性判定
```
**`tools/test_preview_gdi.py`（新增，8 项 PASS）**
```
① GDI 生效: frames 增长、_photo 为 None（PPM 路径被绕过）
② 坐标映射: 画布中心 -> 帧 (961,539)（应 ≈960,540）
③ 窗口缩放: 目标尺寸跟随画布 (987,590) 且继续可刷
④ 不可见降频: _pv_fps_now == 2
⑤ 回退: 关掉 GDI 后 _photo 有内容（Tk 兜底可用）
```
**Tk 语义测试**（`test_preview_50fps/cost/live/warmup/roi_fallback`）显式 `_pv_gdi_off=True` 只验 Tk 路径 —— 它们断言的是 PPM 像素成本与 cover 几何，语义没变。

**全套**：94 个测试全绿 · lint `undefined name 0`
**构建**：`V309 SHA256 B9C390AFCDCB8B25` · DRY `alive=True` 无 `startup_error`

## 五、你现在能看到的
- 启动后日志多一行：`[预览] 渲染已切到 GDI StretchDIBits（32bpp BGRA 直刷，替代 Tk PPM 软解码）`
- HUD 里 `预览 xxHz` 现在能真的跑到 25（挂机）/ 50（手动调高）
- 挂机时主进程 CPU 明显下降（同样 25Hz：113% → 53% 单核）
- 若 GDI 初始化失败（极端环境），日志会打 `[预览] GDI 初始化失败，回退 Tk 渲染: …`，功能不受影响

## 六、改动文件
| 文件 | 说明 |
|---|---|
| `ui/gdi_surface.py` | **新增**：StretchDIBits 直刷、DIB 头构造、内存 DC 测试辅助 |
| `ui/preview.py` | `_pv_gdi_ok/_pv_gdi_blit/_pv_gdi_release`、预算与收尾分支、`_pv_msg` 分流 |
| `tools/test_gdi_preview.py` | **新增**：DIB 对齐/方向/偏移/降级 |
| `tools/test_preview_gdi.py` | **新增**：GDI 端到端（刷图、映射、缩放、2Hz、回退） |
| `tools/bench_preview_render.py` | **新增**：GDI vs Tk 单帧耗时对比 |
| `tools/test_preview_{50fps,cost,live,warmup}.py`、`test_roi_fallback.py` | 各加一行 `_pv_gdi_off = True`（只验 Tk 语义） |