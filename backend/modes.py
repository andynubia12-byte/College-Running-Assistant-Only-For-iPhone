#!/usr/bin/env python3
"""三种定位模式的轨迹生成逻辑"""

import asyncio
import math
import random
import time

METERS_PER_DEG_LAT = 111320.0


# ==================== 坐标工具函数 ====================


def apply_jitter(lat, lng, jitter_meters):
    """在坐标上施加随机抖动，模拟真实 GPS 误差"""
    if jitter_meters <= 0:
        return lat, lng
    dlat = random.uniform(-jitter_meters, jitter_meters) / METERS_PER_DEG_LAT
    dlng = random.uniform(-jitter_meters, jitter_meters) / (METERS_PER_DEG_LAT * math.cos(math.radians(lat)))
    return lat + dlat, lng + dlng


def parse_rectangle(corners):
    """从四个角提取矩形边界"""
    lats = [p["lat"] for p in corners.values()]
    lngs = [p["lng"] for p in corners.values()]
    return {"min_lat": min(lats), "max_lat": max(lats), "min_lng": min(lngs), "max_lng": max(lngs)}


# ==================== 配速跑道 (pace) ====================


def _deg_per_m(lat):
    """每米对应的经纬度偏移量"""
    return 1.0 / METERS_PER_DEG_LAT, 1.0 / (METERS_PER_DEG_LAT * math.cos(math.radians(lat)))


def _offset(lat, lng, dlat_m, dlng_m):
    """从 (lat, lng) 偏移 (dlat_m, dlng_m) 米"""
    dlat_d, dlng_d = _deg_per_m(lat)
    return {"lat": lat + dlat_m * dlat_d, "lng": lng + dlng_m * dlng_d}


def generate_track(bounds, R, L, track_points, vertical, ellipse_ratio=1.15, corner_cut=1.5):
    """
    生成跑道点序列：两个半椭圆弧 + 两条直道。

    corner_cut: 弯道向内收缩量 (m)，模拟真人跑弯道时自然切角。
    ellipse_ratio > 1 → 拉长的椭圆跑道，比正圆更接近真实操场。
    vertical=True 表示直道沿经线（上下），弧线在纬线方向。

    弧线加入低频正弦扰动（「手抖」效果），直道加入轻微蛇形偏移。
    """
    center_lat = (bounds["min_lat"] + bounds["max_lat"]) / 2
    center_lng = (bounds["min_lng"] + bounds["max_lng"]) / 2

    # 椭圆半轴：弯道往里收 corner_cut
    rx = max(R * ellipse_ratio - corner_cut, 1)   # 长半轴（弧线伸展方向）
    ry = max(R - corner_cut, 1)                    # 短半轴

    if vertical:
        half_L = L / 2
        top_center = {"lat": center_lat + half_L * _deg_per_m(center_lat)[0], "lng": center_lng}
        bot_center = {"lat": center_lat - half_L * _deg_per_m(center_lat)[0], "lng": center_lng}
    else:
        half_L = L / 2
        top_center = {"lat": center_lat, "lng": center_lng + half_L * _deg_per_m(center_lat)[1]}
        bot_center = {"lat": center_lat, "lng": center_lng - half_L * _deg_per_m(center_lat)[1]}

    # 弧周长用椭圆近似: π * (3*(rx+ry) - sqrt((3*rx+ry)*(rx+3*ry)))
    h = ((rx - ry) / (rx + ry)) ** 2 if (rx + ry) > 0 else 0
    half_ellipse = math.pi * (rx + ry) * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h))) / 2
    straight = L
    total = 2 * half_ellipse + 2 * straight

    n_circle = max(int(track_points * half_ellipse / total), 3)
    n_straight = max(int(track_points * straight / total), 2)
    while 2 * n_circle + 2 * n_straight < track_points:
        n_circle += 1

    coords = []

    # 弯道扰动参数（多重频率叠加）
    wobble_phase = random.uniform(0, 2 * math.pi)
    arc_jitter = R * 0.008        # 每个弧点的随机抖动 (~30cm)

    def ellipse_arc_points_xy(center, start_deg):
        """生成带多重扰动的椭圆弧点。"""
        nonlocal wobble_phase
        for j in range(n_circle):
            a = math.radians(start_deg + 180 * j / n_circle)
            # 三重频率叠加的半径扰动
            wobble = 1 + 0.015 * math.cos(a + wobble_phase) + 0.01 * math.cos(3 * a + wobble_phase * 1.7) + 0.005 * math.cos(5 * a + wobble_phase * 2.3)
            ex = rx * wobble * math.sin(a)
            ey = ry * wobble * math.cos(a)
            # 微小随机抖动
            ex += random.uniform(-arc_jitter, arc_jitter)
            ey += random.uniform(-arc_jitter, arc_jitter)
            coords.append(_offset(center["lat"], center["lng"], ex, ey))

    def straight_points_xy(fr, to):
        """生成多波蛇形直道点（模拟真人跑不直）。"""
        wave_count = random.randint(3, 5)               # 3~5 个波浪
        wave_amp = 0.4 + random.random() * 0.5           # 振幅 0.4~0.9m
        for j in range(n_straight):
            frac = j / n_straight
            # 多波叠加
            snake = wave_amp * (0.7 * math.sin(frac * math.pi * 2 * wave_count + wobble_phase) + 0.3 * math.sin(frac * math.pi * 5 + wobble_phase * 2))
            lat_mid = fr["lat"] + (to["lat"] - fr["lat"]) * frac
            lng_mid = fr["lng"] + (to["lng"] - fr["lng"]) * frac
            if vertical:
                coords.append(_offset(lat_mid, lng_mid, 0, snake))
            else:
                coords.append(_offset(lat_mid, lng_mid, snake, 0))

    # 逆时针：下半椭圆弧(左→右) → 右直道(下→上) → 上半椭圆弧(右→左) → 左直道(上→下)
    ellipse_arc_points_xy(bot_center, 180)
    right_bot = coords[-1]
    right_top = _offset(top_center["lat"], top_center["lng"], 0, rx)
    straight_points_xy(right_bot, right_top)
    ellipse_arc_points_xy(top_center, 0)
    left_top = coords[-1]
    left_bot = _offset(bot_center["lat"], bot_center["lng"], 0, -rx)
    straight_points_xy(left_top, left_bot)

    return coords, total


async def gen_pace(config, stop_event):
    """
    配速跑道轨迹生成器（增强版）。

    真实特征：
    - 椭圆跑道（非正圆）
    - 弯道低频扰动（「手抖」弧线）
    - 直道蛇形偏移
    - 变速配速（±15% 随机波动）
    - 每圈横向漂移（随机游走）
    - 螺旋累进（中心缓慢偏移）
    - 首圈终点与起点交叉（约 3m）
    """
    rw = config["random_walk"]
    bounds = parse_rectangle(rw["corners"])
    pace_min_per_km = rw.get("pace_min_per_km", 5.0)
    duration = rw.get("duration_seconds", 1800)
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

    speed_ms = 1000.0 / (pace_min_per_km * 60.0)

    # ====== 生成一次标准跑道 ======
    R = base_R * random.uniform(0.8, 1.0)
    L = max(long - 2 * R, 5)
    coords, lap_dist = generate_track(bounds, R, L, track_points, vertical, ellipse_ratio, corner_cut=1.5)
    step_dist = lap_dist / track_points
    point_interval = lap_dist / speed_ms / track_points

    per_lat_d, per_lng_d = _deg_per_m(center_lat)

    info = {
        "pace_min_per_km": pace_min_per_km,
        "speed_ms": speed_ms,
        "base_R": base_R,
        "base_L": base_L,
        "margin_m": margin_m,
        "duration": duration,
        "lateral_offset_m": lateral_offset_m,
        "R": R,
        "L": L,
        "lap_dist": lap_dist,
    }

    yield None, info  # 第一个 yield 返回元数据

    # ====== 状态变量 ======
    current_offset = 0.0       # 横向偏移 (m)
    spiral_lat_offset = 0.0    # 螺旋累进 — 纬度方向 (m)
    spiral_lng_offset = 0.0    # 螺旋累进 — 经度方向 (m)
    spiral_step = 0.15         # 每圈螺旋步长 (m)
    drift_sigma = lateral_offset_m / 5
    # 渐变配速：模拟真实跑步中先慢后快或波浪式变速
    pace_factor = 1.0          # 当前配速系数
    pace_drift = 0.015         # 每圈配速漂移量

    tick = 0
    total_dist = 0.0
    t_start = time.time()
    t_end = t_start + duration
    total = track_points
    i = 0
    lap_count = 0

    while time.time() < t_end:
        if stop_event.is_set():
            break

        if i == 0 and tick > 0:
            # 每圈开始
            lap_count += 1
            # 横向偏移随机游走
            current_offset += random.gauss(0, drift_sigma)
            current_offset = max(-lateral_offset_m, min(lateral_offset_m, current_offset))
            # 随机螺旋累进（步长和方向有微小随机）
            spiral_step_rnd = spiral_step * random.uniform(0.5, 1.5)
            if vertical:
                spiral_lng_offset += spiral_step_rnd
            else:
                spiral_lat_offset += spiral_step_rnd
            # 渐变配速：每圈缓慢漂移，模拟先加速后减速
            pace_factor += random.gauss(0, pace_drift)
            pace_factor = max(0.82, min(1.18, pace_factor))
            # 首圈结束后：制造更明显的起点交叉（蝴蝶结）
            if lap_count == 1:
                current_offset += random.choice([-1, 1]) * random.uniform(3, 5)
            # 偶尔大幅换方向
            if random.random() < 0.05:
                current_offset *= -1

        pt = coords[i]

        # 横向偏移 + 螺旋累进
        if vertical:
            shifted_lat = pt["lat"] + spiral_lat_offset * per_lat_d
            shifted_lng = pt["lng"] + (current_offset + spiral_lng_offset) * per_lng_d
        else:
            shifted_lat = pt["lat"] + (current_offset + spiral_lat_offset) * per_lat_d
            shifted_lng = pt["lng"] + spiral_lng_offset * per_lng_d

        lat, lng = apply_jitter(shifted_lat, shifted_lng, jitter_meters)
        tick += 1
        total_dist += step_dist
        i = (i + 1) % total

        # 变速配速：趋势 + 微小抖动
        pace_now = pace_factor * random.uniform(0.93, 1.07)
        yield (lat, lng, tick, total_dist, step_dist, point_interval * pace_now), None

        await asyncio.sleep(point_interval * pace_now)

        pt = coords[i]
        lat, lng = apply_jitter(pt["lat"], pt["lng"], jitter_meters)
        tick += 1
        total_dist += step_dist
        i = (i + 1) % total

        yield (lat, lng, tick, total_dist, step_dist, point_interval), None

        await asyncio.sleep(point_interval)

    # 最终状态
    elapsed = time.time() - t_start
    yield None, {"done": True, "tick": tick, "total_dist": total_dist, "elapsed": elapsed}


# ==================== 随机游走 (random_walk) ====================


def random_position_in_bounds(bounds):
    """矩形内均匀随机取点"""
    return {
        "lat": random.uniform(bounds["min_lat"], bounds["max_lat"]),
        "lng": random.uniform(bounds["min_lng"], bounds["max_lng"]),
    }


def step_position(curr, direction_deg, speed_ms, interval_s, bounds):
    """
    执行一个 tick 的移动。返回 (next_pos, new_direction)。
    碰到边界时镜面反射方向。
    """
    step_m = speed_ms * interval_s
    dlat_per_m = 1.0 / METERS_PER_DEG_LAT
    dlng_per_m = 1.0 / (METERS_PER_DEG_LAT * math.cos(math.radians(curr["lat"])))

    d_rad = math.radians(direction_deg)
    next_pos = {
        "lat": curr["lat"] + step_m * math.cos(d_rad) * dlat_per_m,
        "lng": curr["lng"] + step_m * math.sin(d_rad) * dlng_per_m,
    }
    new_dir = direction_deg

    hit_lat = False
    hit_lng = False
    if next_pos["lat"] < bounds["min_lat"]:
        next_pos["lat"] = bounds["min_lat"] + (bounds["min_lat"] - next_pos["lat"])
        hit_lat = True
    elif next_pos["lat"] > bounds["max_lat"]:
        next_pos["lat"] = bounds["max_lat"] - (next_pos["lat"] - bounds["max_lat"])
        hit_lat = True

    if next_pos["lng"] < bounds["min_lng"]:
        next_pos["lng"] = bounds["min_lng"] + (bounds["min_lng"] - next_pos["lng"])
        hit_lng = True
    elif next_pos["lng"] > bounds["max_lng"]:
        next_pos["lng"] = bounds["max_lng"] - (next_pos["lng"] - bounds["max_lng"])
        hit_lng = True

    if hit_lat:
        new_dir = -new_dir
    if hit_lng:
        new_dir = 180 - new_dir

    return next_pos, new_dir % 360


async def gen_random_walk(config, stop_event):
    """
    随机游走轨迹生成器。
    每次迭代 yield (lat, lng, tick, total_dist, point_interval)，供调用方发送定位。
    """
    rw = config["random_walk"]
    bounds = parse_rectangle(rw["corners"])
    speed_ms = rw["speed_ms"]
    dir_stddev = rw["direction_change_stddev"]
    duration = rw.get("duration_seconds", 600)
    point_interval = config.get("point_interval", 0.05)
    jitter_meters = config.get("jitter_meters", 3.0)
    midpoint_prob = config.get("midpoint_probability", 0.15)

    pos = random_position_in_bounds(bounds)
    direction = random.uniform(0, 360)

    info = {
        "bounds": bounds,
        "speed_ms": speed_ms,
        "dir_stddev": dir_stddev,
        "duration": duration,
        "point_interval": point_interval,
    }
    yield None, info

    tick = 0
    total_dist = 0.0
    t_start = time.time()
    t_end = t_start + duration

    while time.time() < t_end:
        if stop_event.is_set():
            break

        prev_pos = dict(pos)
        pos, direction = step_position(pos, direction, speed_ms, point_interval, bounds)
        direction += random.gauss(0, dir_stddev)
        direction %= 360

        total_dist += math.hypot(
            (pos["lat"] - prev_pos["lat"]) * METERS_PER_DEG_LAT,
            (pos["lng"] - prev_pos["lng"]) * METERS_PER_DEG_LAT * math.cos(math.radians(pos["lat"])),
        )

        insert_mid = random.random() < midpoint_prob
        lat_j, lng_j = apply_jitter(pos["lat"], pos["lng"], jitter_meters)
        tick += 1

        yield (lat_j, lng_j, tick, total_dist, point_interval, None), None

        if insert_mid:
            await asyncio.sleep(point_interval * 0.5)
            mlat = (prev_pos["lat"] + pos["lat"]) / 2
            mlng = (prev_pos["lng"] + pos["lng"]) / 2
            mlat, mlng = apply_jitter(mlat, mlng, jitter_meters)
            tick += 1
            yield (mlat, mlng, tick, total_dist, point_interval, None), None

        await asyncio.sleep(point_interval)

    elapsed = time.time() - t_start
    yield None, {"done": True, "tick": tick, "total_dist": total_dist, "elapsed": elapsed}


# ==================== 路线播放 (route) ====================


async def gen_route(route_data, config, stop_event):
    """
    路线播放轨迹生成器。
    每次迭代 yield (lat, lng, tick, ...)，供调用方发送定位。
    """
    coordinates = route_data["coordinates"]
    loop_count = config.get("loop_count", 10)
    point_interval = config.get("point_interval", 0.05)
    jitter_meters = config.get("jitter_meters", 3.0)
    midpoint_prob = config.get("midpoint_probability", 0.15)

    total = len(coordinates)
    name = route_data.get("route_name", "unknown")

    info = {
        "name": name,
        "loop_count": loop_count,
        "points": total,
        "point_interval": point_interval,
    }
    yield None, info

    tick = 0
    t_start = time.time()

    for lap in range(1, loop_count + 1):
        if stop_event.is_set():
            break

        for i in range(total):
            if stop_event.is_set():
                break

            insert_mid = False
            if i < total - 1 and not (i == 0 or i == total - 2):
                if random.random() < midpoint_prob:
                    insert_mid = True

            lat, lng = apply_jitter(coordinates[i]["lat"], coordinates[i]["lng"], jitter_meters)
            tick += 1
            yield (lat, lng, tick, None, point_interval, lap), None

            if insert_mid:
                await asyncio.sleep(point_interval * 0.5)
                a, b = coordinates[i], coordinates[i + 1]
                mlat, mlng = apply_jitter((a["lat"] + b["lat"]) / 2, (a["lng"] + b["lng"]) / 2, jitter_meters)
                tick += 1
                yield (mlat, mlng, tick, None, point_interval, lap), None

            await asyncio.sleep(point_interval)

    elapsed = time.time() - t_start
    yield None, {"done": True, "tick": tick, "elapsed": elapsed}
