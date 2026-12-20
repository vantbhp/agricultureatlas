"""Ultra-low-egress numerical weather prediction (NWP) reference service.

Fetches 7-day open atmospheric model reference series from the endpoint
configured in `NWP_OPEN_METEO_ENDPOINT`, coalescing requests onto a 0.25-degree
spatial grid with persistent SQLite WAL caching, per-cell single-flight locks,
gzip transfer encoding, and a hard daily upstream fetch cap.
"""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request

_LOGGER = logging.getLogger(__name__)

NWP_CACHE_TTL_SECONDS = int(os.environ.get("NWP_CACHE_TTL_SECONDS", "10800"))
NWP_DAILY_UPSTREAM_CAP = int(os.environ.get("NWP_DAILY_UPSTREAM_CAP", "300"))

_SOURCE_LABEL_VI = "Dữ liệu mô phỏng số trị khí quyển mở tham khảo (ECMWF IFS / GFS)"
_SOURCE_LABEL_EN = "Open numerical atmospheric model reference data (ECMWF IFS / GFS)"
_OFFICIAL_REFERENCE_URL = "https://nchmf.gov.vn"
_PUBLIC_ATTRIBUTION = "Powered by GoWeather AI"

WMO_WEATHER_CODES: Dict[int, Dict[str, str]] = {
    0: {"vi": "Quang mây", "en": "Clear sky"},
    1: {"vi": "Ít mây", "en": "Mainly clear"},
    2: {"vi": "Mây rải rác", "en": "Partly cloudy"},
    3: {"vi": "Nhiều mây", "en": "Overcast"},
    45: {"vi": "Sương mù", "en": "Fog"},
    48: {"vi": "Sương mù dày", "en": "Depositing rime fog"},
    51: {"vi": "Mưa phùn nhẹ", "en": "Light drizzle"},
    53: {"vi": "Mưa phùn vừa", "en": "Moderate drizzle"},
    55: {"vi": "Mưa phùn dày", "en": "Dense drizzle"},
    56: {"vi": "Mưa phùn lạnh nhẹ", "en": "Light freezing drizzle"},
    57: {"vi": "Mưa phùn lạnh dày", "en": "Dense freezing drizzle"},
    61: {"vi": "Mưa nhỏ", "en": "Slight rain"},
    63: {"vi": "Mưa vừa", "en": "Moderate rain"},
    65: {"vi": "Mưa to", "en": "Heavy rain"},
    66: {"vi": "Mưa lạnh nhẹ", "en": "Light freezing rain"},
    67: {"vi": "Mưa lạnh lớn", "en": "Heavy freezing rain"},
    71: {"vi": "Tuyết nhẹ", "en": "Slight snowfall"},
    73: {"vi": "Tuyết vừa", "en": "Moderate snowfall"},
    75: {"vi": "Tuyết dày", "en": "Heavy snowfall"},
    77: {"vi": "Hạt tuyết", "en": "Snow grains"},
    80: {"vi": "Mưa rào nhẹ", "en": "Slight rain showers"},
    81: {"vi": "Mưa rào vừa", "en": "Moderate rain showers"},
    82: {"vi": "Mưa rào rất to", "en": "Violent rain showers"},
    85: {"vi": "Mưa tuyết nhẹ", "en": "Slight snow showers"},
    86: {"vi": "Mưa tuyết dày", "en": "Heavy snow showers"},
    95: {"vi": "Mưa dông", "en": "Thunderstorm"},
    96: {"vi": "Dông kèm mưa đá nhẹ", "en": "Thunderstorm with slight hail"},
    99: {"vi": "Dông kèm mưa đá mạnh", "en": "Thunderstorm with heavy hail"},
}

_DB_LOCK = threading.Lock()
_GRID_LOCKS_GUARD = threading.Lock()
_GRID_LOCKS: Dict[str, threading.Lock] = {}


def _get_db_path() -> str:
    return os.environ.get("GATEWAY_STATE_DB", "/tmp/agriatlas_gateway_state.sqlite3")


def _get_cache_ttl() -> int:
    return int(os.environ.get("NWP_CACHE_TTL_SECONDS", str(NWP_CACHE_TTL_SECONDS)))


def _get_daily_cap() -> int:
    return int(os.environ.get("NWP_DAILY_UPSTREAM_CAP", str(NWP_DAILY_UPSTREAM_CAP)))


def _today_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _connect_db() -> sqlite3.Connection:
    db_path = _get_db_path()
    parent_dir = os.path.dirname(db_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nwp_grid_cache (
            grid_key TEXT PRIMARY KEY,
            model TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            fetched_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nwp_upstream_quota (
            day_utc TEXT PRIMARY KEY,
            fetch_count INTEGER NOT NULL DEFAULT 0,
            bytes_received INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    return conn


def _get_grid_lock(grid_key: str) -> threading.Lock:
    with _GRID_LOCKS_GUARD:
        lock = _GRID_LOCKS.get(grid_key)
        if lock is None:
            lock = threading.Lock()
            _GRID_LOCKS[grid_key] = lock
        return lock


def is_nwp_configured() -> bool:
    """Return True when the upstream Open-Meteo endpoint env var is set."""
    return bool(os.environ.get("NWP_OPEN_METEO_ENDPOINT", "").strip())


def snap_to_nwp_grid(lat: float, lon: float) -> tuple[float, float]:
    """Snap coordinates onto a 0.25-degree spatial grid cell."""
    return (
        round(round(float(lat) * 4.0) / 4.0, 2),
        round(round(float(lon) * 4.0) / 4.0, 2),
    )


def get_nwp_egress_stats() -> Dict[str, Any]:
    """Return today's UTC upstream fetch count, received bytes, cap, and TTL."""
    day_utc = _today_utc_str()
    daily_cap = _get_daily_cap()
    cache_ttl = _get_cache_ttl()

    with _DB_LOCK:
        conn = _connect_db()
        try:
            row = conn.execute(
                """
                SELECT fetch_count, bytes_received
                FROM nwp_upstream_quota
                WHERE day_utc = ?
                """,
                (day_utc,),
            ).fetchone()
        finally:
            conn.close()

    return {
        "day_utc": day_utc,
        "fetch_count": int(row[0]) if row else 0,
        "bytes_received": int(row[1]) if row else 0,
        "daily_cap": daily_cap,
        "cache_ttl_seconds": cache_ttl,
    }


def _read_grid_cache(grid_key: str) -> Optional[tuple[float, Dict[str, Any]]]:
    with _DB_LOCK:
        conn = _connect_db()
        try:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM nwp_grid_cache WHERE grid_key = ?",
                (grid_key,),
            ).fetchone()
        finally:
            conn.close()

    if not row:
        return None
    try:
        payload = json.loads(row[0])
        if isinstance(payload, dict):
            return (float(row[1]), payload)
    except (ValueError, TypeError):
        return None
    return None


def _write_grid_cache(grid_key: str, model: str, payload: Dict[str, Any]) -> None:
    now = time.time()
    compact_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    with _DB_LOCK:
        conn = _connect_db()
        try:
            conn.execute(
                """
                INSERT INTO nwp_grid_cache (grid_key, model, payload_json, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(grid_key) DO UPDATE SET
                    model = excluded.model,
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at
                """,
                (grid_key, model, compact_json, now),
            )
            conn.commit()
        finally:
            conn.close()


def _get_today_fetch_count() -> int:
    day_utc = _today_utc_str()
    with _DB_LOCK:
        conn = _connect_db()
        try:
            row = conn.execute(
                "SELECT fetch_count FROM nwp_upstream_quota WHERE day_utc = ?",
                (day_utc,),
            ).fetchone()
        finally:
            conn.close()
    return int(row[0]) if row else 0


def _record_upstream_fetch(bytes_received: int) -> None:
    day_utc = _today_utc_str()
    byte_count = max(0, int(bytes_received))
    with _DB_LOCK:
        conn = _connect_db()
        try:
            conn.execute(
                """
                INSERT INTO nwp_upstream_quota (day_utc, fetch_count, bytes_received)
                VALUES (?, 1, ?)
                ON CONFLICT(day_utc) DO UPDATE SET
                    fetch_count = fetch_count + 1,
                    bytes_received = bytes_received + excluded.bytes_received
                """,
                (day_utc, byte_count),
            )
            conn.commit()
        finally:
            conn.close()


def _build_offline_payload(g_lat: float, g_lon: float) -> Dict[str, Any]:
    return {
        "nwp_live": False,
        "cached": False,
        "grid_lat": g_lat,
        "grid_lon": g_lon,
        "model": None,
        "source_label_vi": _SOURCE_LABEL_VI,
        "source_label_en": _SOURCE_LABEL_EN,
        "official_reference_url": _OFFICIAL_REFERENCE_URL,
        "attribution": _PUBLIC_ATTRIBUTION,
        "today": None,
        "days": [],
    }


def _wmo_labels(code: Optional[int]) -> Dict[str, str]:
    if code is None:
        return {"vi": "Không xác định", "en": "Unknown"}
    return WMO_WEATHER_CODES.get(
        code, {"vi": f"Mã thời tiết WMO {code}", "en": f"WMO weather code {code}"}
    )


def _safe_index(values: Any, idx: int) -> Any:
    if isinstance(values, list) and 0 <= idx < len(values):
        return values[idx]
    return None


def _normalize_open_meteo_payload(raw_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    hourly = raw_data.get("hourly") if isinstance(raw_data.get("hourly"), dict) else {}
    daily = raw_data.get("daily") if isinstance(raw_data.get("daily"), dict) else {}

    hourly_times = hourly.get("time") or []
    hourly_temp = hourly.get("temperature_2m") or []
    hourly_rh = hourly.get("relative_humidity_2m") or []
    hourly_rad = hourly.get("shortwave_radiation") or []

    temps_by_day: Dict[str, List[float]] = {}
    rhs_by_day: Dict[str, List[float]] = {}
    rads_by_day: Dict[str, List[float]] = {}

    for idx, ts in enumerate(hourly_times):
        if not isinstance(ts, str) or len(ts) < 10:
            continue
        day_key = ts[:10]

        t_val = _safe_index(hourly_temp, idx)
        if t_val is not None:
            temps_by_day.setdefault(day_key, []).append(float(t_val))

        rh_val = _safe_index(hourly_rh, idx)
        if rh_val is not None:
            rhs_by_day.setdefault(day_key, []).append(float(rh_val))

        rad_val = _safe_index(hourly_rad, idx)
        if rad_val is not None:
            rads_by_day.setdefault(day_key, []).append(float(rad_val))

    daily_times = daily.get("time") or []
    daily_precip = daily.get("precipitation_sum") or []
    daily_et0 = daily.get("et0_fao_evapotranspiration") or []
    daily_wind = daily.get("wind_speed_10m_max") or []
    daily_precip_prob = daily.get("precipitation_probability_max") or []
    daily_wmo = daily.get("weather_code") or []

    if not daily_times and (temps_by_day or rhs_by_day or rads_by_day):
        daily_times = sorted(set(temps_by_day) | set(rhs_by_day) | set(rads_by_day))[:7]

    days: List[Dict[str, Any]] = []
    for idx, date_str in enumerate(daily_times[:7]):
        date_key = str(date_str)[:10]
        day_temps = temps_by_day.get(date_key, [])
        day_rhs = rhs_by_day.get(date_key, [])
        day_rads = rads_by_day.get(date_key, [])

        p_val = _safe_index(daily_precip, idx)
        prob_val = _safe_index(daily_precip_prob, idx)
        et0_val = _safe_index(daily_et0, idx)
        wind_val = _safe_index(daily_wind, idx)
        wmo_raw = _safe_index(daily_wmo, idx)
        wmo_code = int(round(float(wmo_raw))) if wmo_raw is not None else None
        labels = _wmo_labels(wmo_code)

        days.append(
            {
                "date": date_key,
                "temp_min_c": round(min(day_temps), 1) if day_temps else None,
                "temp_max_c": round(max(day_temps), 1) if day_temps else None,
                "rh_mean_pct": (
                    round(sum(day_rhs) / len(day_rhs), 1) if day_rhs else None
                ),
                "solar_mj_m2": (
                    round(sum(day_rads) * 3600.0 / 1_000_000.0, 2)
                    if day_rads
                    else None
                ),
                "precip_mm": round(float(p_val), 2) if p_val is not None else None,
                "precip_prob_pct": (
                    int(round(float(prob_val))) if prob_val is not None else None
                ),
                "et0_mm": round(float(et0_val), 2) if et0_val is not None else None,
                "wind_max_kmh": (
                    round(float(wind_val), 1) if wind_val is not None else None
                ),
                "weather_code": wmo_code,
                "condition_vi": labels["vi"],
                "condition_en": labels["en"],
            }
        )

    return days


def _has_temperature_or_precip(days: List[Dict[str, Any]]) -> bool:
    for day in days:
        if (
            day.get("temp_min_c") is not None
            or day.get("temp_max_c") is not None
            or day.get("precip_mm") is not None
        ):
            return True
    return False


def _request_upstream_model(
    endpoint: str, g_lat: float, g_lon: float, model_name: str
) -> List[Dict[str, Any]]:
    query = urllib.parse.urlencode(
        {
            "latitude": f"{g_lat:.2f}",
            "longitude": f"{g_lon:.2f}",
            "models": model_name,
            "daily": (
                "precipitation_sum,et0_fao_evapotranspiration,"
                "wind_speed_10m_max,precipitation_probability_max,weather_code"
            ),
            "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation",
            "forecast_days": "7",
            "timezone": "Asia/Ho_Chi_Minh",
        }
    )
    sep = "&" if "?" in endpoint else "?"
    full_url = f"{endpoint.rstrip('?&')}{sep}{query}"

    req = urllib.request.Request(
        full_url,
        headers={
            "Accept-Encoding": "gzip",
            "Accept": "application/json",
            "User-Agent": "AgricultureAtlas-Gateway/1.0",
        },
        method="GET",
    )

    with urllib.request.urlopen(req, timeout=6) as resp:
        raw_bytes = resp.read()
        content_encoding = (resp.headers.get("Content-Encoding") or "").lower().strip()

    _record_upstream_fetch(len(raw_bytes))

    if content_encoding == "gzip" or raw_bytes[:2] == b"\x1f\x8b":
        body_bytes = gzip.decompress(raw_bytes)
    else:
        body_bytes = raw_bytes

    parsed = json.loads(body_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Unexpected upstream atmospheric payload structure")
    return _normalize_open_meteo_payload(parsed)


def fetch_reference_nwp_7d(
    lat: float, lon: float, lang: str = "vi"
) -> Dict[str, Any]:
    """Fetch 7-day NWP reference data with grid caching and daily egress cap."""
    _ = lang
    g_lat, g_lon = snap_to_nwp_grid(lat, lon)
    grid_key = f"{g_lat:.2f},{g_lon:.2f}"
    cache_ttl = _get_cache_ttl()

    cached_entry = _read_grid_cache(grid_key)
    if cached_entry is not None:
        fetched_at, cached_payload = cached_entry
        if (time.time() - fetched_at) < float(cache_ttl):
            return {**cached_payload, "cached": True}

    if not is_nwp_configured():
        return _build_offline_payload(g_lat, g_lon)

    grid_lock = _get_grid_lock(grid_key)
    with grid_lock:
        stale_payload: Optional[Dict[str, Any]] = None
        cached_entry = _read_grid_cache(grid_key)
        if cached_entry is not None:
            fetched_at, cached_payload = cached_entry
            if (time.time() - fetched_at) < float(cache_ttl):
                return {**cached_payload, "cached": True}
            stale_payload = cached_payload

        daily_cap = _get_daily_cap()
        if _get_today_fetch_count() >= daily_cap:
            if stale_payload is not None:
                return {
                    **stale_payload,
                    "cached": True,
                    "stale_served": True,
                    "egress_cap_reached": True,
                }
            offline = _build_offline_payload(g_lat, g_lon)
            offline["egress_cap_reached"] = True
            return offline

        endpoint = os.environ.get("NWP_OPEN_METEO_ENDPOINT", "").strip()
        try:
            used_model = "ecmwf_ifs025"
            days = _request_upstream_model(endpoint, g_lat, g_lon, used_model)
            if not _has_temperature_or_precip(days):
                if _get_today_fetch_count() < daily_cap:
                    fallback_model = "ncep_gfs025"
                    fallback_days = _request_upstream_model(
                        endpoint, g_lat, g_lon, fallback_model
                    )
                    if _has_temperature_or_precip(fallback_days) or not days:
                        used_model = fallback_model
                        days = fallback_days

            result: Dict[str, Any] = {
                "nwp_live": True,
                "cached": False,
                "grid_lat": g_lat,
                "grid_lon": g_lon,
                "model": used_model,
                "source_label_vi": _SOURCE_LABEL_VI,
                "source_label_en": _SOURCE_LABEL_EN,
                "official_reference_url": _OFFICIAL_REFERENCE_URL,
                "attribution": _PUBLIC_ATTRIBUTION,
                "today": days[0] if days else None,
                "days": days,
            }
            _write_grid_cache(grid_key, used_model, result)
            return result
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            gzip.BadGzipFile,
        ) as exc:
            _LOGGER.warning(
                "Atmospheric reference upstream fetch failed for grid %s: %s",
                grid_key,
                type(exc).__name__,
            )
            if stale_payload is not None:
                return {**stale_payload, "cached": True, "stale_served": True}
            fallback = _build_offline_payload(g_lat, g_lon)
            fallback["error"] = "Atmospheric reference service temporarily unavailable"
            return fallback
