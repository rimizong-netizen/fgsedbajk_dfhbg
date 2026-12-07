# assets/minigame —— 测谎（真假图形）模型目录

## 线上在用（已入库）
| 文件 | 大小 | sha256(前16) | 说明 |
|---|---|---|---|
| `shapes_target_fake_11n_final.onnx` | 10.11 MB | `860481B87D4B5F1D` | YOLO11n，静态 512×512，opset12，`names={0:'target',1:'fake'}`；150 轮长训，val: target P0.989/R0.990、fake P0.975/R0.966、mAP50-95 0.888 |

配置对应：`engine/config/farm.yaml` → `lie.model: assets/minigame/shapes_target_fake_11n_final.onnx`
（`lie.imgsz: [512,512]`，`conf: 0.2`，`min_conf: 0.25`）

## 未入库（体积原因，需本地放回）
| 文件 | 大小 | 用途 |
|---|---|---|
| `shapes_target_fake_11s.onnx` | 10.11 MB | 上一版线上模型（8 轮），回滚用 |
| `shapes_yolo11s.onnx` | 36.44 MB | camo_target 单类旧模型 |
| `shapes_opening_fp16.onnx` | 5.00 MB | UM 里的普通/妆造开启弹窗检测 |
| `um_motion_mushroom_fp16.onnx` | 5.00 MB | UM 里的蘑菇运动检测 |

排除规则见仓库根 `.gitignore` 的 `engine/assets/minigame/*.onnx`（当前模型已单独开白名单）。
取回方式：从发布包/本机 `D:\sm_train` 复制，或用 `engine/tools/re_carve_onnx.py` 从 UM 进程重新雕出。
