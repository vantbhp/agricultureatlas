"""FastAPI Gateway for Agriculture Atlas Virtual Agro-Sensor Twin & Open-Science SKUs."""

from __future__ import annotations

import hmac
import logging
import math
import os
import uuid
from dataclasses import asdict
from pathlib import Path as FilePath
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import (
    __api_domain__,
    __chat_domain__,
    __chat_domain_en__,
    __chat_domain_vi__,
    __compute_platform__,
    __domain__,
    __github_repo__,
    __orcid__,
    __principal_investigator__,
    __project__,
    __research_domain_en__,
    __research_domain_vi__,
    __version__,
)
from app.core.agro_physics_engine import (
    OPEN_SCIENCE_AZURE_AURORA_SKUS,
    VIETNAM_AGRO_ZONES,
    VirtualAgroSensorInput,
    build_h3_agro_delta_packet,
    evaluate_virtual_agro_sensor_twin,
    get_open_science_sku_manifest,
    get_vietnam_agro_zones,
    resolve_agro_zone_for_h3,
)
from app.core.foundry_chat_service import (
    DEFAULT_PRIMARY_MODEL,
    get_allowed_models,
    is_foundry_configured,
    run_foundry_agronomic_chat,
)
from app.core.gee_atlas_service import (
    get_gee_map_layers,
    is_gee_configured,
    sample_gee_point_telemetry,
)
from app.core.open_meteo_service import (
    fetch_reference_nwp_7d,
    get_nwp_egress_stats,
    is_nwp_configured,
)
from app.core.security_guard import (
    acquire_concurrency_slot,
    check_daily_token_budget,
    check_rate_limit,
    get_client_ip,
    is_researcher_authorized,
    is_session_enforcement_enabled,
    mint_session_token,
    record_token_usage,
    resolve_permitted_model,
    validate_vietnam_geofence,
    verify_session_token,
    verify_turnstile_token,
)

_LOGGER = logging.getLogger(__name__)
_IS_PRODUCTION = os.environ.get("ATLAS_ENV", "").strip().lower() == "production"
_MAX_REQUEST_BODY_BYTES = 32_768
_ALLOWED_LAND_USES = frozenset({"paddy", "orchard", "cropland", "farmland", "vineyard", "aquaculture"})


def _parse_allowed_origins() -> List[str]:
    raw = os.environ.get("ALLOWED_ORIGINS", "").strip()
    if raw:
        origins = [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
        if origins:
            return origins
    defaults = [
        "https://agricultureatlas.org",
        "https://www.agricultureatlas.org",
    ]
    if not _IS_PRODUCTION:
        defaults.extend(
            [
                "http://127.0.0.1:4321",
                "http://localhost:4321",
                "http://127.0.0.1:8090",
                "http://localhost:8090",
            ]
        )
    return defaults


app = FastAPI(
    title="Agriculture Atlas Virtual Agro-Sensor & Open-Science SKU Gateway",
    version=__version__,
    description=(
        "100% Non-Commercial Open-Science Reference Agronomic Indices & Zero-IoT "
        "Virtual Agro-Sensor Gateway (https://agricultureatlas.org | https://api.agricultureatlas.org)"
    ),
    docs_url=None if _IS_PRODUCTION else "/docs",
    redoc_url=None if _IS_PRODUCTION else "/redoc",
    openapi_url=None if _IS_PRODUCTION else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_parse_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "X-Atlas-Session",
        "X-Researcher-Key",
        "X-Admin-Refresh-Token",
    ],
)


@app.middleware("http")
async def enforce_max_body_size(request: Request, call_next: Any) -> Response:
    """Reject oversized HTTP request payloads before JSON parsing (32 KB cap)."""
    cl_header = request.headers.get("content-length")
    if cl_header:
        try:
            if int(cl_header) > _MAX_REQUEST_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Request payload exceeds 32 KB limit."},
                )
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})
    if request.method in ("POST", "PUT", "PATCH"):
        body = await request.body()
        if len(body) > _MAX_REQUEST_BODY_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request payload exceeds 32 KB limit."},
            )
    return await call_next(request)


class SessionExchangeRequest(BaseModel):
    turnstile_token: str = Field("", max_length=4096)


class ChatHistoryMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=1500)


class AgroChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2500)
    model: str = Field(DEFAULT_PRIMARY_MODEL, max_length=64)
    lang: str = Field("vi", max_length=8)
    h3_index: str = Field("8765b566affffff", pattern="^[0-9a-fA-F]{5,32}$")
    agro_zone_code: Optional[str] = Field(None, max_length=24)
    lat: Optional[float] = Field(None, ge=-90.0, le=90.0)
    lon: Optional[float] = Field(None, ge=-180.0, le=180.0)
    history: List[ChatHistoryMessage] = Field(default_factory=list, max_length=6)
    # Kept purely for backward compatibility with older clients; strictly ignored server-side.
    gee_telemetry: Optional[Dict[str, Any]] = None


def _finite_clamp(value: Any, fallback: float, lo: float, hi: float) -> float:
    try:
        num = float(value)
        if not math.isfinite(num):
            return fallback
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return fallback


def _resolve_zone_by_coords(lat: float, lon: float) -> str:
    """Resolve approximate Vietnam agro-ecological zone from WGS84 lat/lon."""
    if lon >= 110.2:
        return "VN_HS_TS"
    if lat >= 19.5:
        return "VN_RRD_NWM"
    if lat <= 11.2 and lon <= 107.0:
        return "VN_MKD"
    if 11.2 < lat <= 15.2 and 107.0 <= lon <= 108.95:
        return "VN_CH"
    return "VN_CCC"


def _evaluate_reading_with_server_context(
    h3_index: str,
    agro_zone_code: Optional[str],
    gee_telemetry: Optional[Dict[str, Any]],
    nwp_reference: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate 7 FAO-56 indices strictly from server-verified GEE & NWP observations."""
    zone = resolve_agro_zone_for_h3(h3_index=h3_index, requested_zone=agro_zone_code)
    defaults = zone["default_meteo"]
    gt = gee_telemetry if (isinstance(gee_telemetry, dict) and gee_telemetry.get("gee_live")) else {}
    nwp_today = (
        nwp_reference.get("today")
        if (isinstance(nwp_reference, dict) and nwp_reference.get("nwp_live") and isinstance(nwp_reference.get("today"), dict))
        else {}
    )

    t_min_raw = nwp_today.get("temp_min_c")
    if t_min_raw is None:
        t_min_raw = gt.get("temp_min_c")
    t_max_raw = nwp_today.get("temp_max_c")
    if t_max_raw is None:
        t_max_raw = gt.get("temp_max_c")

    t_min = _finite_clamp(t_min_raw, float(defaults["temp_min_c"]), -15.0, 50.0)
    t_max = _finite_clamp(t_max_raw, float(defaults["temp_max_c"]), -10.0, 55.0)
    if t_max < t_min:
        t_max = t_min

    rh_raw = nwp_today.get("rh_mean_pct")
    rh_val = _finite_clamp(rh_raw, float(defaults["relative_humidity_pct"]), 5.0, 100.0)

    wind_kmh = nwp_today.get("wind_max_kmh")
    wind_ms = _finite_clamp(
        (float(wind_kmh) / 3.6) if wind_kmh is not None else None,
        float(defaults["wind_speed_2m_ms"]),
        0.0,
        45.0,
    )

    precip_raw = nwp_today.get("precip_mm")
    if precip_raw is None:
        precip_raw = gt.get("precip_mm_day")
    precip = _finite_clamp(precip_raw, float(defaults["precip_mm_24h"]), 0.0, 600.0)

    soil_m = _finite_clamp(gt.get("soil_moisture_pct"), float(defaults["smap_surface_moisture_pct"]), 0.0, 100.0)
    ndwi_v = _finite_clamp(gt.get("ndwi"), float(defaults["ndwi_sentinel2"]), -1.0, 1.0)

    rad_raw = nwp_today.get("solar_mj_m2")
    if rad_raw is None:
        rad_raw = gt.get("solar_radiation_mj_m2_day")
    rad_v = _finite_clamp(rad_raw, float(defaults["solar_radiation_mj_m2_day"]), 2.0, 38.0)

    inferred_lu = str(gt.get("inferred_land_use") or "").strip().lower()
    land_use = inferred_lu if inferred_lu in _ALLOWED_LAND_USES else zone["default_land_use"]

    sensor_input = VirtualAgroSensorInput(
        h3_index=h3_index,
        agro_zone_code=zone["zone_code"],
        dominant_land_use=land_use,
        temp_min_c=t_min,
        temp_max_c=t_max,
        relative_humidity_pct=rh_val,
        wind_speed_2m_ms=wind_ms,
        solar_radiation_mj_m2_day=rad_v,
        precip_mm_24h=precip,
        elevation_m=float(defaults["elevation_m"]),
        smap_surface_moisture_pct=soil_m,
        sar_vh_vv_db=float(defaults["sar_vh_vv_db"]),
        ndwi_sentinel2=ndwi_v,
        estuary_salinity_g_l=float(defaults["estuary_salinity_g_l"]),
        canal_distance_m=float(defaults["canal_distance_m"]),
        tidal_surge_m=float(defaults["tidal_surge_m"]),
        crop_base_temp_c=float(zone["default_crop_base_temp_c"]),
        prior_gdd_accumulated=float(defaults["prior_gdd_accumulated"]),
    )
    reading = evaluate_virtual_agro_sensor_twin(sensor_input)
    payload = asdict(reading)
    payload["indicators"] = {
        "soil_moisture_root_zone": reading.soil_moisture_root_zone,
        "et0_mm_day": reading.et0_mm_day,
        "gdd_accumulated": reading.gdd_accumulated,
        "salinity_risk_index": reading.salinity_risk_index,
        "frost_risk_index": reading.frost_risk_index,
        "leaf_wetness_hours": reading.leaf_wetness_hours,
        "crop_stress_gravity_score": reading.crop_stress_gravity_score,
    }
    return payload


@app.get("/healthz", tags=["System"])
def healthz() -> Dict[str, Any]:
    """Liveness, Open-Science, and sovereignty readiness check for Agriculture Atlas Gateway."""
    return {
        "status": "ok",
        "project": __project__,
        "domain": __domain__,
        "chat_domain": __chat_domain__,
        "chat_domain_en": __chat_domain_en__,
        "chat_domain_vi": __chat_domain_vi__,
        "research_domain_en": __research_domain_en__,
        "research_domain_vi": __research_domain_vi__,
        "api_domain": __api_domain__,
        "github_repo": __github_repo__,
        "principal_investigator": __principal_investigator__,
        "orcid": __orcid__,
        "compute_platform": __compute_platform__,
        "version": __version__,
        "legal_posture": "100% Non-Commercial Open Science Public Good",
        "zero_domain_bleed": True,
        "air_gapped_open_science": True,
        "country_code": "VN",
        "sovereignty_verified": True,
        "vietnam_zone_count": len(VIETNAM_AGRO_ZONES),
        "sku_count": len(OPEN_SCIENCE_AZURE_AURORA_SKUS),
        "foundry_configured": is_foundry_configured(),
        "gee_configured": is_gee_configured(),
        "nwp_configured": is_nwp_configured(),
        "session_enforcement": is_session_enforcement_enabled(),
    }


@app.post("/api/v1/auth/session", tags=["Security & Turnstile"])
def exchange_turnstile_session(
    req: SessionExchangeRequest,
    request: Request,
) -> Dict[str, Any]:
    """Verify Cloudflare Turnstile token and mint a short-lived HMAC session token."""
    client_ip = get_client_ip(request.headers, request.client.host if request.client else None)
    allowed, retry_after = check_rate_limit("auth_session", client_ip, per_minute=10, per_hour=60)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many session verification requests. Please wait and retry.",
            headers={"Retry-After": str(retry_after)},
        )

    ok, reason = verify_turnstile_token(req.turnstile_token, client_ip)
    if not ok:
        raise HTTPException(
            status_code=403,
            detail="Security verification failed. Please complete the Cloudflare Turnstile check.",
        )

    ua = request.headers.get("user-agent", "")
    session = mint_session_token(client_ip=client_ip, user_agent=ua, ttl_seconds=1800)
    return {
        **session,
        "verified": True,
        "verification_mode": reason,
    }


@app.get("/api/v1/chat/models", tags=["Azure Foundry Agronomic Chat"])
def list_foundry_chat_models() -> Dict[str, Any]:
    """Return available Azure AI Foundry inference models and security tier policy."""
    return {
        "foundry_live": is_foundry_configured(),
        "default_model": DEFAULT_PRIMARY_MODEL,
        "sovereignty_guardrail": "VN_ISO_STRICT_TWO_LAYER",
        "domain_guardrail": "AGRONOMY_CLIMATE_FOUR_LAYER",
        "session_required": is_session_enforcement_enabled(),
        "models": get_allowed_models(),
    }


@app.get("/api/v1/weather/forecast", tags=["Open Atmospheric Model Reference (Track A)"])
def read_reference_atmospheric_nwp(
    request: Request,
    response: Response,
    lat: float = Query(..., ge=-85.0, le=85.0, description="WGS84 latitude (Vietnam pilot zone)"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="WGS84 longitude (Vietnam pilot zone)"),
    lang: str = Query("vi", max_length=8),
) -> Dict[str, Any]:
    """Return 7-day open numerical atmospheric model reference data (ECMWF IFS / GFS, cached 3h on 0.25 deg grid)."""
    try:
        validate_vietnam_geofence(lat, lon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    client_ip = get_client_ip(request.headers, request.client.host if request.client else None)
    allowed, retry_after = check_rate_limit("weather_forecast", client_ip, per_minute=20, per_hour=180)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Atmospheric reference rate limit exceeded. Please wait briefly.",
            headers={"Retry-After": str(retry_after)},
        )

    payload = fetch_reference_nwp_7d(lat=lat, lon=lon, lang=lang)
    response.headers["Cache-Control"] = "public, max-age=1800, s-maxage=3600"
    return {
        **payload,
        "egress_guard": {
            "grid_resolution_deg": 0.25,
            "cache_ttl_seconds": get_nwp_egress_stats()["cache_ttl_seconds"],
        },
    }


@app.post("/api/v1/chat", tags=["Azure Foundry Agronomic Chat"])
def post_agronomic_chat(
    req: AgroChatRequest,
    request: Request,
    x_atlas_session: Optional[str] = Header(default=None, alias="X-Atlas-Session"),
    x_researcher_key: Optional[str] = Header(default=None, alias="X-Researcher-Key"),
) -> Dict[str, Any]:
    """Grounded bilingual agronomy & climate reference chat with 4-layer guardrail and anti-abuse controls."""
    client_ip = get_client_ip(request.headers, request.client.host if request.client else None)
    researcher_ok = is_researcher_authorized(x_researcher_key)

    allowed, retry_after = check_rate_limit(
        "chat",
        client_ip,
        per_minute=20 if researcher_ok else 6,
        per_hour=120 if researcher_ok else 30,
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit reached for Agronomic Assistant. Please wait a moment before sending another question.",
            headers={"Retry-After": str(retry_after)},
        )

    if is_session_enforcement_enabled() and not researcher_ok:
        ua = request.headers.get("user-agent", "")
        if not verify_session_token(x_atlas_session, client_ip=client_ip, user_agent=ua):
            raise HTTPException(
                status_code=401,
                detail="Valid Cloudflare Turnstile session required (X-Atlas-Session).",
            )

    zone_code = req.agro_zone_code
    if zone_code is not None and zone_code not in VIETNAM_AGRO_ZONES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported agro_zone_code '{zone_code}'. Must be one of {list(VIETNAM_AGRO_ZONES.keys())}",
        )

    if req.lat is not None and req.lon is not None:
        try:
            validate_vietnam_geofence(req.lat, req.lon)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if zone_code is None:
            zone_code = _resolve_zone_by_coords(req.lat, req.lon)

    allowed_ids = [m["id"] for m in get_allowed_models()]
    effective_model, model_downgraded = resolve_permitted_model(
        requested_model=req.model,
        researcher_authorized=researcher_ok,
        allowed_model_ids=allowed_ids,
    )

    within_budget, _budget_stats = check_daily_token_budget()
    budget_degraded = not within_budget

    with acquire_concurrency_slot(client_ip, max_concurrent=4 if researcher_ok else 2) as acquired:
        if not acquired:
            raise HTTPException(
                status_code=429,
                detail="Too many concurrent chat requests from this network. Please wait for the active reply.",
                headers={"Retry-After": "10"},
            )

        # Zero-trust client policy: NEVER trust req.gee_telemetry from client payload.
        gee_data: Optional[Dict[str, Any]] = None
        nwp_ref: Optional[Dict[str, Any]] = None
        if req.lat is not None and req.lon is not None:
            if is_gee_configured():
                gee_data = sample_gee_point_telemetry(req.lat, req.lon)
            if is_nwp_configured():
                nwp_ref = fetch_reference_nwp_7d(req.lat, req.lon, lang=req.lang)

        grounded = _evaluate_reading_with_server_context(
            h3_index=req.h3_index,
            agro_zone_code=zone_code,
            gee_telemetry=gee_data,
            nwp_reference=nwp_ref,
        )

        try:
            chat_res = run_foundry_agronomic_chat(
                message=req.message,
                model=effective_model,
                lang=req.lang,
                history=[{"role": h.role, "content": h.content} for h in req.history],
                grounded_reading=grounded,
                gee_telemetry=gee_data,
                nwp_reference=nwp_ref,
                budget_degraded=budget_degraded,
                model_downgraded=model_downgraded,
            )
        except RuntimeError as exc:
            req_id = uuid.uuid4().hex[:12]
            _LOGGER.warning("Chat upstream failure [%s]: %s", req_id, exc)
            raise HTTPException(
                status_code=502,
                detail=f"Agronomic inference service temporarily unavailable (ref: {req_id}).",
            ) from exc

        if chat_res.get("foundry_live") and isinstance(chat_res.get("usage"), dict):
            total_toks = int(chat_res["usage"].get("total_tokens", 0) or 0)
            if total_toks > 0:
                record_token_usage(str(chat_res.get("model", effective_model)), total_toks)

    is_vi = req.lang.lower().startswith("vi")
    return {
        **chat_res,
        "grounded_reading": grounded,
        "gee_telemetry": gee_data,
        "nwp_reference": nwp_ref,
        "disclaimer": (
            "Chỉ số nông học và dữ liệu mô phỏng số trị khí quyển mở (ECMWF IFS / GFS) chỉ mang tính tham khảo, "
            "không phải bản tin dự báo hay cảnh báo khí tượng thủy văn chính thức (đối chiếu https://nchmf.gov.vn)."
            if is_vi
            else "Reference agronomic indices and open atmospheric model data (ECMWF IFS / GFS) only. "
            "Not official weather forecasts or statutory warnings (verify at https://nchmf.gov.vn)."
        ),
    }


@app.get("/api/v1/gee/layers", tags=["Google Earth Engine Atlas"])
def read_gee_map_layers(
    response: Response,
    refresh: bool = Query(False, description="Admin-only force refresh (requires X-Admin-Refresh-Token)"),
    x_admin_refresh_token: Optional[str] = Header(default=None, alias="X-Admin-Refresh-Token"),
) -> Dict[str, Any]:
    """Return live Google Earth Engine XYZ map tile URLs (cached 90m, single-flight protected)."""
    allow_refresh = False
    if refresh:
        expected = os.environ.get("ADMIN_REFRESH_TOKEN", "").strip()
        if expected and x_admin_refresh_token and hmac.compare_digest(x_admin_refresh_token.strip(), expected):
            allow_refresh = True
    response.headers["Cache-Control"] = "public, max-age=1800"
    return get_gee_map_layers(force_refresh=allow_refresh)


@app.get("/api/v1/gee/sample", tags=["Google Earth Engine Atlas"])
def read_gee_point_sample(
    request: Request,
    response: Response,
    lat: float = Query(..., ge=-85.0, le=85.0, description="WGS84 latitude (Vietnam pilot zone)"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="WGS84 longitude (Vietnam pilot zone)"),
    h3_index: str = Query("8765b566affffff", pattern="^[0-9a-fA-F]{5,32}$"),
    agro_zone_code: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Sample live Google Earth Engine satellite observations at (lat, lon) and compute 7 FAO-56 indices."""
    try:
        validate_vietnam_geofence(lat, lon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    client_ip = get_client_ip(request.headers, request.client.host if request.client else None)
    allowed, retry_after = check_rate_limit("gee_sample", client_ip, per_minute=15, per_hour=120)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Satellite telemetry rate limit exceeded. Please wait briefly.",
            headers={"Retry-After": str(retry_after)},
        )

    if agro_zone_code is not None and agro_zone_code not in VIETNAM_AGRO_ZONES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported agro_zone_code '{agro_zone_code}'. Must be one of {list(VIETNAM_AGRO_ZONES.keys())}",
        )
    zone_code = agro_zone_code or _resolve_zone_by_coords(lat, lon)
    gee_data = sample_gee_point_telemetry(lat, lon)
    nwp_ref = fetch_reference_nwp_7d(lat, lon) if is_nwp_configured() else None
    reading = _evaluate_reading_with_server_context(
        h3_index=h3_index,
        agro_zone_code=zone_code,
        gee_telemetry=gee_data,
        nwp_reference=nwp_ref,
    )
    response.headers["Cache-Control"] = "public, max-age=600"
    return {
        "gee_telemetry": gee_data,
        "reading": reading,
        "indicators": reading["indicators"],
    }


@app.get("/api/v1/agro/vietnam-zones", tags=["Agro-Atlas Vietnam Pilot"])
def read_vietnam_agro_zones() -> Dict[str, Any]:
    """Return Phase 1 Vietnam 5 Agro-Ecological Zones including Hoang Sa & Truong Sa."""
    return get_vietnam_agro_zones()


@app.get("/api/v1/agro/sku-manifest", tags=["Open-Science Azure Aurora SKUs"])
def read_open_science_sku_manifest() -> Dict[str, Any]:
    """Return the 4 Open-Science Azure/Aurora & NVIDIA Earth-2 Agro SKUs (AA-SKU-1 to AA-SKU-4)."""
    return get_open_science_sku_manifest()


@app.get("/api/v1/agro/h3/{h3_index}", tags=["Virtual Agro-Sensor Twin"])
def read_h3_virtual_sensor_twin(
    h3_index: str = Path(..., pattern="^[0-9a-fA-F]{5,32}$", description="H3 Res-7 or Res-8 index"),
    agro_zone_code: Optional[str] = Query(
        None, description="Optional Vietnam Agro-Ecological Zone code (VN_MKD, VN_CH, VN_RRD_NWM, VN_CCC, VN_HS_TS)"
    ),
    dominant_land_use: Optional[Literal["paddy", "orchard", "cropland", "farmland", "vineyard", "aquaculture"]] = Query(
        None, description="OvertureMaps land_use subtype (paddy, orchard, cropland, farmland, vineyard, aquaculture)"
    ),
    temp_min_c: Optional[float] = Query(None, ge=-15.0, le=50.0),
    temp_max_c: Optional[float] = Query(None, ge=-10.0, le=55.0),
    relative_humidity_pct: Optional[float] = Query(None, ge=1.0, le=100.0),
    wind_speed_2m_ms: Optional[float] = Query(None, ge=0.0, le=45.0),
    solar_radiation_mj_m2_day: Optional[float] = Query(None, ge=0.0, le=45.0),
    precip_mm_24h: Optional[float] = Query(None, ge=0.0, le=600.0),
    elevation_m: Optional[float] = Query(None, ge=-20.0, le=4500.0),
    smap_surface_moisture_pct: Optional[float] = Query(None, ge=0.0, le=100.0),
    sar_vh_vv_db: Optional[float] = Query(None, ge=-35.0, le=5.0),
    ndwi_sentinel2: Optional[float] = Query(None, ge=-1.0, le=1.0),
    estuary_salinity_g_l: Optional[float] = Query(None, ge=0.0, le=40.0),
    canal_distance_m: Optional[float] = Query(None, ge=1.0, le=50000.0),
    tidal_surge_m: Optional[float] = Query(None, ge=-2.0, le=6.0),
    crop_base_temp_c: Optional[float] = Query(None, ge=0.0, le=25.0),
    prior_gdd_accumulated: Optional[float] = Query(None, ge=0.0, le=5000.0),
) -> Dict[str, Any]:
    """Compute the 7 Virtual Agro-Sensor Twin indicators + 3-Color Traffic Light for an H3 cell."""
    if agro_zone_code is not None and agro_zone_code not in VIETNAM_AGRO_ZONES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported agro_zone_code '{agro_zone_code}'. Must be one of {list(VIETNAM_AGRO_ZONES.keys())}",
        )

    zone = resolve_agro_zone_for_h3(h3_index=h3_index, requested_zone=agro_zone_code)
    defaults = zone["default_meteo"]

    t_min = temp_min_c if temp_min_c is not None else defaults["temp_min_c"]
    t_max = temp_max_c if temp_max_c is not None else max(t_min, defaults["temp_max_c"])
    if t_max < t_min:
        t_max = t_min

    sensor_input = VirtualAgroSensorInput(
        h3_index=h3_index,
        agro_zone_code=zone["zone_code"],
        dominant_land_use=dominant_land_use or zone["default_land_use"],
        temp_min_c=t_min,
        temp_max_c=t_max,
        relative_humidity_pct=(
            relative_humidity_pct
            if relative_humidity_pct is not None
            else defaults["relative_humidity_pct"]
        ),
        wind_speed_2m_ms=(
            wind_speed_2m_ms if wind_speed_2m_ms is not None else defaults["wind_speed_2m_ms"]
        ),
        solar_radiation_mj_m2_day=(
            solar_radiation_mj_m2_day
            if solar_radiation_mj_m2_day is not None
            else defaults["solar_radiation_mj_m2_day"]
        ),
        precip_mm_24h=precip_mm_24h if precip_mm_24h is not None else defaults["precip_mm_24h"],
        elevation_m=elevation_m if elevation_m is not None else defaults["elevation_m"],
        smap_surface_moisture_pct=(
            smap_surface_moisture_pct
            if smap_surface_moisture_pct is not None
            else defaults["smap_surface_moisture_pct"]
        ),
        sar_vh_vv_db=sar_vh_vv_db if sar_vh_vv_db is not None else defaults["sar_vh_vv_db"],
        ndwi_sentinel2=(
            ndwi_sentinel2 if ndwi_sentinel2 is not None else defaults["ndwi_sentinel2"]
        ),
        estuary_salinity_g_l=(
            estuary_salinity_g_l
            if estuary_salinity_g_l is not None
            else defaults["estuary_salinity_g_l"]
        ),
        canal_distance_m=(
            canal_distance_m if canal_distance_m is not None else defaults["canal_distance_m"]
        ),
        tidal_surge_m=tidal_surge_m if tidal_surge_m is not None else defaults["tidal_surge_m"],
        crop_base_temp_c=(
            crop_base_temp_c
            if crop_base_temp_c is not None
            else zone["default_crop_base_temp_c"]
        ),
        prior_gdd_accumulated=(
            prior_gdd_accumulated
            if prior_gdd_accumulated is not None
            else defaults["prior_gdd_accumulated"]
        ),
    )

    reading = evaluate_virtual_agro_sensor_twin(sensor_input)
    payload = asdict(reading)
    payload["indicators"] = {
        "soil_moisture_root_zone": reading.soil_moisture_root_zone,
        "et0_mm_day": reading.et0_mm_day,
        "gdd_accumulated": reading.gdd_accumulated,
        "salinity_risk_index": reading.salinity_risk_index,
        "frost_risk_index": reading.frost_risk_index,
        "leaf_wetness_hours": reading.leaf_wetness_hours,
        "crop_stress_gravity_score": reading.crop_stress_gravity_score,
    }
    return payload


@app.get("/api/v1/agro/delta-packet/{h3_index}", tags=["Offline Field Delta Packet (<5KB)"])
def read_h3_agro_delta_packet(
    h3_index: str = Path(..., pattern="^[0-9a-fA-F]{5,32}$", description="H3 Res-7 or Res-8 index"),
    agro_zone_code: Optional[str] = Query(
        None, description="Optional Vietnam Agro-Ecological Zone code"
    ),
    forecast_days: int = Query(14, ge=1, le=30, description="Forecast horizon in days (default 14)"),
) -> Dict[str, Any]:
    """Generate a zlib-compressed 14-day Offline Field Delta Packet guaranteed < 5 KB (< 5120 bytes)."""
    if agro_zone_code is not None and agro_zone_code not in VIETNAM_AGRO_ZONES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported agro_zone_code '{agro_zone_code}'. Must be one of {list(VIETNAM_AGRO_ZONES.keys())}",
        )
    return build_h3_agro_delta_packet(
        h3_index=h3_index,
        agro_zone_code=agro_zone_code,
        forecast_days=forecast_days,
    )


_PROJECT_ROOT = FilePath(__file__).resolve().parents[3]
_WEB_ATLAS_DIR = _PROJECT_ROOT / "apps" / "agriatlas-web"
_MOBILE_SIM_FILE = (
    _PROJECT_ROOT
    / "apps"
    / "agriatlas-mobile-zero-literacy"
    / "preview"
    / "zero-literacy-simulator.html"
)


@app.get("/", include_in_schema=False)
def serve_web_scientific_atlas() -> FileResponse:
    """Serve the Web Scientific Atlas (https://agricultureatlas.org/vi/chat) root UI."""
    return FileResponse(_WEB_ATLAS_DIR / "index.html", media_type="text/html")


@app.get("/mobile", include_in_schema=False)
def serve_mobile_zero_literacy_simulator() -> FileResponse:
    """Serve the Zero-Literacy Sensory Mobile UX interactive simulator."""
    return FileResponse(_MOBILE_SIM_FILE, media_type="text/html")


if (_WEB_ATLAS_DIR / "styles").is_dir():
    app.mount(
        "/styles",
        StaticFiles(directory=str(_WEB_ATLAS_DIR / "styles")),
        name="web_styles",
    )

if (_WEB_ATLAS_DIR / "js").is_dir():
    app.mount(
        "/js",
        StaticFiles(directory=str(_WEB_ATLAS_DIR / "js")),
        name="web_js",
    )


def run_zero_footprint_server(host: str = "127.0.0.1", port: int = 8090) -> None:
    """
    Zero-Disk-Footprint Thread-Safe HTTP/ASGI Preview Server on Mac (0 MB pip/Docker overhead).
    Routes all TCP HTTP requests on `http://127.0.0.1:8090` with no-cache headers and thread lock.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from fastapi.testclient import TestClient

    asgi_client = TestClient(app)
    asgi_lock = threading.Lock()

    class FastAPIBridgeHandler(BaseHTTPRequestHandler):
        def _handle(self, method: str) -> None:
            body_in = b""
            if method == "POST":
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length > _MAX_REQUEST_BODY_BYTES:
                    self.send_response(413)
                    self.end_headers()
                    return
                body_in = self.rfile.read(length) if length > 0 else b""
            with asgi_lock:
                if method == "OPTIONS":
                    resp = asgi_client.options(self.path)
                elif method == "POST":
                    resp = asgi_client.post(
                        self.path,
                        content=body_in,
                        headers={"Content-Type": self.headers.get("Content-Type", "application/json")},
                    )
                else:
                    resp = asgi_client.get(self.path)
            self.send_response(resp.status_code)
            for key, val in resp.headers.items():
                if key.lower() not in (
                    "content-length",
                    "transfer-encoding",
                    "connection",
                    "server",
                    "date",
                    "cache-control",
                ):
                    self.send_header(key, val)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            body = b"" if method in ("HEAD", "OPTIONS") else resp.content
            self.send_header("Content-Length", str(len(resp.content) if method == "HEAD" else len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_HEAD(self) -> None:
            self._handle("HEAD")

        def do_OPTIONS(self) -> None:
            self._handle("OPTIONS")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((host, port), FastAPIBridgeHandler)
    print(f"Agriculture Atlas Local Server listening on http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    run_zero_footprint_server()
