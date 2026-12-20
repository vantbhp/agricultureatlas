"""Azure AI Foundry Agronomic Reference Chat Service for Agriculture Atlas.

Connects server-side to configured Azure AI Foundry OpenAI-compatible deployments
(`gpt-4.1-mini`, `gpt-4.1`, `gpt-5-nano`, `gpt-5.1`) using strictly environment-based
credentials (`FOUNDRY_ENDPOINT`, `FOUNDRY_KEY`) so no secrets or external project names
ever enter source control or client bundles.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

DEFAULT_ALLOWED_MODELS: tuple[str, ...] = (
    "gpt-4.1-mini",
    "gpt-4.1",
    "gpt-5-nano",
    "gpt-5.1",
)

MODEL_METADATA: Dict[str, Dict[str, str]] = {
    "gpt-4.1-mini": {
        "id": "gpt-4.1-mini",
        "label_en": "GPT-4.1 Mini (Default · Fast)",
        "label_vi": "GPT-4.1 Mini (Mặc định · Nhanh)",
        "tier": "balanced",
        "provider": "Azure AI Foundry",
    },
    "gpt-4.1": {
        "id": "gpt-4.1",
        "label_en": "GPT-4.1 (Deep Agronomic Synthesis)",
        "label_vi": "GPT-4.1 (Phân tích Nông học Sâu)",
        "tier": "flagship_standard",
        "provider": "Azure AI Foundry",
    },
    "gpt-5-nano": {
        "id": "gpt-5-nano",
        "label_en": "GPT-5 Nano (Fast Reasoning)",
        "label_vi": "GPT-5 Nano (Suy luận Nhanh)",
        "tier": "reasoning_fast",
        "provider": "Azure AI Foundry",
    },
    "gpt-5.1": {
        "id": "gpt-5.1",
        "label_en": "GPT-5.1 (Flagship Reasoning)",
        "label_vi": "GPT-5.1 (Suy luận Chuyên sâu)",
        "tier": "reasoning_flagship",
        "provider": "Azure AI Foundry",
    },
}


def get_allowed_models() -> List[Dict[str, str]]:
    """Return enabled Azure AI Foundry model descriptors."""
    raw = os.environ.get("FOUNDRY_ALLOWED_MODELS", "")
    if raw.strip():
        ids = [m.strip() for m in raw.split(",") if m.strip()]
    else:
        ids = list(DEFAULT_ALLOWED_MODELS)
    models: List[Dict[str, str]] = []
    for mid in ids:
        meta = MODEL_METADATA.get(
            mid,
            {
                "id": mid,
                "label_en": mid,
                "label_vi": mid,
                "tier": "custom",
                "provider": "Azure AI Foundry",
            },
        )
        models.append(dict(meta))
    return models


def is_foundry_configured() -> bool:
    """Return True when both FOUNDRY_ENDPOINT and FOUNDRY_KEY are present in env."""
    return bool(os.environ.get("FOUNDRY_ENDPOINT", "").strip() and os.environ.get("FOUNDRY_KEY", "").strip())


def _build_system_prompt(
    lang: str,
    grounded_reading: Dict[str, Any],
    gee_telemetry: Optional[Dict[str, Any]],
) -> str:
    """Construct a strict, scientifically grounded system prompt compliant with Vietnam KTTV Law."""
    is_vi = lang.lower().startswith("vi")
    zone_name = grounded_reading.get("agro_zone_name_vi" if is_vi else "agro_zone_name_en", "")
    h3_idx = grounded_reading.get("h3_index", "")
    ind = grounded_reading.get("indicators", {})
    gee_summary = json.dumps(gee_telemetry or {}, ensure_ascii=False)

    if is_vi:
        return (
            "Bạn là Trợ lý Nghiên cứu Nông học của Agriculture Atlas (https://agricultureatlas.org), "
            "một sáng kiến Khoa học Mở 100% phi thương mại phục vụ nông dân và nhà nghiên cứu (UN SDG #2 & #13).\n"
            "QUY TẮC BẮT BUỘC:\n"
            "1. TUÂN THỦ LUẬT KHÍ TƯỢNG THỦY VĂN VIỆT NAM (Luật 90/2015/QH13 & Nghị định 38/2016/NĐ-CP): "
            "Mọi thông số bạn trình bày chỉ là 'chỉ số nông học tham khảo' và 'mức chú ý nông học' tính từ công thức vật lý "
            "FAO-56 Penman-Monteith và dữ liệu viễn thám Google Earth Engine. TUYỆT ĐỐI KHÔNG tự nhận là 'bản tin dự báo thời tiết', "
            "'dự báo khí tượng thủy văn' hay 'cảnh báo thiên tai chính thức'; luôn khuyên bà con đối chiếu cơ quan KTTV địa phương "
            "và cán bộ khuyến nông khi có diễn biến cực đoan.\n"
            "2. CHỈ BÁM SÁT DỮ LIỆU THỰC TẾ ĐƯỢC CẤP DƯỚI ĐÂY — không bịa thêm số liệu đo đạc ngoài ngữ cảnh.\n"
            "3. Khi giải thích cho nông dân, ưu tiên câu ngắn, rõ ràng, dễ hiểu; có thể quy đổi lượng nước tham khảo sang đơn vị "
            "dân dã (đốt ngón tay ≈ 20mm mực nước ruộng, 1 xô 10 lít/gốc ≈ 2.5mm). Luôn giữ chủ quyền Việt Nam đối với Hoàng Sa (Đà Nẵng) và Trường Sa (Khánh Hòa).\n\n"
            f"NGỮ CẢNH Ô LƯỚI H3 HIỆN TẠI:\n"
            f"- Ô H3: {h3_idx} | Vùng: {zone_name} ({grounded_reading.get('agro_zone_code')})\n"
            f"- Mức chú ý Đèn Giao Thông: {grounded_reading.get('traffic_light')} | Loại đất: {grounded_reading.get('dominant_land_use')}\n"
            f"- 7 Chỉ số FAO-56 tham khảo: {json.dumps(ind, ensure_ascii=False)}\n"
            f"- Quan trắc vệ tinh Google Earth Engine (trực tiếp): {gee_summary}\n"
        )

    return (
        "You are the Open-Science Agronomic Reference Assistant for Agriculture Atlas (https://agricultureatlas.org), "
        "a 100% non-commercial public-good research initiative (UN SDG #2 & #13).\n"
        "MANDATORY RULES:\n"
        "1. EPISTEMIC & REGULATORY BOUNDARY: All outputs are strictly 'reference agronomic indices' and research analysis "
        "computed from FAO-56 Penman-Monteith physics and Google Earth Engine satellite observations. NEVER present outputs "
        "as official weather forecasts, hydrometeorological bulletins, or statutory disaster warnings.\n"
        "2. GROUNDING: Base every numeric reference strictly on the H3 sensor context and Google Earth Engine observations below; "
        "never fabricate unmeasured observations or field trial scores.\n"
        "3. CLARITY: Provide concise, practical, science-grounded explanations with clear units (mm/day, %, g/L, hours) and "
        "actionable agronomic context (e.g., irrigation water balance, salinity lockout when estuary risk is elevated, fungal leaf-wetness hygiene).\n\n"
        f"ACTIVE H3 CELL CONTEXT:\n"
        f"- H3 Cell: {h3_idx} | Zone: {zone_name} ({grounded_reading.get('agro_zone_code')})\n"
        f"- Traffic Light Band: {grounded_reading.get('traffic_light')} | Land Use: {grounded_reading.get('dominant_land_use')}\n"
        f"- 7 FAO-56 Reference Indices: {json.dumps(ind, ensure_ascii=False)}\n"
        f"- Live Google Earth Engine Telemetry: {gee_summary}\n"
    )


def _offline_fallback_reply(
    lang: str,
    grounded_reading: Dict[str, Any],
    gee_telemetry: Optional[Dict[str, Any]],
) -> str:
    """Deterministic fallback reply used only when Azure AI Foundry env credentials are absent."""
    ind = grounded_reading.get("indicators", {})
    if lang.lower().startswith("vi"):
        gee_line = ""
        if gee_telemetry and gee_telemetry.get("gee_live"):
            gee_line = (
                f"\n- Quan trắc Google Earth Engine trực tiếp: NDVI = {gee_telemetry.get('ndvi')}, "
                f"NDWI = {gee_telemetry.get('ndwi')}, Lớp phủ = {gee_telemetry.get('worldcover_label')}."
            )
        return (
            f"Chỉ số nông học tham khảo tại ô H3 `{grounded_reading.get('h3_index')}` "
            f"({grounded_reading.get('agro_zone_name_vi')}):\n"
            f"- Ẩm đất vùng rễ: **{ind.get('soil_moisture_root_zone')}%** · Bốc thoát hơi ET0: **{ind.get('et0_mm_day')} mm/ngày**\n"
            f"- Tích ôn GDD: **{ind.get('gdd_accumulated')}** · Ngưỡng chú ý mặn: **{ind.get('salinity_risk_index')}/100** · "
            f"Sương muối: **{ind.get('frost_risk_index')}/100** · Ướt lá: **{ind.get('leaf_wetness_hours')} giờ**\n"
            f"- Điểm áp lực cây trồng: **{ind.get('crop_stress_gravity_score')}/100** (Đèn `{grounded_reading.get('traffic_light')}`)"
            f"{gee_line}\n\n"
            f"{grounded_reading.get('voice_advisory_vi', '')}\n"
            "*(Lưu ý: Đây là chế độ tham khảo vật lý FAO-56 cục bộ khi cụm suy luận Azure AI Foundry chưa cấu hình biến môi trường.)*"
        )
    return (
        f"Reference agronomic indices for H3 cell `{grounded_reading.get('h3_index')}` "
        f"({grounded_reading.get('agro_zone_name_en')}): "
        f"Root-zone soil moisture {ind.get('soil_moisture_root_zone')}%, "
        f"FAO-56 ET0 {ind.get('et0_mm_day')} mm/day, "
        f"GDD {ind.get('gdd_accumulated')}, "
        f"salinity index {ind.get('salinity_risk_index')}/100, "
        f"frost index {ind.get('frost_risk_index')}/100, "
        f"leaf wetness {ind.get('leaf_wetness_hours')} h, "
        f"composite crop stress {ind.get('crop_stress_gravity_score')}/100 ({grounded_reading.get('traffic_light')}). "
        "(Deterministic FAO-56 fallback active because Azure AI Foundry credentials are not configured in this environment.)"
    )


def run_foundry_agronomic_chat(
    *,
    message: str,
    model: str,
    lang: str,
    history: List[Dict[str, str]],
    grounded_reading: Dict[str, Any],
    gee_telemetry: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute a grounded agronomic reference chat completion via Azure AI Foundry."""
    allowed_ids = {m["id"] for m in get_allowed_models()}
    selected_model = model if model in allowed_ids else (
        os.environ.get("FOUNDRY_DEPLOYMENT", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
    )
    if selected_model not in allowed_ids:
        selected_model = "gpt-4.1-mini"

    t0 = time.monotonic()

    if not is_foundry_configured():
        return {
            "reply": _offline_fallback_reply(lang, grounded_reading, gee_telemetry),
            "model": selected_model,
            "mode": "deterministic_fallback",
            "foundry_live": False,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

    endpoint = os.environ["FOUNDRY_ENDPOINT"].rstrip("/")
    api_key = os.environ["FOUNDRY_KEY"].strip()
    api_version = os.environ.get("FOUNDRY_API_VERSION", "2025-01-01-preview").strip()
    url = f"{endpoint}/openai/deployments/{selected_model}/chat/completions?api-version={api_version}"

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": _build_system_prompt(lang, grounded_reading, gee_telemetry)}
    ]
    # Keep last 6 turns bounded for safe context & fast latency
    for item in history[-6:]:
        role = item.get("role", "")
        content = str(item.get("content", "")).strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:2000]})
    messages.append({"role": "user", "content": message.strip()[:3000]})

    is_reasoning_model = selected_model.startswith("gpt-5") or selected_model.startswith("o1") or selected_model.startswith("o3")
    payload: Dict[str, Any] = {"messages": messages}
    if is_reasoning_model:
        # Reasoning models spend part of max_completion_tokens on internal thought tokens
        payload["max_completion_tokens"] = 2048
        payload["reasoning_effort"] = "low"
    else:
        payload["max_tokens"] = 1200
        payload["temperature"] = 0.3

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choice = (data.get("choices") or [{}])[0]
        reply_text = (choice.get("message", {}).get("content") or "").strip()
        usage = data.get("usage") or {}
        if not reply_text:
            reply_text = _offline_fallback_reply(lang, grounded_reading, gee_telemetry)
        return {
            "reply": reply_text,
            "model": selected_model,
            "mode": "azure_foundry_live",
            "foundry_live": True,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens", 0)),
                "completion_tokens": int(usage.get("completion_tokens", 0)),
                "total_tokens": int(usage.get("total_tokens", 0)),
            },
        }
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")[:240]
        raise RuntimeError(f"Azure AI Foundry HTTP {exc.code}: {err_body}") from exc
    except Exception as exc:
        raise RuntimeError(f"Azure AI Foundry request failed: {type(exc).__name__}: {exc}") from exc
