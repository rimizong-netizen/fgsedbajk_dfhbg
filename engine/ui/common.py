"""Kingsman 可视化工作台 v0.10 (Tkinter, 标准库 + 已装依赖)

页签 (对照参考项目 §13 借鉴清单, 全部接真实能力):
  运行   — 启停/时长/前置清单/配置摘要
  战斗   — 喝药/攻击节奏/跳跃走动/随机休息 (farm.yaml 保存, 注释保留)
  感知   — 角色锚点 + 怪物模板(重载/采样) + 角色定位(职业/框选名字) + 实时预览 + 地图门禁
   路线   — 地图库(新建/选图/改名/删除/导入预置) + 底图(ROI/手动框选截取)
            + 平台图编辑器(平台/绳梯/连接/起跳/下跳/站桩) + 吸附校验 + 寻路测试
  设置   — 识别周期/EMA/门禁安全参数 + 设备信息只读
  诊断   — 六路运行时开关(即时生效) + preflight/livecheck 自检 + 按键记录 + 日志导出

启动行为: 建窗 400ms 后**自动开预览捕获游戏窗口** (开箱即见画面); 无采集卡时
后台 FAIL 只进日志不弹窗; 点"启动挂机"会自动关预览释放采集卡 (见 _start)。

线程模型: UI 主线程(Tk) | farm worker(Session) | 自检 worker | 预览走 after() 主线程轮询
- worker print -> queue -> 日志窗 (窗口版 exe 无控制台)
- 预览: 挂机中直接读 session 帧与检测结果(零重复算力); 未挂机时开独立采集+决策链
"""
import base64
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import cv2
import numpy as np
import yaml

from core.capture import CaptureThread
from farm.decision import Decision
from route import RouteError, RouteMap, find_route, route_text
from core.imgio import imread_u, imwrite_u
from tools import livecheck as livecheck_tool
from tools import preflight as preflight_tool
from farm.runner import Session, load_config
from vision.anchor import WindowAnchor
from vision.extractor import Extractor
from vision.minimap import MapGate
from vision.name import NameTagDetector

APP_TITLE = "Kingsman · 游戏(怀旧服)挂机控制台"
VERSION = "v0.11 (战斗优先/站桩修复)"
COUNTER_KEYS = ("atk", "jump", "walk", "hp_pot", "mp_pot", "break", "turn")
FEATURE_KEYS = ("potion", "attack", "jump", "walk", "rest", "mob",
                "pickup", "travel", "stand_farm", "pet", "buff")
FEATURE_LABELS = {"potion": "喝药", "attack": "攻击", "jump": "跳跃",
                  "walk": "左右走动", "rest": "随机休息", "mob": "怪扫+转身",
                  "pickup": "自动拾取(点按Z)", "travel": "无怪赶路",
                  "stand_farm": "站桩打怪", "pet": "宠物自动喂食",
                  "buff": "自动加Buff"}
# 新开关默认关 (其余默认开)
FEATURE_OFF_BY_DEFAULT = ("attack", "jump", "rest", "mob", "pickup",
                          "travel", "stand_farm", "pet", "buff")
# M6b 职业 -> 攻击范围预设 (engage_range, engage_band_y) px@采集分辨率
# 选职业自动填充怪物感知页两字段, 可再手调 (麦嘟嘟: 职业下拉 + 攻击范围宽高)
JOB_LABELS = {"": "不联动", "warrior": "战士", "archer": "弓手",
              "magician": "法师", "thief": "飞侠", "pirate": "海盗"}
JOB_PRESETS = {"warrior": (130, 90), "archer": (200, 120),
               "magician": (240, 130), "thief": (150, 100), "pirate": (170, 110)}
ROI_COLORS = {"minimap": (255, 200, 0), "hp_bar": (60, 60, 230), "mp_bar": (230, 120, 60),
              "exp_bar": (60, 200, 60), "hp_text": (210, 210, 210)}
# M8a 路线编辑器 (麦嘟嘟式平台图: 底图上画平台 + 吸附边, 端点贴平台否则拒建)
RT_TOOLS = ("选择", "平台", "绳梯", "连接", "起跳", "下跳",
            "传送门", "瞬移", "站桩")
RT_EDGE_TOOLS = {"绳梯": "ladder", "连接": "walk", "起跳": "jump",
                 "下跳": "drop", "传送门": "portal", "瞬移": "teleport"}
RT_KIND_CN = {"platform": "平台", "ladder": "绳梯", "link": "连接",
              "portal": "传送门", "teleport": "瞬移", "station": "站桩"}
RT_HINTS = {
    "选择": "点元素选中 → 「删除选中」或 Del 删除",
    "平台": "按住左键水平拖出平台线 (一切边的基础)",
    "绳梯": "依次点上下两条平台各一点 (自动吸附+校验公共范围)",
    "连接": "依次点两条平台 → 只走路上/下(含斜面/台阶), 不会自动上跳; 要跳请用「起跳」",
    "起跳": "依次点 起点平台 → 目标平台 (有向): 需要上跳的地方必须用这个单独画",
    "下跳": "依次点 上层平台 → 下层平台 (严格上→下)",
    "传送门": "依次点 传送门起点平台 → 传送后目标平台 (到点按上键)",
    "瞬移": "依次点 技能起点平台 → 瞬移目标平台 (需配 teleport 键)",
    "站桩": "平台上单击 → 吸附为导航终点/驻留点",
}


def _seg_dist(px, py, x0, y0, x1, y1):
    """点到线段距离 (路线元素命中判定)"""
    dx, dy = x1 - x0, y1 - y0
    if dx == 0 and dy == 0:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))
# 保存映射: farm.yaml 已存在这些键 -> 逐键写入, 段内行内注释不丢
SAVE_KEYS = {
    "pet": ("key", "hold_ms", "interval_s", "jitter_s"),
    "buff": ("hold_ms", "slots", "keys", "cooldown", "default_cooldown"),
    "potion": ("hp_threshold", "mp_threshold", "cooldown_ms"),
    "macro": ("attack_interval_ms", "attack_jitter", "jump_every_s",
              "walk_every_s", "walk_ms", "break_every_s", "break_s",
              "attack_on_mob"),
    "safety": ("gate_bad_frames", "gate_good_frames", "min_fps", "stale_s",
               "max_ack_fail", "resume_delay_s"),
    "vision": ("ema_alpha", "update_ms"),
    "mob": ("enabled", "map", "detect_conf", "mimi_threshold", "scan_hz",
            "engage_range",
            "engage_band_y", "range_explicit", "color_dist", "flip", "turn_gap_s",
            "preset", "edge_min", "direction_lock_s", "reverse_max_distance",
            "reverse_hold_ms", "reverse_cooldown_s", "post_observe_s",
            "combat_nav_hold_s", "attack_min_mobs", "travel_skill_keys",
            "travel_skill_gap_s",
            # V104: 识别引擎 / YOLO 参数 (界面可调后必须落盘)
            "engine", "yolo_conf", "yolo_persist", "yolo_tiles",
            "yolo_min_w", "yolo_max_w", "confirm_frames",
            # 先转身再打（怪在身后也先转身；攻击方向跟随角色朝向）
            "face_first_attack"),
    "player": ("job", "conf", "offset_x", "offset_y", "enabled"),
    "minimap": ("enabled", "enforce", "threshold"),
    "route": ("enabled", "file", "snap_dist", "walk_tol",
              "hit_recent_s", "hit_settle_s", "monster_clear",
              "burst_ms", "air_ms", "air_grace_s", "tol_px", "step_timeout_s",
              "max_retries", "max_edge_fails", "penalty_cost",
              "portal_key", "teleport_key", "stuck_jump"),
    "observer": ("hp_bar_above_px", "hp_bar_height_px", "hp_bar_x_pad_px",
                 "hp_bar_min_sat", "hp_bar_min_val", "hp_bar_min_fill_ratio",
                 "death_confirm_frames", "damage_above_px", "damage_min_val",
                 "damage_min_pixel_ratio", "damage_hold_sec", "damage_x_pad_px"),
    "route_point": ("enabled", "hsv_lo", "hsv_hi", "min_area", "max_area",
                    "confirm_frames", "tol_px"),
    "buff": ("keys", "cooldown", "default_cooldown"),
    "watchdog": ("enable", "range", "timeout"),
    "autosell": ("enabled", "interval_minutes", "item_threshold", "button_threshold"),
    "task": ("enabled", "bring_window_front", "dialog_threshold",
             "button_threshold", "npc_threshold", "click_cd_s"),
    "pickup": ("mode", "tap_every_s", "release_on_monster"),
    "reconnect": ("auto_login", "record_login", "server_idx", "channel_idx",
                  "char_idx", "step_wait_s"),
}


class _QueueWriter:
    def __init__(self, q, mirror=None):
        self.q, self.mirror = q, mirror

    def write(self, s):
        if not s:
            return
        self.q.put(s)
        if self.mirror is not None:
            try:
                self.mirror.write(s)
            except Exception:
                pass

    def flush(self):
        pass


class Tip:
    """控件悬停注释 —— 鼠标停在控件上 ~0.35s 弹小提示, 移开/点击即消失。

    为什么用悬停而不是常驻文字: 战斗页有 30 个调节项, 每个都摆一行说明会把页面
    撑爆; 悬停看一眼(带"往大调/往小调的实际影响"), 平时不占地方。
    单例提示窗 (Tip._win): 任何时刻只显示一个, 移到下一个控件时旧的先收掉。
    """
    _win = None
    _after = None          # 单例定时器: 收上一个提示时要一并取消, 否则残留悬窗
    count = 0              # 建过多少个 Tip (自检用: 战斗页应 >=30)

    def __init__(self, widget, text, delay=350):
        Tip.count += 1
        self._w = widget
        self._t = str(text)
        self._d = int(delay)
        widget.bind("<Enter>", self._arm, add="+")
        widget.bind("<Leave>", self._off, add="+")
        widget.bind("<ButtonPress>", self._off, add="+")

    # ---- 显示/收起 ----
    @classmethod
    def _close(cls):
        if cls._after is not None:
            try:
                tk._default_root.after_cancel(cls._after)
            except Exception:  # noqa: BLE001
                pass
            cls._after = None
        if cls._win is not None:
            try:
                cls._win.destroy()
            except Exception:  # noqa: BLE001
                pass
            cls._win = None

    def _arm(self, _evt=None):
        Tip._close()
        try:
            Tip._after = self._w.after(self._d, self._show)
        except Exception:  # noqa: BLE001
            Tip._after = None

    def _off(self, _evt=None):
        Tip._close()

    def _show(self):
        Tip._after = None
        try:
            if not self._w.winfo_exists():
                return
            Tip._close()
            x = self._w.winfo_rootx() + 4
            y = self._w.winfo_rooty() + self._w.winfo_height() + 2
            top = tk.Toplevel(self._w)
            Tip._win = top
            top.overrideredirect(True)
            top.attributes("-topmost", True)
            tk.Label(top, text=self._t, justify="left", anchor="w",
                     background="#ffffe0", relief="solid", borderwidth=1,
                     font=("Microsoft YaHei UI", 9), wraplength=430,
                     padx=7, pady=5).pack()
            top.update_idletasks()
            w, h = top.winfo_width(), top.winfo_height()
            sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
            if x + w > sw:
                x = sw - w - 8
            if y + h > sh:                       # 下面放不下 -> 转到控件上方
                y = self._w.winfo_rooty() - h - 2
            top.geometry("+{}+{}".format(max(0, x), max(0, y)))
        except Exception as e:  # noqa: BLE001
            print(f"[tip] 悬停注释显示失败: {type(e).__name__}: {e}")
            Tip._close()

__all__ = [
    "APP_TITLE",
    "COUNTER_KEYS",
    "CaptureThread",
    "Decision",
    "Extractor",
    "FEATURE_KEYS",
    "FEATURE_LABELS",
    "JOB_LABELS",
    "JOB_PRESETS",
    "MapGate",
    "NameTagDetector",
    "ROI_COLORS",
    "RT_EDGE_TOOLS",
    "RT_HINTS",
    "RT_KIND_CN",
    "RT_TOOLS",
    "RouteError",
    "RouteMap",
    "SAVE_KEYS",
    "Session",
    "Tip",
    "VERSION",
    "WindowAnchor",
    "_QueueWriter",
    "_seg_dist",
    "base64",
    "cv2",
    "filedialog",
    "find_route",
    "imread_u",
    "imwrite_u",
    "json",
    "livecheck_tool",
    "load_config",
    "math",
    "messagebox",
    "np",
    "os",
    "preflight_tool",
    "queue",
    "re",
    "route_text",
    "simpledialog",
    "subprocess",
    "sys",
    "threading",
    "time",
    "tk",
    "ttk",
    "yaml",
]
