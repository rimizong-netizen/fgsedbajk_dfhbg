# -*- coding: utf-8 -*-
"""Compare MIMI's source detector with Kingsman on captured frames.

This intentionally imports MIMI from its source tree and does not modify it.
It reports per-frame timing and normalized detections so missing targets and
speed differences are visible without relying on a single screenshot.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import cv2
import yaml

ROOT = Path(__file__).resolve().parents[1]
MIMI_ROOT = Path(r"C:\Users\Administrator\Desktop\MIMI")
SETTINGS = MIMI_ROOT / "dist" / "mimi_settings.json"

# MIMI uses top-level `vision.py` and `config.py`, while Kingsman uses
# packages with the same names. Import MIMI first, keep its loaded objects,
# then remove those module names before importing Kingsman.
sys.path.insert(0, str(MIMI_ROOT))
from config import Settings  # noqa: E402
from vision import GameVision, _read_image  # noqa: E402

sys.path.remove(str(MIMI_ROOT))
for _name in ("config", "vision"):
    sys.modules.pop(_name, None)
sys.path.insert(0, str(ROOT))

from vision import moblib  # noqa: E402


def load_mimi():
    raw = json.loads(SETTINGS.read_text(encoding="utf-8"))
    raw["monster_profiles"] = tuple(tuple(v) for v in raw.get("monster_profiles", ()))
    for key in (
        "roi_minimap", "roi_hp_bar", "roi_mp_bar", "roi_skill_bar", "roi_game",
        "player_color_lower", "player_color_upper", "route_points",
    ):
        if key in raw:
            raw[key] = tuple(tuple(v) if isinstance(v, list) else v for v in raw[key])
    return GameVision(Settings(**raw))


def top_peaks(response, template, limit=12):
    response = response.copy()
    th, tw = template.shape[:2]
    found = []
    for _ in range(limit):
        _mn, score, _ml, (sx, sy) = cv2.minMaxLoc(response)
        if score <= -0.999:
            break
        found.append((float(score), sx * 4, sy * 4))
        response[
            max(0, sy - th // 2):min(response.shape[0], sy + th + th // 2),
            max(0, sx - tw // 2):min(response.shape[1], sx + tw + tw // 2),
        ] = -1
    return found


def raw_peaks(vision, frame):
    roi = vision.settings.roi_game
    crop = vision._crop(frame, roi)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(
        cv2.Canny(gray, 60, 140), None, fx=0.25, fy=0.25,
        interpolation=cv2.INTER_AREA,
    )
    x1, y1, _x2, _y2 = roi
    rows = []
    for name, threshold, base in vision._monster_templates:
        best_by_oriented = []
        for flip in (False, True):
            oriented = cv2.flip(base, 1) if flip else base
            th, tw = oriented.shape[:2]
            if th > small.shape[0] or tw > small.shape[1]:
                continue
            response = cv2.matchTemplate(small, oriented, cv2.TM_CCOEFF_NORMED)
            peaks = top_peaks(response, oriented)
            best_by_oriented.append((flip, tw * 4, th * 4, peaks))
        rows.append((name, threshold, best_by_oriented))
    return rows


def mob_code(name):
    match = re.search(r"(?<!\d)(\d{4,7})(?!\d)", str(name or ""))
    return match.group(1) if match else str(name or "")


def mimi_rows(matches):
    rows = []
    for match in matches or []:
        x1, y1, x2, y2 = match["box"]
        rows.append({
            "name": str(match.get("name") or ""),
            "code": mob_code(match.get("name")),
            "center": ((x1 + x2) // 2, (y1 + y2) // 2),
            "box": (x1, y1, x2 - x1, y2 - y1),
            "score": float(match.get("score", 0.0)),
        })
    return rows


def kingsman_rows(matches):
    rows = []
    for match in matches or []:
        x, y = int(match["x"]), int(match["y"])
        w, h = int(match["w"]), int(match["h"])
        rows.append({
            "name": str(match.get("name") or ""),
            "code": mob_code(match.get("name")),
            "center": (x + w // 2, y + h // 2),
            "box": (x, y, w, h),
            "score": float(match.get("conf", 0.0)),
        })
    return rows


def row_key(row):
    return row["code"], row["center"][0] // 8, row["center"][1] // 8


def describe(rows):
    if not rows:
        return "(none)"
    return ", ".join(
        f"{row['code']}@{row['center']}={row['score']:.3f}" for row in rows
    )


def load_kingsman():
    with (ROOT / "config" / "farm.yaml").open(encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle) or {}
    return moblib.make_detector(cfg, selected_only=True, verbose=False)


def compare_frame(vision, detector, frame_path: Path, print_raw: bool):
    frame = _read_image(frame_path, cv2.IMREAD_COLOR)
    if frame is None:
        print(f"frame={frame_path} CANNOT READ")
        return False

    started = time.perf_counter()
    mimi = mimi_rows(vision.get_monster_matches(frame))
    mimi_ms = (time.perf_counter() - started) * 1000

    started = time.perf_counter()
    kingsman = kingsman_rows(detector.detect(frame))
    kingsman_ms = (time.perf_counter() - started) * 1000

    mimi_keys = {row_key(row) for row in mimi}
    kingsman_keys = {row_key(row) for row in kingsman}
    only_mimi = [row for row in mimi if row_key(row) not in kingsman_keys]
    only_kingsman = [row for row in kingsman if row_key(row) not in mimi_keys]
    print(
        f"{frame_path.name}: MIMI {len(mimi)} {mimi_ms:.1f}ms | "
        f"Kingsman {len(kingsman)} {kingsman_ms:.1f}ms"
    )
    print(f"  MIMI      {describe(mimi)}")
    print(f"  Kingsman  {describe(kingsman)}")
    if only_mimi or only_kingsman:
        print(f"  only MIMI     {describe(only_mimi)}")
        print(f"  only Kingsman {describe(only_kingsman)}")
    if print_raw:
        print("  raw boar peaks near x=160/515:")
        for name, threshold, oriented_rows in raw_peaks(vision, frame):
            if "2230102" not in name and "野猪" not in name:
                continue
            for flip, tw, th, peaks in oriented_rows:
                near_1 = [p for p in peaks
                          if abs(p[1] - 160) < 90 and abs(p[2] - 290) < 80]
                near_2 = [p for p in peaks
                          if abs(p[1] - 515) < 90 and abs(p[2] - 290) < 80]
                if near_1 or near_2:
                    print(
                        f"    {name} flip={flip} tpl={tw}x{th} thr={threshold:.2f}"
                        f" near#1={near_1[:2]} near#2={near_2[:2]}"
                    )
    return True


def main():
    args = [Path(value) for value in sys.argv[1:]]
    frames = [path.resolve() for path in args] if args else [ROOT / "frames" / "test_last.png"]
    vision = load_mimi()
    detector = load_kingsman()
    if detector is None:
        raise SystemExit("Kingsman detector failed to load")
    print(
        f"MIMI templates={len(vision._monster_templates)} | "
        f"Kingsman templates={detector.count} | frames={len(frames)}"
    )
    ok = True
    for index, frame in enumerate(frames):
        try:
            ok = compare_frame(vision, detector, frame, print_raw=len(frames) == 1) and ok
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"{frame.name}: ERROR {exc!r}")
        if index + 1 < len(frames):
            print()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
