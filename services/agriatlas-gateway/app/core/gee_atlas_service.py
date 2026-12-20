"""Google Earth Engine (GEE) Zero-Self-Hosted-Tile Map & Point Telemetry Service.

Connects to Google Earth Engine using server-side Service Account credentials configured via
`GEE_PROJECT_ID` and `GEE_SERVICE_ACCOUNT_KEY_PATH` environment variables. Returns live
GEE-hosted XYZ raster tile URLs (zero self-hosted tiles required) and real-time Sentinel-2,
ERA5-Land, and ESA WorldCover point telemetry to ground FAO-56 Virtual Agro-Sensor Twin
calculations.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

_LOGGER = logging.getLogger(__name__)

_GEE_INIT_LOCK = threading.Lock()
_GEE_INITIALIZED = False
_GEE_INIT_ERROR: Optional[str] = None

_TILE_CACHE_LOCK = threading.Lock()
_TILE_REFRESH_LOCK = threading.Lock()
_TILE_CACHE: Dict[str, Any] = {}
_TILE_CACHE_EXPIRES_AT: float = 0.0
_TILE_CACHE_TTL_SECONDS = 5400  # 90 minutes (GEE mapid URLs remain valid ~2h)

_POINT_CACHE_LOCK = threading.Lock()
_POINT_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_POINT_CACHE_TTL_SECONDS = 3600
_POINT_CACHE_MAX_ENTRIES = 1000
_POINT_CELL_LOCKS_GUARD = threading.Lock()
_POINT_CELL_LOCKS: Dict[str, threading.Lock] = {}

_ERR_GEE_NOT_CONFIGURED = "Google Earth Engine not configured"
_ERR_GEE_UNAVAILABLE = "Google Earth Engine service temporarily unavailable"

WORLDCOVER_LABELS: Dict[int, Dict[str, str]] = {
    10: {"en": "Tree cover / Orchard", "vi": "Cây thân gỗ / Vườn cây lâu năm", "land_use": "orchard"},
    20: {"en": "Shrubland", "vi": "Cây bụi", "land_use": "farmland"},
    30: {"en": "Grassland", "vi": "Đồng cỏ", "land_use": "farmland"},
    40: {"en": "Cropland / Paddy", "vi": "Đất trồng trọt / Lúa màu", "land_use": "cropland"},
    50: {"en": "Built-up", "vi": "Khu dân cư / Đô thị", "land_use": "farmland"},
    60: {"en": "Bare / sparse vegetation", "vi": "Đất trống / Thực vật thưa", "land_use": "farmland"},
    70: {"en": "Snow and ice", "vi": "Tuyết băng", "land_use": "farmland"},
    80: {"en": "Permanent water / Estuary", "vi": "Mặt nước / Cửa sông / Nuôi trồng thủy sản", "land_use": "aquaculture"},
    90: {"en": "Herbaceous wetland", "vi": "Đất ngập nước thân thảo", "land_use": "paddy"},
    95: {"en": "Mangroves", "vi": "Rừng ngập mặn ven biển", "land_use": "aquaculture"},
    100: {"en": "Moss and lichen", "vi": "Rêu địa y", "land_use": "farmland"},
}

LAYER_CATALOG_META: List[Dict[str, Any]] = [
    {
        "id": "ndvi",
        "name_en": "Sentinel-2 NDVI (Vegetation Vigor)",
        "name_vi": "Sentinel-2 NDVI (Sức khỏe Thảm thực vật)",
        "dataset": "COPERNICUS/S2_SR_HARMONIZED",
        "resolution": "10 m",
        "unit": "index (-0.1 to 0.85)",
        "palette": ["#78350F", "#D97706", "#FDE047", "#4ADE80", "#10B981", "#047857"],
        "legend_min": "-0.1 (Bare / Water)",
        "legend_max": "0.85 (Dense Canopy)",
        "description_en": "90-day cloud-masked Sentinel-2 median NDVI highlighting crop canopy vigor.",
        "description_vi": "Trung vị NDVI Sentinel-2 lọc mây 90 ngày phản ánh độ xanh và sức khỏe tán cây.",
    },
    {
        "id": "ndwi",
        "name_en": "Sentinel-2 NDWI (Surface Water & Paddy Moisture)",
        "name_vi": "Sentinel-2 NDWI (Mặt nước & Ẩm Ruộng lúa)",
        "dataset": "COPERNICUS/S2_SR_HARMONIZED",
        "resolution": "10 m",
        "unit": "index (-0.5 to 0.6)",
        "palette": ["#7C2D12", "#D97706", "#FEF3C7", "#38BDF8", "#0284C7", "#1E3A8A"],
        "legend_min": "-0.5 (Dry Surface)",
        "legend_max": "0.6 (Open Water / Flooded Paddy)",
        "description_en": "McFeeters NDWI (Green/NIR) tracking paddy inundation, irrigation canals, and estuaries.",
        "description_vi": "Chỉ số nước NDWI theo dõi mực nước ruộng lúa, kênh mương và vùng cửa sông.",
    },
    {
        "id": "soil_moisture",
        "name_en": "ERA5-Land Topsoil Moisture (0–7 cm)",
        "name_vi": "Ẩm đất ERA5-Land (Tầng mặt 0–7 cm)",
        "dataset": "ECMWF/ERA5_LAND/DAILY_AGGR",
        "resolution": "~11 km",
        "unit": "m3/m3 (0.08 to 0.52)",
        "palette": ["#9A3412", "#EA580C", "#FACC15", "#34D399", "#06B6D4", "#1D4ED8"],
        "legend_min": "0.08 m3/m3 (Dry)",
        "legend_max": "0.52 m3/m3 (Saturated)",
        "description_en": "14-day mean volumetric soil water content from ECMWF ERA5-Land.",
        "description_vi": "Trung bình 14 ngày độ ẩm thể tích đất từ hệ thống tái phân tích ECMWF ERA5-Land.",
    },
    {
        "id": "cropland",
        "name_en": "ESA WorldCover 10m Land Cover",
        "name_vi": "Lớp phủ Đất Nông nghiệp ESA WorldCover 10m",
        "dataset": "ESA/WorldCover/v200",
        "resolution": "10 m",
        "unit": "11 land-cover classes",
        "palette": ["#006400", "#FFBB22", "#FFFF4C", "#F096FF", "#FA0000", "#0064C8"],
        "legend_min": "Tree / Cropland (Pink)",
        "legend_max": "Water / Mangrove (Blue)",
        "description_en": "Global 10 m ESA WorldCover separating cropland, orchards, wetlands, and water bodies.",
        "description_vi": "Bản đồ lớp phủ toàn cầu 10 m phân tách đất trồng trọt, cây lâu năm, đất ngập nước và sông rạch.",
    },
    {
        "id": "true_color",
        "name_en": "Sentinel-2 True Color RGB (10m Orbital)",
        "name_vi": "Ảnh Vệ tinh Màu thật Sentinel-2 (10m)",
        "dataset": "COPERNICUS/S2_SR_HARMONIZED",
        "resolution": "10 m",
        "unit": "RGB surface reflectance",
        "palette": ["#1E293B", "#475569", "#94A3B8", "#E2E8F0"],
        "legend_min": "Dark Canopy / Water",
        "legend_max": "Bright Soil / Urban",
        "description_en": "Cloud-masked 90-day Sentinel-2 true-color mosaic streamed directly from Google Earth Engine.",
        "description_vi": "Ảnh vệ tinh màu thật Sentinel-2 lọc mây 90 ngày phát trực tiếp từ Google Earth Engine.",
    },
]


def is_gee_configured() -> bool:
    """Return True when GEE service account path and project ID are configured and readable."""
    key_path = os.environ.get("GEE_SERVICE_ACCOUNT_KEY_PATH", "").strip()
    project_id = os.environ.get("GEE_PROJECT_ID", "").strip()
    return bool(project_id and key_path and os.path.isfile(key_path))


def _ensure_gee_initialized() -> Optional[Any]:
    """Lazily initialize the earthengine-api client; return the `ee` module or None."""
    global _GEE_INITIALIZED, _GEE_INIT_ERROR
    if _GEE_INITIALIZED:
        import ee  # type: ignore

        return ee
    if not is_gee_configured():
        _GEE_INIT_ERROR = _ERR_GEE_NOT_CONFIGURED
        return None
    with _GEE_INIT_LOCK:
        if _GEE_INITIALIZED:
            import ee  # type: ignore

            return ee
        try:
            import ee  # type: ignore
            import json as _json

            key_path = os.environ["GEE_SERVICE_ACCOUNT_KEY_PATH"].strip()
            project_id = os.environ["GEE_PROJECT_ID"].strip()
            with open(key_path, "r", encoding="utf-8") as fh:
                sa_info = _json.load(fh)
            sa_email = sa_info["client_email"]
            creds = ee.ServiceAccountCredentials(sa_email, key_file=key_path)
            ee.Initialize(credentials=creds, project=project_id)
            _GEE_INITIALIZED = True
            _GEE_INIT_ERROR = None
            return ee
        except Exception as exc:
            _LOGGER.warning(
                "Google Earth Engine initialization failed: %s: %s",
                type(exc).__name__,
                exc,
            )
            _GEE_INIT_ERROR = _ERR_GEE_UNAVAILABLE
            return None


def _mask_s2_sr(image: Any) -> Any:
    """Mask clouds and cirrus pixels in Sentinel-2 SR Harmonized imagery."""
    qa = image.select("QA60")
    cloud_bit = 1 << 10
    cirrus_bit = 1 << 11
    mask = qa.bitwiseAnd(cloud_bit).eq(0).And(qa.bitwiseAnd(cirrus_bit).eq(0))
    return image.updateMask(mask).divide(10000)


def _build_s2_composite(ee: Any, days: int = 120) -> Any:
    now_utc = datetime.now(timezone.utc)
    start_str = (now_utc - timedelta(days=days)).strftime("%Y-%m-%d")
    end_str = now_utc.strftime("%Y-%m-%d")
    return (
        ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
        .filterDate(start_str, end_str)
        .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 45))
        .map(_mask_s2_sr)
        .median()
    )


def _build_era5_recent(ee: Any, days: int = 21) -> Any:
    now_utc = datetime.now(timezone.utc)
    start_str = (now_utc - timedelta(days=days)).strftime("%Y-%m-%d")
    end_str = now_utc.strftime("%Y-%m-%d")
    col = ee.ImageCollection("ECMWF/ERA5_LAND/DAILY_AGGR").filterDate(start_str, end_str)
    return col.mean()


def _sanitized_init_error() -> str:
    if not is_gee_configured():
        return _ERR_GEE_NOT_CONFIGURED
    return _ERR_GEE_UNAVAILABLE


def _get_point_cell_lock(cell_key: str) -> threading.Lock:
    with _POINT_CELL_LOCKS_GUARD:
        lock = _POINT_CELL_LOCKS.get(cell_key)
        if lock is None:
            lock = threading.Lock()
            _POINT_CELL_LOCKS[cell_key] = lock
        return lock


def _read_point_cache(cell_key: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _POINT_CACHE_LOCK:
        entry = _POINT_CACHE.get(cell_key)
        if entry is None:
            return None
        cached_at, payload = entry
        if (now - cached_at) < _POINT_CACHE_TTL_SECONDS:
            return {**payload, "cached": True}
        _POINT_CACHE.pop(cell_key, None)
        return None


def _write_point_cache(cell_key: str, payload: Dict[str, Any]) -> None:
    now = time.time()
    with _POINT_CACHE_LOCK:
        expired_keys = [
            key
            for key, (ts, _) in _POINT_CACHE.items()
            if (now - ts) >= _POINT_CACHE_TTL_SECONDS
        ]
        for key in expired_keys:
            _POINT_CACHE.pop(key, None)

        if (
            cell_key not in _POINT_CACHE
            and len(_POINT_CACHE) >= _POINT_CACHE_MAX_ENTRIES
        ):
            overflow = len(_POINT_CACHE) - _POINT_CACHE_MAX_ENTRIES + 1
            oldest_keys = sorted(
                _POINT_CACHE.keys(), key=lambda k: _POINT_CACHE[k][0]
            )[:overflow]
            for key in oldest_keys:
                _POINT_CACHE.pop(key, None)

        _POINT_CACHE[cell_key] = (now, dict(payload))


def get_gee_map_layers(force_refresh: bool = False) -> Dict[str, Any]:
    """Return live GEE XYZ tile URLs for the 5 agricultural remote-sensing layers (cached 90m)."""
    global _TILE_CACHE, _TILE_CACHE_EXPIRES_AT

    now = time.time()
    with _TILE_CACHE_LOCK:
        if not force_refresh and _TILE_CACHE and now < _TILE_CACHE_EXPIRES_AT:
            return _TILE_CACHE

    with _TILE_REFRESH_LOCK:
        now = time.time()
        with _TILE_CACHE_LOCK:
            if not force_refresh and _TILE_CACHE and now < _TILE_CACHE_EXPIRES_AT:
                return _TILE_CACHE

        ee = _ensure_gee_initialized()
        if ee is None:
            return {
                "gee_live": False,
                "source": "Google Earth Engine (Not Configured Locally)",
                "error": _sanitized_init_error(),
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "layers": [{**meta, "tile_url": None} for meta in LAYER_CATALOG_META],
            }

        try:
            s2 = _build_s2_composite(ee, days=120)
            ndvi_img = s2.normalizedDifference(["B8", "B4"]).rename("NDVI")
            ndwi_img = s2.normalizedDifference(["B3", "B8"]).rename("NDWI")
            era5 = _build_era5_recent(ee, days=21)
            soil_img = era5.select("volumetric_soil_water_layer_1")
            worldcover_img = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")

            vis_specs = {
                "ndvi": (
                    ndvi_img,
                    {
                        "min": -0.1,
                        "max": 0.85,
                        "palette": ["78350F", "D97706", "FDE047", "4ADE80", "10B981", "047857"],
                    },
                ),
                "ndwi": (
                    ndwi_img,
                    {
                        "min": -0.5,
                        "max": 0.6,
                        "palette": ["7C2D12", "D97706", "FEF3C7", "38BDF8", "0284C7", "1E3A8A"],
                    },
                ),
                "soil_moisture": (
                    soil_img,
                    {
                        "min": 0.08,
                        "max": 0.52,
                        "palette": ["9A3412", "EA580C", "FACC15", "34D399", "06B6D4", "1D4ED8"],
                    },
                ),
                "cropland": (worldcover_img, {}),
                "true_color": (
                    s2.select(["B4", "B3", "B2"]),
                    {"min": 0.02, "max": 0.30, "gamma": 1.2},
                ),
            }

            layers_out: List[Dict[str, Any]] = []
            for meta in LAYER_CATALOG_META:
                lid = meta["id"]
                img, vis = vis_specs[lid]
                map_info = img.getMapId(vis)
                tile_url = map_info["tile_fetcher"].url_format
                layers_out.append({**meta, "tile_url": tile_url})

            result = {
                "gee_live": True,
                "source": "Google Earth Engine (Non-Commercial Open-Science Access)",
                "attribution": "Satellite imagery & indices streamed live from Google Earth Engine (Copernicus Sentinel-2, ECMWF ERA5-Land, ESA WorldCover)",
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "cache_ttl_seconds": _TILE_CACHE_TTL_SECONDS,
                "layers": layers_out,
            }
            with _TILE_CACHE_LOCK:
                _TILE_CACHE = result
                _TILE_CACHE_EXPIRES_AT = time.time() + _TILE_CACHE_TTL_SECONDS
            return result
        except Exception as exc:
            _LOGGER.warning(
                "Google Earth Engine map layer generation failed: %s: %s",
                type(exc).__name__,
                exc,
            )
            return {
                "gee_live": False,
                "source": "Google Earth Engine (Transient Error)",
                "error": _ERR_GEE_UNAVAILABLE,
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "layers": [{**meta, "tile_url": None} for meta in LAYER_CATALOG_META],
            }


def sample_gee_point_telemetry(lat: float, lon: float, radius_m: int = 1500) -> Dict[str, Any]:
    """Query live GEE satellite measurements at (lat, lon) in a single batched server call."""
    cell_key = f"{round(lat, 2):.2f},{round(lon, 2):.2f}"
    cached = _read_point_cache(cell_key)
    if cached is not None:
        return cached

    cell_lock = _get_point_cell_lock(cell_key)
    with cell_lock:
        cached = _read_point_cache(cell_key)
        if cached is not None:
            return cached

        ee = _ensure_gee_initialized()
        if ee is None:
            return {
                "gee_live": False,
                "cached": False,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "error": _sanitized_init_error(),
            }

        t0 = time.monotonic()
        try:
            pt = ee.Geometry.Point([lon, lat]).buffer(radius_m)

            # Sentinel-2 NDVI & NDWI (120-day cloud-masked median)
            s2 = _build_s2_composite(ee, days=120)
            s2_indices = s2.normalizedDifference(["B8", "B4"]).rename("ndvi").addBands(
                s2.normalizedDifference(["B3", "B8"]).rename("ndwi")
            )
            s2_stats = s2_indices.reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=pt,
                scale=30,
                maxPixels=1_000_000,
                bestEffort=True,
            )

            # ERA5-Land recent 14-day meteorological & soil moisture averages
            now_utc = datetime.now(timezone.utc)
            era5_col = ee.ImageCollection("ECMWF/ERA5_LAND/DAILY_AGGR").filterDate(
                (now_utc - timedelta(days=21)).strftime("%Y-%m-%d"),
                now_utc.strftime("%Y-%m-%d"),
            )
            era5_latest = era5_col.sort("system:time_start", False).limit(7).mean()
            era5_stats = era5_latest.select(
                [
                    "temperature_2m",
                    "temperature_2m_min",
                    "temperature_2m_max",
                    "total_precipitation_sum",
                    "volumetric_soil_water_layer_1",
                    "surface_solar_radiation_downwards_sum",
                ]
            ).reduceRegion(
                reducer=ee.Reducer.mean(),
                geometry=ee.Geometry.Point([lon, lat]).buffer(5500),
                scale=11132,
                maxPixels=100_000,
                bestEffort=True,
            )

            # ESA WorldCover dominant class
            wc = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map")
            wc_stats = wc.reduceRegion(
                reducer=ee.Reducer.mode(),
                geometry=pt,
                scale=30,
                maxPixels=1_000_000,
                bestEffort=True,
            )

            combined = ee.Dictionary(
                {"s2": s2_stats, "era5": era5_stats, "wc": wc_stats}
            ).getInfo()

            s2_d = combined.get("s2") or {}
            e5_d = combined.get("era5") or {}
            wc_d = combined.get("wc") or {}

            ndvi_val = s2_d.get("ndvi")
            ndwi_val = s2_d.get("ndwi")
            temp_k = e5_d.get("temperature_2m")
            tmin_k = e5_d.get("temperature_2m_min")
            tmax_k = e5_d.get("temperature_2m_max")
            precip_m = e5_d.get("total_precipitation_sum")
            soil_v = e5_d.get("volumetric_soil_water_layer_1")
            rad_j = e5_d.get("surface_solar_radiation_downwards_sum")
            wc_code = wc_d.get("Map")
            wc_int = int(round(wc_code)) if wc_code is not None else None
            wc_meta = WORLDCOVER_LABELS.get(
                wc_int or -1,
                {"en": "Mixed agricultural / open terrain", "vi": "Đất hỗn hợp / Không gian mở", "land_use": "farmland"},
            )

            result = {
                "gee_live": True,
                "cached": False,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
                "ndvi": round(float(ndvi_val), 3) if ndvi_val is not None else None,
                "ndwi": round(float(ndwi_val), 3) if ndwi_val is not None else None,
                "temp_mean_c": round(float(temp_k) - 273.15, 2) if temp_k is not None else None,
                "temp_min_c": round(float(tmin_k) - 273.15, 2) if tmin_k is not None else None,
                "temp_max_c": round(float(tmax_k) - 273.15, 2) if tmax_k is not None else None,
                "precip_mm_day": round(float(precip_m) * 1000.0, 2) if precip_m is not None else None,
                "soil_moisture_vol_m3": round(float(soil_v), 3) if soil_v is not None else None,
                "soil_moisture_pct": round(min(100.0, max(0.0, float(soil_v) * 185.0)), 1) if soil_v is not None else None,
                "solar_radiation_mj_m2_day": round(float(rad_j) / 1_000_000.0, 2) if rad_j is not None else None,
                "worldcover_code": wc_int,
                "worldcover_label_en": wc_meta["en"],
                "worldcover_label_vi": wc_meta["vi"],
                "worldcover_label": wc_meta["vi"],
                "inferred_land_use": wc_meta["land_use"],
                "datasets": [
                    "COPERNICUS/S2_SR_HARMONIZED",
                    "ECMWF/ERA5_LAND/DAILY_AGGR",
                    "ESA/WorldCover/v200",
                ],
                "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            _write_point_cache(cell_key, result)
            return result
        except Exception as exc:
            _LOGGER.warning(
                "Google Earth Engine point telemetry failed at (%.4f, %.4f): %s: %s",
                lat,
                lon,
                type(exc).__name__,
                exc,
            )
            return {
                "gee_live": False,
                "cached": False,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
                "error": _ERR_GEE_UNAVAILABLE,
            }
