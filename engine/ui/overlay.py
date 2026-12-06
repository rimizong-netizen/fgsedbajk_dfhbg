"""画面标注绘制（预览用，不影响算法）

  · 真目标框：绿色
  · 假目标候选框（未选中的候选）：青色
  · 锁定目标：黄点 + 十字
  · 开关：show_boxes（全部识别框） / show_false（假目标候选框）
"""
import cv2

RED = (40, 40, 230)        # 真目标：红框
GREEN = (60, 200, 60)      # 假目标候选：绿框
GREY = (150, 150, 150)     # 弹窗框
YELLOW = (40, 210, 240)    # 锁定点
CYAN = (230, 220, 60)      # 触发命中框


def draw_boxes(frame, dets, target=None, *, show_boxes=True, show_false=True,
               trigger_box=None, trigger_label="", show_trigger=True):
    """在 frame 副本上画框；返回新帧（不修改入参）"""
    if frame is None:
        return None
    out = frame.copy()
    if show_boxes and dets:
        for d in dets:
            kind = d.get("kind", "true_shape")
            if kind == "false_shape":
                if not show_false:
                    continue
                color, tag, thick = GREEN, "fake", 2       # 假目标 = 绿色
            elif kind == "game_panel":
                color, tag, thick = GREY, "panel", 1
            elif kind == "unknown":
                color, tag, thick = GREY, "?", 1        # 未证明：灰框，不参与跟随
            else:
                color, tag, thick = RED, "true", 2         # 真目标 = 红色
            x, y, w, h = int(d["x"]), int(d["y"]), int(d["w"]), int(d["h"])
            cv2.rectangle(out, (x, y), (x + w, y + h), color, thick)
            conf = float(d.get("conf") or 0.0)
            cv2.putText(out, f"{tag} {conf:.2f}", (x + 2, max(12, y - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.42, color, 1, cv2.LINE_AA)
    # 触发模板命中框（青色）
    if show_trigger and trigger_box is not None:
        bx, by, bw, bh = int(trigger_box[0]), int(trigger_box[1]), \
            int(trigger_box[2]), int(trigger_box[3])
        cv2.rectangle(out, (bx, by), (bx + bw, by + bh), CYAN, 2)
        if trigger_label:
            cv2.putText(out, trigger_label, (bx + 2, max(12, by - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, CYAN, 1, cv2.LINE_AA)

    if target is not None:
        tx, ty = int(target[0]), int(target[1])
        cv2.circle(out, (tx, ty), 5, YELLOW, -1)
        cv2.line(out, (tx - 12, ty), (tx + 12, ty), YELLOW, 1)
        cv2.line(out, (tx, ty - 12), (tx, ty + 12), YELLOW, 1)
    return out