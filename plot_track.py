#!/usr/bin/env python3
"""
轨迹预览工具 — 模拟跑道多圈叠加，检查粗细是否均匀。

用法:
  python plot_track.py                     # 使用 config.json
  python plot_track.py --laps 20           # 自定义圈数
  python plot_track.py --config configs/jxufe.json --laps 15
"""

import argparse
import math
import random
import sys

import matplotlib

# macOS: 优先用原生后端，fallback 到 Agg（纯文件导出，不弹窗）
try:
    matplotlib.use("MacOSX")
except Exception:
    matplotlib.use("Agg")

import matplotlib.pyplot as plt

from backend.config import load_config, load_config_preset
from backend.modes import (
    generate_track,
    _deg_per_m,
    apply_jitter,
    parse_rectangle,
    METERS_PER_DEG_LAT,
)


def simulate_laps(config, num_laps=15, seed=None):
    """模拟 N 圈跑道轨迹（与 gen_pace 逻辑一致）。"""
    if seed is not None:
        random.seed(seed)

    rw = config["random_walk"]
    bounds = parse_rectangle(rw["corners"])
    margin_m = rw.get("ellipse_margin_meters", 2)
    track_points = rw.get("ellipse_points", 200)
    jitter_meters = config.get("jitter_meters", 1.0)
    lateral_offset_m = config.get("lateral_offset_meters", 4.0)
    ellipse_ratio = rw.get("ellipse_ratio", 1.15)

    center_lat = (bounds["min_lat"] + bounds["max_lat"]) / 2
    center_lng = (bounds["min_lng"] + bounds["max_lng"]) / 2
    w_m = (bounds["max_lng"] - bounds["min_lng"]) * METERS_PER_DEG_LAT * math.cos(math.radians(center_lat))
    h_m = (bounds["max_lat"] - bounds["min_lat"]) * METERS_PER_DEG_LAT
    vertical = h_m >= w_m
    short = min(w_m, h_m) / 2 - margin_m
    long = max(w_m, h_m)
    base_R = max(short, 3)
    base_L = max(long - 2 * base_R, 5)

    # 生成一次标准跑道
    R = base_R * random.uniform(0.8, 1.0)
    L = max(long - 2 * R, 5)
    coords, _lap_dist = generate_track(bounds, R, L, track_points, vertical, ellipse_ratio, corner_cut=1.5)
    per_lat_d, per_lng_d = _deg_per_m(center_lat)

    # 状态变量（与 gen_pace 一致）
    current_offset = 0.0
    spiral_lat_offset = 0.0
    spiral_lng_offset = 0.0
    spiral_step = 0.15
    drift_sigma = lateral_offset_m / 5

    all_lats, all_lngs = [], []
    lap_lines = []

    for lap in range(num_laps):
        # 横向偏移随机游走
        current_offset += random.gauss(0, drift_sigma)
        current_offset = max(-lateral_offset_m, min(lateral_offset_m, current_offset))
        # 随机螺旋
        spiral_step_rnd = spiral_step * random.uniform(0.5, 1.5)
        if vertical:
            spiral_lng_offset += spiral_step_rnd
        else:
            spiral_lat_offset += spiral_step_rnd
        # 首圈更强交叉
        if lap == 1:
            current_offset += random.choice([-1, 1]) * random.uniform(3, 5)
        # 偶尔换方向
        if random.random() < 0.05:
            current_offset *= -1

        lap_lats, lap_lngs = [], []
        for pt in coords:
            if vertical:
                slat = pt["lat"] + spiral_lat_offset * per_lat_d
                slng = pt["lng"] + (current_offset + spiral_lng_offset) * per_lng_d
            else:
                slat = pt["lat"] + (current_offset + spiral_lat_offset) * per_lat_d
                slng = pt["lng"] + spiral_lng_offset * per_lng_d

            lat, lng = apply_jitter(slat, slng, jitter_meters)
            all_lats.append(lat)
            all_lngs.append(lng)
            lap_lats.append(lat)
            lap_lngs.append(lng)
        lap_lines.append((lap_lats, lap_lngs))

    return all_lats, all_lngs, bounds, lap_lines


def main():
    parser = argparse.ArgumentParser(description="轨迹叠加预览")
    parser.add_argument("--config", "-c", help="配置文件路径（默认 config.json）")
    parser.add_argument("--laps", "-n", type=int, default=15, help="模拟圈数（默认 15）")
    parser.add_argument("--seed", "-s", type=int, default=None, help="随机种子（不指定则每次不同）")
    parser.add_argument("--output", "-o", help="保存图片路径（不指定则弹窗显示）")
    args = parser.parse_args()

    # 加载配置
    if args.config:
        if args.config.endswith(".json") and "/" not in args.config and "\\" not in args.config:
            # 可能是 configs/ 下的预设名
            try:
                config = load_config_preset(args.config.replace(".json", ""))
            except FileNotFoundError:
                config = load_config()
        else:
            import json
            from pathlib import Path
            config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    else:
        config = load_config()

    rw = config.get("random_walk", {})
    if not rw.get("corners"):
        print("[ERROR] 配置中没有 random_walk.corners，无法生成跑道")
        sys.exit(1)

    # 模拟
    lats, lngs, bounds, lap_lines = simulate_laps(config, args.laps, args.seed)

    # 画图
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 7))

    # 左图：每圈画一条半透明线，多圈叠加看起来是粗线
    n = len(lap_lines)
    for i, (llats, llngs) in enumerate(lap_lines):
        alpha = 0.25 + 0.45 * (i / n)
        ax1.plot(llngs, llats, linewidth=2.0, alpha=alpha, color="blue")
    ax1.set_title(f"Track Preview — {args.laps} laps (lines)")
    ax1.set_xlabel("Longitude")
    ax1.set_ylabel("Latitude")
    ax1.set_aspect("equal", adjustable="datalim")
    ax1.grid(True, alpha=0.3)

    # 右图：密度热力图
    h = ax2.hist2d(lngs, lats, bins=80, cmap="hot", alpha=0.9)
    ax2.set_title(f"Track Preview — {args.laps} laps (density)")
    ax2.set_xlabel("Longitude")
    ax2.set_ylabel("Latitude")
    ax2.set_aspect("equal", adjustable="datalim")
    plt.colorbar(h[3], ax=ax2, label="Hits")

    # 统计
    lat_range = max(lats) - min(lats)
    lng_range = max(lngs) - min(lngs)
    lat_m = lat_range * METERS_PER_DEG_LAT
    lng_m = lng_range * METERS_PER_DEG_LAT * math.cos(math.radians(sum(lats) / len(lats)))
    print(f"\nLaps: {args.laps}")
    print(f"Total points: {len(lats)}")
    print(f"Field size: {lat_m:.1f}m x {lng_m:.1f}m")
    print(f"Lateral offset range: +/-{config.get('lateral_offset_meters', 4.0)}m")
    print(f"GPS jitter: +/-{config.get('jitter_meters', 1.0)}m")

    if args.output:
        fig.savefig(args.output, dpi=150, bbox_inches="tight")
        print(f"已保存: {args.output}")
    else:
        plt.show()


if __name__ == "__main__":
    main()
