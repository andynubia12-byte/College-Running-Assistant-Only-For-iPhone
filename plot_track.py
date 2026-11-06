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
from itertools import groupby
import sys

from backend.config import load_config, load_config_preset
from backend.modes import METERS_PER_DEG_LAT, _pace_lat_lng, _pace_outline, pace_geometry, pace_samples


def simulate_laps(config, num_laps=15, seed=None):
    """用运行时的轨迹采样器模拟多圈。"""
    if seed is not None:
        random.seed(seed)
    g = pace_geometry(config)
    outline, distances = _pace_outline(g)
    lap_lines = []
    for lap, samples in groupby(pace_samples(g, outline, distances), key=lambda sample: sample[0]):
        if lap >= num_laps:
            break
        points = [_pace_lat_lng(g, x + dx, y + dy) for _, (x, y), (dx, dy) in samples]
        lap_lines.append(tuple(zip(*points)))
    lats = [lat for lap_lats, _ in lap_lines for lat in lap_lats]
    lngs = [lng for _, lap_lngs in lap_lines for lng in lap_lngs]
    return lats, lngs, lap_lines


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

    if args.laps < 1:
        parser.error("--laps 必须大于零")

    import matplotlib

    if args.output:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    lats, lngs, lap_lines = simulate_laps(config, args.laps, args.seed)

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
    print(f"Track extent: {lat_m:.1f}m x {lng_m:.1f}m")

    if args.output:
        fig.savefig(args.output, dpi=150, bbox_inches="tight")
        print(f"已保存: {args.output}")
    else:
        plt.show()


if __name__ == "__main__":
    main()
