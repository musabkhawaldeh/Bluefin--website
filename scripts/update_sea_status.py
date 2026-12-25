#!/usr/bin/env python3
"""Fetch live Ajman (Mushairef Port) marine & weather forecast from Open-Meteo
and update data/sea-status.json for the Bluefin Boat website fallback snapshot.
Uses Python standard library only (no extra dependencies).
"""
from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "data" / "sea-status.json"
INDEX_FILE = ROOT / "index.html"

# Coastal point right off Mushairef Port, Ajman + Offshore point (~18 km NW in Arabian Gulf)
MARINE_URL = (
    "https://marine-api.open-meteo.com/v1/marine"
    "?latitude=25.43,25.52&longitude=55.42,55.32"
    "&current=wave_height,wave_period,sea_surface_temperature,sea_level_height_msl"
    "&hourly=wave_height,wave_period,sea_surface_temperature,sea_level_height_msl"
    "&timezone=Asia%2FDubai&forecast_days=2"
)
WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=25.43&longitude=55.42"
    "&current=wind_speed_10m,wind_direction_10m,wind_gusts_10m,temperature_2m,weather_code"
    "&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,temperature_2m,weather_code"
    "&timezone=Asia%2FDubai&forecast_days=2"
)


def fetch_json(url: str) -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": "BluefinBoatSeaStatus/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compass_dir(deg: float | None) -> str:
    if deg is None:
        return "—"
    dirs = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
            "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return dirs[int((deg % 360) / 22.5 + 0.5) % 16]


def fmt_time_12h(hour_float: float) -> str:
    total_mins = int(round(hour_float * 60)) % (24 * 60)
    hh = total_mins // 60
    mm = total_mins % 60
    ampm = "AM" if hh < 12 else "PM"
    h12 = hh % 12 or 12
    return f"{h12}:{mm:02d} {ampm}"


def find_tide_extremes(times: list[str], levels: list[float | None], day_prefix: str):
    """Find High & Low tide times for a given YYYY-MM-DD using parabolic refinement."""
    highs, lows = [], []
    last_hi_h, last_lo_h = -99.0, -99.0
    n = len(levels)
    for i in range(1, n - 1):
        if levels[i - 1] is None or levels[i] is None or levels[i + 1] is None:
            continue
        t_str = times[i]
        if not t_str.startswith(day_prefix):
            continue
        y0, y1, y2 = float(levels[i - 1]), float(levels[i]), float(levels[i + 1])
        is_high = y1 >= y0 and y1 >= y2 and (y1 > y0 or y1 > y2)
        is_low = y1 <= y0 and y1 <= y2 and (y1 < y0 or y1 < y2)
        if not (is_high or is_low):
            continue
        denom = y0 - 2 * y1 + y2
        offset = 0.0
        val = y1
        if abs(denom) > 1e-9:
            offset = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
            val = y1 - 0.25 * (y0 - y2) * offset
        peak_hour = int(t_str[11:13]) + int(t_str[14:16]) / 60.0 + offset
        entry = {"time": fmt_time_12h(peak_hour), "height_m": round(val, 2)}
        if is_high:
            if peak_hour - last_hi_h > 2.0:
                highs.append(entry)
                last_hi_h = peak_hour
        else:
            if peak_hour - last_lo_h > 2.0:
                lows.append(entry)
                last_lo_h = peak_hour
    return highs, lows


def avg(vals: list[float | None]) -> float | None:
    clean = [float(v) for v in vals if v is not None and not math.isnan(float(v))]
    return round(sum(clean) / len(clean), 1) if clean else None


def max_val(vals: list[float | None]) -> float | None:
    clean = [float(v) for v in vals if v is not None and not math.isnan(float(v))]
    return round(max(clean), 1) if clean else None


def window_summary(coastal: dict, offshore: dict, weather: dict, date_str: str, h_start: int, h_end: int) -> dict:
    times = coastal["hourly"]["time"]
    idxs = [
        i for i, t in enumerate(times)
        if t.startswith(date_str) and h_start <= int(t[11:13]) <= h_end
    ]
    c_wh = [coastal["hourly"]["wave_height"][i] for i in idxs]
    c_wp = [coastal["hourly"]["wave_period"][i] for i in idxs]
    c_sst = [coastal["hourly"]["sea_surface_temperature"][i] for i in idxs]
    o_wh = [offshore["hourly"]["wave_height"][i] for i in idxs]
    w_spd = [weather["hourly"]["wind_speed_10m"][i] for i in idxs]
    w_gst = [weather["hourly"]["wind_gusts_10m"][i] for i in idxs]
    w_dir = [weather["hourly"]["wind_direction_10m"][i] for i in idxs]
    # Dominant direction via vector mean
    dir_deg = None
    clean_d = [d for d in w_dir if d is not None]
    if clean_d:
        sx = sum(math.sin(math.radians(d)) for d in clean_d)
        cx = sum(math.cos(math.radians(d)) for d in clean_d)
        dir_deg = round((math.degrees(math.atan2(sx, cx)) + 360) % 360)

    highs, lows = find_tide_extremes(times, coastal["hourly"]["sea_level_height_msl"], date_str)
    wave_cm = round((max_val(c_wh) or 0) * 100) if max_val(c_wh) is not None else None
    off_cm = round((max_val(o_wh) or 0) * 100) if max_val(o_wh) is not None else None
    wind_kmh = max_val(w_spd)
    return {
        "wave_height_cm": wave_cm,
        "wave_period_s": avg(c_wp),
        "wind_kmh": wind_kmh,
        "wind_gusts_kmh": max_val(w_gst),
        "wind_dir": compass_dir(dir_deg),
        "offshore_wave_cm": off_cm,
        "water_temp_c": avg(c_sst),
        "tides_high": highs,
        "tides_low": lows,
    }


def main() -> None:
    marine = fetch_json(MARINE_URL)
    weather = fetch_json(WEATHER_URL)
    coastal = marine[0]
    offshore = marine[1]

    uae_tz = timezone(timedelta(hours=4))
    now_uae = datetime.now(uae_tz)
    today_str = coastal["hourly"]["time"][0][:10]
    tomorrow_str = coastal["hourly"]["time"][24][:10] if len(coastal["hourly"]["time"]) > 24 else today_str

    cc = coastal["current"]
    oc = offshore["current"]
    wc = weather["current"]
    highs_today, lows_today = find_tide_extremes(
        coastal["hourly"]["time"],
        coastal["hourly"]["sea_level_height_msl"],
        today_str,
    )

    payload = {
        "updated_at_uae": now_uae.strftime("%Y-%m-%d %H:%M GMT+4"),
        "location": "Mushairef Port, Ajman",
        "source": "Open-Meteo Marine & Weather API",
        "coordinates": {
            "coastal": [coastal["latitude"], coastal["longitude"]],
            "offshore": [offshore["latitude"], offshore["longitude"]],
        },
        "current": {
            "time": cc["time"],
            "wave_height_cm": round(cc["wave_height"] * 100) if cc.get("wave_height") is not None else None,
            "wave_period_s": round(cc["wave_period"], 1) if cc.get("wave_period") is not None else None,
            "wind_kmh": round(wc["wind_speed_10m"], 1) if wc.get("wind_speed_10m") is not None else None,
            "wind_gusts_kmh": round(wc["wind_gusts_10m"], 1) if wc.get("wind_gusts_10m") is not None else None,
            "wind_dir": compass_dir(wc.get("wind_direction_10m")),
            "air_temp_c": round(wc["temperature_2m"], 1) if wc.get("temperature_2m") is not None else None,
            "offshore_wave_cm": round(oc["wave_height"] * 100) if oc.get("wave_height") is not None else None,
            "water_temp_c": round(cc["sea_surface_temperature"], 1) if cc.get("sea_surface_temperature") is not None else None,
            "tides_high": highs_today,
            "tides_low": lows_today,
        },
        "today_date": today_str,
        "tomorrow_date": tomorrow_str,
        "tomorrow_morning": window_summary(coastal, offshore, weather, tomorrow_str, 4, 11),
        "tomorrow_evening": window_summary(coastal, offshore, weather, tomorrow_str, 14, 20),
        "tide_curve_24h": [
            {"time": t[11:16], "level_m": round(v, 2) if v is not None else None}
            for t, v in zip(coastal["hourly"]["time"][:24], coastal["hourly"]["sea_level_height_msl"][:24])
        ],
        "tide_curve_tomorrow": [
            {"time": t[11:16], "level_m": round(v, 2) if v is not None else None}
            for t, v in zip(coastal["hourly"]["time"][24:48], coastal["hourly"]["sea_level_height_msl"][24:48])
        ],
    }

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {DATA_FILE} at {payload['updated_at_uae']}")

    # Also embed the snapshot directly inside index.html between marker comments for instant first paint
    if INDEX_FILE.exists():
        html = INDEX_FILE.read_text(encoding="utf-8")
        start_marker = "<!--SEA_SNAPSHOT_START-->"
        end_marker = "<!--SEA_SNAPSHOT_END-->"
        if start_marker in html and end_marker in html:
            compact_json = json.dumps(payload, separators=(",", ":"))
            replacement = f'{start_marker}<script id="sea-snapshot" type="application/json">{compact_json}</script>{end_marker}'
            before = html.split(start_marker)[0]
            after = html.split(end_marker)[1]
            INDEX_FILE.write_text(before + replacement + after, encoding="utf-8")
            print(f"Embedded latest snapshot into {INDEX_FILE}")


if __name__ == "__main__":
    main()
