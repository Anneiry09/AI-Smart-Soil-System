import json
import logging
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

logger = logging.getLogger(__name__)

DEFAULT_LATITUDE = 10.8231
DEFAULT_LONGITUDE = 106.6297
CACHE_TTL_SECONDS = 900  # 15 phút
FALLBACK_CACHE_TTL_SECONDS = 120  # 2 phút negative cache khi Open-Meteo lỗi
REQUEST_TIMEOUT_SECONDS = 3.0

_weather_cache: Dict[Tuple[float, float], Tuple[float, Dict[str, Any]]] = {}


def get_weather_by_coords(
    lat: float = DEFAULT_LATITUDE,
    lon: float = DEFAULT_LONGITUDE,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Lấy dữ liệu thời tiết thực tế từ Open-Meteo theo tọa độ GPS (có cache 15 phút & fallback)."""
    key = (round(float(lat), 3), round(float(lon), 3))
    now = time.time()

    if not force_refresh and key in _weather_cache:
        expires_at, cached_data = _weather_cache[key]
        if now < expires_at:
            return cached_data

    url = (
        f"https://api.open-meteo.com/v1/forecast?"
        f"latitude={key[0]}&longitude={key[1]}&"
        f"current=temperature_2m,relative_humidity_2m,precipitation&"
        f"daily=precipitation_sum&timezone=Asia%2FBangkok"
    )

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "SmartSoilAI/1.0 (Agriculture Research System)"},
        )
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            if response.status == 200:
                data = json.loads(response.read().decode("utf-8"))
                current = data.get("current", {})
                daily = data.get("daily", {})

                temp = float(current.get("temperature_2m", 29.5))
                humidity = float(current.get("relative_humidity_2m", 75.0))
                precip = float(current.get("precipitation", 0.0))

                daily_sums = daily.get("precipitation_sum", [])
                if daily_sums:
                    week_sum = sum(daily_sums[:7])
                    rainfall_mm = round(max(60.0, min(300.0, 110.0 + week_sum * 3.5)), 1)
                else:
                    rainfall_mm = round(max(60.0, min(300.0, 140.0 + precip * 10.0)), 1)

                weather_data = {
                    "temperature": temp,
                    "humidity": humidity,
                    "rainfall": rainfall_mm,
                    "precipitation_now": precip,
                    "source": "open-meteo-live",
                    "location": f"GPS ({key[0]}, {key[1]})",
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "cache_ttl_remaining": CACHE_TTL_SECONDS,
                }
                _weather_cache[key] = (now + CACHE_TTL_SECONDS, weather_data)
                return weather_data
    except Exception as e:
        logger.warning("Không thể lấy thời tiết Open-Meteo (%s), chuyển sang fallback.", e)

    fallback_data = {
        "temperature": 29.5,
        "humidity": 75.0,
        "rainfall": 150.0,
        "precipitation_now": 0.0,
        "source": "fallback",
        "location": f"GPS ({key[0]}, {key[1]}) - Dữ liệu mùa vụ",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "cache_ttl_remaining": FALLBACK_CACHE_TTL_SECONDS,
    }
    _weather_cache[key] = (now + FALLBACK_CACHE_TTL_SECONDS, fallback_data)
    return fallback_data


def get_hcm_weather(force_refresh: bool = False) -> Dict[str, Any]:
    """Alias giữ tương thích ngược cho tọa độ mặc định TP.HCM."""
    return get_weather_by_coords(DEFAULT_LATITUDE, DEFAULT_LONGITUDE, force_refresh=force_refresh)
