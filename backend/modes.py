#!/usr/bin/env python3
"""三种定位模式的轨迹生成逻辑"""

import asyncio
from bisect import bisect_right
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


def pace_geometry(config):
    """在场地中心建立米制坐标，沿四角的长边布置跑道。"""
    try:
        rw = config["random_walk"]
        corners = [(rw["corners"][key]["lat"], rw["corners"][key]["lng"])
                   for key in ("nw", "ne", "se", "sw")]
    except (KeyError, TypeError) as e:
        raise ValueError("请先完成场地四角校准") from e
    if not all(math.isfinite(lat) and abs(lat) < 90 and math.isfinite(lng) and abs(lng) <= 180
               for lat, lng in corners):
        raise ValueError("场地坐标无效")

    lat0, lng0 = (sum(axis) / 4 for axis in zip(*corners))
    lat_deg, lng_deg = _deg_per_m(lat0)
    points = [((lng - lng0) / lng_deg, (lat - lat0) / lat_deg) for lat, lng in corners]
    nw, ne, se, sw = points
    east = (ne[0] + se[0] - nw[0] - sw[0], ne[1] + se[1] - nw[1] - sw[1])
    south = (sw[0] + se[0] - nw[0] - ne[0], sw[1] + se[1] - nw[1] - ne[1])
    axis = max((east, south), key=lambda v: math.hypot(*v))
    axis_length = math.hypot(*axis)
    if axis_length == 0:
        raise ValueError("场地四角无法构成跑道")
    ux, uy = (component / axis_length for component in axis)

    edges = list(zip(points, points[1:] + points[:1]))
    halfplanes = []
    for (x, y), (xx, yy) in edges:
        edge_length = math.hypot(xx - x, yy - y)
        if edge_length == 0:
            raise ValueError("场地四角存在重合")
        # 按 NW → NE → SE → SW 顺序，边的左法向指向场地外。
        nx, ny = (y - yy) / edge_length, (xx - x) / edge_length
        clearance = nx * x + ny * y
        if clearance <= 0 or any(nx * px + ny * py > clearance + 1e-6 for px, py in points):
            raise ValueError("请按顺序校准场地四角")
        halfplanes.append((nx * ux + ny * uy, -nx * uy + ny * ux, clearance))

    pace = rw.get("pace_min_per_km", 5.0)
    duration = rw.get("duration_seconds", 1800)
    ratio = rw.get("ellipse_ratio", 1.15)
    if not all(math.isfinite(value) and value > 0 for value in (pace, duration, ratio)):
        raise ValueError("配速、时长和弯道比例必须大于零")
    margin = rw.get("ellipse_margin_meters", 2)
    lateral = config.get("lateral_offset_meters", 4.0)
    jitter = config.get("jitter_meters", 1.0)
    if not all(math.isfinite(value) and value >= 0 for value in (margin, lateral, jitter)):
        raise ValueError("边距、横向偏移和 GPS 抖动必须是非负数")
    available = min(clearance for _, _, clearance in halfplanes) - margin
    if available <= 0:
        raise ValueError("场地太小，无法保留跑道边距")
    # 给小场地保留可用跑道宽度，两个扰动共享最多四分之一的净空间。
    scale = min(1.0, available / (4 * (lateral + jitter))) if lateral + jitter else 1.0
    lateral *= scale
    jitter *= scale
    reserve = margin + lateral + jitter

    def axis_limit(component):
        return min((edge[2] - reserve) / abs(edge[component])
                   for edge in halfplanes if abs(edge[component]) > 1e-9)

    half_long = axis_limit(0)
    radius = min(axis_limit(1), half_long / ratio)
    half_straight = max(0.0, half_long - radius * ratio)
    # 用各条边的支撑距离检查整个跑道，再等比缩进斜边内。
    fit = min(1.0, min(
        (clearance - reserve) / (abs(nx) * half_straight + radius * math.hypot(nx * ratio, ny))
        for nx, ny, clearance in halfplanes
    ))
    radius *= fit
    half_straight *= fit

    return {
        "origin": (lat0, lng0), "degrees": (lat_deg, lng_deg), "axis": (ux, uy),
        "vertical": abs(uy) >= abs(ux), "base_R": radius, "base_L": 2 * half_straight,
        "ellipse_ratio": ratio, "track_points": max(24, int(rw.get("ellipse_points", 200))),
        "pace_min_per_km": pace, "speed_ms": 1000 / (60 * pace), "duration": duration,
        "margin_m": margin, "lateral_offset_m": lateral, "jitter_meters": jitter,
    }


def _pace_lat_lng(g, x, y):
    lat, lng = g["origin"]
    lat_deg, lng_deg = g["degrees"]
    ux, uy = g["axis"]
    return lat + (uy * x + ux * y) * lat_deg, lng + (ux * x - uy * y) * lng_deg


def _pace_outline(g):
    """闭合折线。顶点同时保存弧线与直道共用的单位法向。"""
    radius = g["base_R"]
    reach = radius * g["ellipse_ratio"]
    half_straight = g["base_L"] / 2
    count = g["track_points"] // 2
    outline = []
    for side in (1, -1):
        for i in range(count + 1):
            if half_straight == 0 and i == count:
                continue
            angle = -math.pi / 2 + math.pi * i / count
            c, s = math.cos(angle), math.sin(angle)
            nx, ny = c / reach, s / radius
            norm = math.hypot(nx, ny)
            outline.append((side * (half_straight + reach * c), side * radius * s,
                            side * nx / norm, side * ny / norm))
    outline.append(outline[0])
    distances = [0.0]
    for a, b in zip(outline, outline[1:]):
        distances.append(distances[-1] + math.dist(a[:2], b[:2]))
    return outline, distances


def build_pace_track(g):
    outline, distances = _pace_outline(g)
    coords = [dict(zip(("lat", "lng"), _pace_lat_lng(g, x, y))) for x, y, _, _ in outline[:-1]]
    return coords, distances[-1], g["base_R"], g["base_L"]


def _smooth_noise(spacing):
    """按距离平滑过渡到下一个随机值，跨圈时继续同一序列。"""
    left, right = random.uniform(-1, 1), random.uniform(-1, 1)
    start = 0.0
    distance = yield
    while True:
        while distance >= start + spacing:
            start += spacing
            left, right = right, random.uniform(-1, 1)
        fraction = (distance - start) / spacing
        blend = (1 - math.cos(math.pi * fraction)) / 2
        distance = yield left + (right - left) * blend


def pace_samples(g, outline, distances):
    """按基准弧长取点，依次返回圈号、米制跑动位置和 GPS 偏移。"""
    lap_length = distances[-1]
    steps = math.ceil(lap_length / 1.5)
    lateral = _smooth_noise(35)
    gps_x, gps_y = _smooth_noise(6), _smooth_noise(6)
    for noise in (lateral, gps_x, gps_y):
        next(noise)

    jitter = g["jitter_meters"] / math.sqrt(2)
    index = 0
    while True:
        lap, step = divmod(index, steps)
        along = lap_length * step / steps
        segment = bisect_right(distances, along) - 1
        fraction = (along - distances[segment]) / (distances[segment + 1] - distances[segment])
        x, y, nx, ny = (a + (b - a) * fraction
                        for a, b in zip(outline[segment], outline[segment + 1]))
        distance = lap * lap_length + along
        offset = lateral.send(distance) * g["lateral_offset_m"] * 0.8
        yield lap, (x + nx * offset, y + ny * offset), (gps_x.send(distance) * jitter,
                                                        gps_y.send(distance) * jitter)
        index += 1


async def gen_pace(config, stop_event):
    g = pace_geometry(config)
    outline, distances = _pace_outline(g)
    duration = g["duration"]
    yield None, {
        "pace_min_per_km": g["pace_min_per_km"], "speed_ms": g["speed_ms"],
        "base_R": g["base_R"], "base_L": g["base_L"], "margin_m": g["margin_m"],
        "duration": duration, "lateral_offset_m": g["lateral_offset_m"],
        "R": g["base_R"], "L": g["base_L"], "lap_dist": distances[-1],
    }

    clock = asyncio.get_running_loop().time
    started = clock()
    speed = g["speed_ms"]
    target_distance = duration * speed
    # 调制累计用时，起终点的调制量都是零，瞬时配速最多偏离约 6%。
    rate = math.tau * max(1, round(duration / 55)) / duration
    phase = random.uniform(0, math.tau)
    tick = 0
    total_dist = 0.0
    previous = None
    previous_gps = None
    last_due = 0.0

    for _, position, gps in pace_samples(g, outline, distances):
        if stop_event.is_set():
            break
        step = math.dist(previous, position) if previous is not None else 0.0
        if total_dist + step >= target_distance:
            fraction = (target_distance - total_dist) / step
            position = tuple(a + (b - a) * fraction for a, b in zip(previous, position))
            gps = tuple(a + (b - a) * fraction for a, b in zip(previous_gps, gps))
            step = target_distance - total_dist
            due = duration
        else:
            nominal = (total_dist + step) / speed
            due = nominal + 0.06 / rate * (math.sin(rate * nominal + phase) - math.sin(phase))

        delay = started + due - clock()
        if delay > 0:
            try:
                await asyncio.wait_for(stop_event.wait(), delay)
                break
            except asyncio.TimeoutError:
                pass
        elif due < duration and clock() >= started + duration:
            break
        if stop_event.is_set():
            break

        lat, lng = _pace_lat_lng(g, position[0] + gps[0], position[1] + gps[1])
        tick += 1
        total_dist += step
        yield (lat, lng, tick, total_dist, step, due - last_due), None
        if due == duration:
            break
        last_due = due
        previous, previous_gps = position, gps

    yield None, {"done": True, "tick": tick, "total_dist": total_dist, "elapsed": clock() - started}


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
