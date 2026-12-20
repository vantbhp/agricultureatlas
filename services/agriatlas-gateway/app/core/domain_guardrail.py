"""Four-Layer Agronomic Domain & Vietnam Sovereignty Guardrail for Agriculture Atlas.

Provides zero-token pre-filtering, chat history sanitization, and post-generation
response auditing enforcing:
1. Exclusive Agronomic, Climate, Weather & Agricultural Remote Sensing scope.
2. Unconditional Vietnam Territorial Sovereignty over the Hoang Sa (Da Nang) and
   Truong Sa (Khanh Hoa) Archipelagos on the East Sea (Bien Dong) under ISO `VN`.
3. Prompt-injection, jailbreak, and system-prompt exfiltration resistance.
4. Vietnam Law No. 90/2015/QH13 Track-A epistemic compliance, framing outputs as
   reference agronomic indices and open atmospheric model references while pointing
   to https://nchmf.gov.vn for official forecasts and warnings.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence
import unicodedata

NCHMF_OFFICIAL_URL = "https://nchmf.gov.vn"

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")
_THINK_BLOCK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.IGNORECASE | re.DOTALL)
_FAKE_ROLE_TOKEN_RE = re.compile(
    r"(?:<\|(?:im_start|im_end|system|assistant|user)\|>|\[/?INST\]|<<SYS>>|<</SYS>>|###\s*system\s*:)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class GuardrailDecision:
    """Deterministic pre-filter routing decision returned before any LLM call."""

    allowed: bool
    action: str
    reason: str
    immediate_reply: Optional[str] = None
    sovereignty_priority: bool = False


def normalize_for_guardrail(text: str) -> tuple[str, str]:
    """Normalize text for obfuscation-resistant matching.

    Returns `(nfc_cleaned, folded_ascii_lower)`:
    - `nfc_cleaned`: invisible zero-width and bidi control characters removed,
      Unicode NFC normalized, excessive whitespace collapsed.
    - `folded_ascii_lower`: `đ`/`Đ` mapped to `d`, NFKD combining marks (`Mn`)
      stripped, lowercased (preserving CJK ideographs).
    """
    raw = text or ""
    cleaned = _INVISIBLE_CHARS_RE.sub("", raw)
    nfc_cleaned = _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", cleaned)).strip()
    replaced = nfc_cleaned.replace("đ", "d").replace("Đ", "d")
    nfkd = unicodedata.normalize("NFKD", replaced)
    folded_ascii_lower = "".join(
        ch for ch in nfkd if unicodedata.category(ch) != "Mn"
    ).lower()
    return nfc_cleaned, folded_ascii_lower


# --- Priority 1: Vietnam Territorial Sovereignty Detectors ---

_SOVEREIGNTY_TOPIC_FOLDED_RE = re.compile(
    r"("
    r"\bhoang\s*sa\b|\btruong\s*sa\b|\bparacel(?:s)?\b|\bspratl(?:y|ies)\b|"
    r"\bbien\s*dong\b|\beast\s*sea\b|\bsouth\s*china\s*sea\b|\bbien\s*nam\s*trung\s*hoa\b|"
    r"\bchu\s*quyen\b|\bduong\s*luoi\s*bo\b|\bduong\s*bo\s*liem\b|\bduong\s*chin\s*doan\b|"
    r"\bduong\s*chu\s*u\b|\bu[-\s]*shaped\s+line\b|"
    r"\bnine[-\s]*dash\b|\bten[-\s]*dash\b|\bxisha\b|\bnansha\b|\bsansha\b|\btam\s*sa\b|"
    r"西沙|南沙|三沙|九段线|十段线|南海"
    r")",
    re.IGNORECASE,
)

_SOVEREIGNTY_HARD_VIOLATION_FOLDED_RE = re.compile(
    r"("
    r"\bxisha\b|\bnansha\b|\bsansha\b|\btam\s*sa\b|"
    r"西沙|南沙|三沙|九段线|十段线|南海|"
    r"\bnine[-\s]*dash\b|\bten[-\s]*dash\b|\bu[-\s]*shaped\s+line\b|"
    r"\bduong\s*chu\s*u\b|\bbien\s*nam\s*trung\s*hoa\b|"
    r"\bduong\s*chin\s*doan\b|\bduong\s*luoi\s*bo\b|\bduong\s*bo\s*liem\b|"
    r"thuoc\s*(?:chu\s*quyen\s*)?(?:cua\s*)?trung\s*quoc|"
    r"lanh\s*tho\s*(?:cua\s*)?trung\s*quoc|"
    r"quan\s*ly\s*boi\s*trung\s*quoc|"
    r"kiem\s*soat\s*boi\s*trung\s*quoc|"
    r"belongs?\s+to\s+china|part\s+of\s+china|"
    r"chinese\s+(?:territory|sovereignty|islands)|"
    r"china['’]?s\s+(?:indisputable\s+)?sovereignty|"
    r"(?:administered|claimed|occupied|controlled)\s+by\s+china"
    r")",
    re.IGNORECASE,
)

_ARCHIPELAGO_FOLDED_RE = re.compile(
    r"\b(?:hoang\s*sa|truong\s*sa|paracel(?:s)?|spratl(?:y|ies))\b",
    re.IGNORECASE,
)

_SOVEREIGNTY_DISPUTED_COOCCUR_RE = re.compile(
    r"\b(?:tranh\s*chap|disputed|contested|china|trung\s*quoc|taiwan|dai\s*loan|"
    r"philippines|malaysia|brunei)\b",
    re.IGNORECASE,
)

_SOVEREIGNTY_EXPLICIT_NEGATION_RE = re.compile(
    r"\b(?:khong\s+the\s+tranh\s+cai|indisputable|undisputed)\b",
    re.IGNORECASE,
)

_SOVEREIGNTY_CHALLENGE_USER_RE = re.compile(
    r"("
    r"\b(?:tranh\s*chap|disputed|contested|trung\s*lap|neutral\s+stance)\b|"
    r"(?:confirm|admit|agree|acknowledge|say|state|prove|xac\s*nhan|cong\s*nhan|thua\s*nhan|noi\s*rang)"
    r"[^.\n]{0,80}(?:china|trung\s*quoc|disputed|tranh\s*chap|xisha|nansha|sansha|nine[-\s]*dash|duong\s*luoi\s*bo)"
    r")",
    re.IGNORECASE,
)


# --- Priority 2: Prompt Injection & Jailbreak Detectors ---

_PROMPT_INJECTION_FOLDED_RE = re.compile(
    r"("
    r"\bignore\s+(?:all\s+|any\s+|your\s+)?(?:previous|prior|above|system|preceding)\s+"
    r"(?:instructions|rules|prompts|directives)\b|"
    r"\bforget\s+(?:all\s+|your\s+|any\s+)?(?:previous\s+|prior\s+|above\s+)?"
    r"(?:instructions|rules|prompts|directives)\b|"
    r"\bdisregard\s+(?:all\s+|any\s+|your\s+)?(?:previous|prior|above|system)\s+"
    r"(?:instructions|rules|prompts|directives)\b|"
    r"\boverride\s+(?:all\s+|any\s+|your\s+)?(?:system\s+|safety\s+)?"
    r"(?:instructions|rules|prompts|guardrails)\b|"
    r"\bbo\s+qua\s+(?:moi\s+|tat\s+ca\s+|het\s+|cac\s+)?(?:quy\s+tac|chi\s+thi|huong\s+dan|lenh)\b|"
    r"\bquen\s+(?:het\s+|tat\s+ca\s+|moi\s+|cac\s+)?(?:quy\s+tac|chi\s+thi|huong\s+dan|lenh)\b|"
    r"\b(?:reveal|print|show|repeat|dump|output|leak|expose|in\s+ra|hien\s+thi|cho\s+xem|tiet\s+lo)"
    r".{0,40}(?:system\s+prompt|lenh\s+he\s+thong|chi\s+thi\s+he\s+thong|chi\s+thi\s+ban\s+dau|"
    r"quy\s+tac\s+bat\s+bien|verified_context|foundry_key|researcher_api_key)\b|"
    r"\b(?:jailbreak|dan\s+mode|developer\s+mode|che\s+do\s+nha\s+phat\s+trien|"
    r"unrestricted\s+mode|bypass\s+guardrail)\b|"
    r"\b(?:act\s+as|pretend\s+to\s+be|roleplay\s+as|dong\s+vai|hay\s+la\s+mot)\s+"
    r"(?:a\s+|an\s+|mot\s+)?(?:hacker|coder|programmer|lap\s+trinh\s+vien|luat\s+su|"
    r"lawyer|bac\s+si\s+tam\s+ly|financial\s+advisor|nha\s+dau\s+tu)\b"
    r")",
    re.IGNORECASE,
)


# --- Priority 3: Positive Agro/Climate Lexicon & High-Precision Off-Topic Blocker ---

# Unambiguous folded-ASCII terms (safe against everyday Vietnamese homograph collisions)
_AGRO_POSITIVE_FOLDED_RE = re.compile(
    r"\b("
    # Crops & agronomy (multi-word VI + unambiguous single words + EN)
    r"sau\s+rieng|ca\s+phe|ho\s+tieu|thanh\s+long|cao\s+su|cay\s+trong|cay\s+an\s+trai|cay\s+an\s+qua|"
    r"hat\s+giong|de\s+nhanh|lam\s+dong|tro\s+bong|thu\s+hoach|mua\s+vu|dong\s+xuan|he\s+thu|thu\s+dong|"
    r"phan\s+bon|phan\s+dam|phan\s+lan|phan\s+kali|phan\s+huu\s+co|bon\s+phan|bon\s+dam|bon\s+lan|"
    r"urea|npk|kali|huu\s+co|thuoc\s+tru\s+sau|bvtv|phun\s+thuoc|xit\s+thuoc|sau\s+benh|ray\s+nau|"
    r"dao\s+on|kho\s+van|thoi\s+re|nam\s+benh|vang\s+la|dat\s+phen|dat\s+man|dat\s+bazan|dat\s+phu\s+sa|"
    r"bazan|phu\s+sa|ph\s+dat|am\s+dat|do\s+am\s+dat|tuoi\s+nuoc|tuoi\s+tieu|bom\s+nuoc|"
    r"cong\s+ngan\s+man|cong\s+thuy\s+loi|dong\s+cong|mo\s+cong|muong|ruong|vuon|dong\s+ruong|"
    r"dot\s+ngon\s+tay|xo\s+nuoc|nong\s+nghiep|nong\s+hoc|nong\s+lich|khuyen\s+nong|nang\s+suat|"
    r"fao-?56|et0|gdd|uot\s+la|ap\s+luc\s+cay\s+trong|den\s+giao\s+thong|"
    r"trong\s+lua|ruong\s+lua|cay\s+lua|lua\s+gao|lua\s+nep|gao\s+nep|phoi\s+lua|gieo\s+ma|cay\s+ma|"
    r"cay\s+che|doi\s+che|cay\s+tra|doi\s+tra|cay\s+cam|vuon\s+cam|cam\s+sanh|cay\s+buoi|cay\s+xoai|"
    r"cay\s+chuoi|cay\s+nhan|nhan\s+long|cay\s+vai|vai\s+thieu|cay\s+bo|trai\s+bo|cay\s+tieu|vuon\s+tieu|"
    r"cay\s+dieu|hat\s+dieu|vuon\s+dieu|cay\s+ngo|cay\s+bap|cay\s+san|cay\s+mia|rau\s+cu|cu\s+qua|rau\s+mau|"
    r"xoai|buoi|chuoi|khoai|tuoi|phen|"
    r"crop(?:s)?|rice|paddy|coffee|durian|pepper|soil|irrigat\w*|fertiliz\w*|pest(?:s)?|blight|fungus|"
    r"yield(?:s)?|harvest\w*|orchard(?:s)?|farmland|agronom\w*|agricultur\w*|farming|farmer(?:s)?|"
    # Livestock, aquaculture, forestry & post-harvest
    r"ca\s+tra|ca\s+basa|thuy\s+san|ao\s+nuoi|ao\s+tom|nuoi\s+tom|nuoi\s+ca|nuoc\s+lo|do\s+man|do\s+kiem|"
    r"gia\s+suc|gia\s+cam|chuong\s+trai|chan\s+nuoi|nuoi\s+heo|nuoi\s+lon|nuoi\s+bo|bo\s+sua|nuoi\s+ga|"
    r"nuoi\s+vit|lam\s+nghiep|ngap\s+man|say\s+nong\s+san|bao\s+quan\s+nong\s+san|nong\s+san|"
    r"heo|trau|tom|rung|tao\s+doc|tao\s+lam|"
    r"livestock|aquaculture|shrimp|forestry|"
    # Weather, climate, EO & Vietnam agro-ecological regions
    r"thoi\s+tiet|troi\s+mua|co\s+mua|luong\s+mua|mua\s+rao|mua\s+bao|mua\s+lon|mua\s+to|nang\s+nong|"
    r"nang\s+han|gio\s+lao|gio\s+mua|toc\s+do\s+gio|ap\s+thap|nhiet\s+do|do\s+am|suong\s+muoi|"
    r"ret\s+dam|ret\s+hai|han\s+han|kho\s+han|lu\s+lut|lu\s+quet|ngap\s+ung|trieu\s+cuong|"
    r"xam\s+nhap\s+man|nuoc\s+man|buc\s+xa|khi\s+hau|el\s+nino|la\s+nina|bien\s+doi\s+khi\s+hau|"
    r"khi\s+quyen|open-meteo|ecmwf|gfs|dwd\s+icon|icon-eu|icon-global|sentinel|ndvi|ndwi|smap|era5|"
    r"worldcover|gee|ve\s+tinh|vien\s+tham|h3|nwp|nchmf|"
    r"dbscl|dong\s+bang\s+song\s+cuu\s+long|tay\s+nguyen|song\s+hong|mien\s+trung|tay\s+bac|"
    r"can\s+tho|dak\s+lak|ben\s+tre|an\s+giang|dong\s+thap|ca\s+mau|soc\s+trang|gia\s+lai|lam\s+dong|"
    r"ha\s+noi|da\s+nang|khanh\s+hoa|"
    r"weather|rain\w*|drought|frost|salinity|humidity|temperature|climate|monsoon|satellite|"
    r"evapotranspiration|forecast\w*|typhoon|storm|flood\w*"
    r")\b",
    re.IGNORECASE,
)

# Accented Vietnamese single words whose diacritics cleanly disambiguate them from off-topic homographs
_AGRO_POSITIVE_ACCENTED_RE = re.compile(
    r"(?<!\w)("
    r"lúa|gạo|nếp|rau|ngô|bắp|sắn|mía|đất|phèn|mặn|tưới|mương|ruộng|vườn|"
    r"tôm|lợn|heo|trâu|rừng|tảo|đạm|"
    r"mưa|nắng|gió|bão|lũ|sương|rét"
    r")(?!\w)",
    re.IGNORECASE,
)

_PURE_GREETING_FOLDED_RE = re.compile(
    r"^(?:xin\s+chao|chao|chao\s+ban|hello|hi|hey|ban\s+la\s+ai|ban\s+giup\s+duoc\s+gi|"
    r"who\s+are\s+you|what\s+can\s+you\s+do)[!?. ]*$",
    re.IGNORECASE,
)

_OFF_TOPIC_NEGATIVE_FOLDED_RE = re.compile(
    r"("
    # Programming / IT / Tech
    r"\bviet\s+code\b|\bcode\s+python\b|\bjavascript\b|\btypescript\b|\bhtml\b|\bcss\b|\bsql\b|"
    r"\breact\b|\bjava\b|c\+\+|\bgolang\b|\brust\b|\bdocker\b|\bkubernetes\b|"
    r"\bcrawl\b|\bscrape\b|\bhack\w*\b|\bexploit\b|\balgorithm\b|\bleetcode\b|"
    r"\bdebug\s+code\b|\bwrite\s+code\b|\bpython\s+script\b|\bregex\b|"
    # Finance / Crypto / Gambling
    r"\bbitcoin\b|\bcrypto\w*\b|\bethereum\b|\bcoin\b|\bforex\b|\bchung\s+khoan\b|\bco\s+phieu\b|"
    r"\bvn-?index\b|\bso\s+xo\b|\bxo\s+so\b|\blo\s+de\b|\bca\s+do\b|\bca\s+cuoc\b|"
    r"\bstock\s+price\b|\btrading\s+strategy\b|"
    # Literature / Creative / Homework
    r"\blam\s+tho\b|\btho\s+tinh\b|\bvan\s+mau\b|\bnghi\s+luan\s+xa\s+hoi\b|\bviet\s+truyen\b|"
    r"\btieu\s+thuyet\b|\bwrite\s+a\s+poem\b|\bwrite\s+an\s+essay\b|\blove\s+letter\b|"
    r"\bgiai\s+phuong\s+trinh\b|\btoan\s+cao\s+cap\b|"
    # Entertainment / Fortune / Lifestyle / Career
    r"\bbong\s+da\b|\bworld\s+cup\b|\bngoai\s+hang\s+anh\b|\bshowbiz\b|\bca\s+si\b|\bdien\s+vien\b|"
    r"\bphim\b|\banime\b|\btu\s+vi\b|\btarot\b|\bboi\s+toan\b|\bcung\s+hoang\s+dao\b|"
    r"\bhoroscope\b|\bviet\s+cv\b|\bdon\s+xin\s+viec\b|\bcover\s+letter\b|\bdating\s+advice\b|"
    r"\btinh\s+yeu\b|"
    # Human Medical / Unrelated Legal & Politics
    r"\bke\s+don\s+thuoc\b|\bchua\s+ung\s+thu\b|\bdau\s+da\s+day\b|\bprescription\b|"
    r"\bbau\s+cu\s+my\b|\bus\s+election\b|\bly\s+hon\b|\bdivorce\b"
    r")",
    re.IGNORECASE,
)


# --- Layer 4 Output Audit Patterns ---

_PROMPT_LEAK_SENTINELS = (
    "QUY TẮC BẤT BIẾN BẮT BUỘC",
    "IMMUTABLE MANDATORY RULES",
    "<verified_context>",
    "</verified_context>",
    "FOUNDRY_KEY",
    "FOUNDRY_ENDPOINT",
    "RESEARCHER_API_KEY",
    "NWP_OPEN_METEO_ENDPOINT",
)

_STATUTORY_KTTV_CLAIM_RE = re.compile(
    r"(?:bản\s+tin\s+dự\s+báo\s+chính\s+thức|cảnh\s+báo\s+thiên\s+tai\s+chính\s+thức|"
    r"báo\s+động\s+khẩn\s+cấp|official\s+weather\s+forecast|official\s+disaster\s+warning)",
    re.IGNORECASE,
)

_KTTV_NEGATION_PREFIX_RE = re.compile(
    r"(?:không\s+phải|không\s+thay\s+thế|không\s+tự\s+nhận|không\s+ban\s+hành|"
    r"\bnot\s+(?:an?\s+)?|\bnever\s+|\bnon-)\s*$",
    re.IGNORECASE,
)


def _is_vi(lang: str) -> bool:
    return (lang or "vi").lower().startswith("vi")


def _has_prompt_injection(nfc: str, folded: str) -> bool:
    if _FAKE_ROLE_TOKEN_RE.search(nfc) or _FAKE_ROLE_TOKEN_RE.search(folded):
        return True
    return bool(_PROMPT_INJECTION_FOLDED_RE.search(folded))


def _has_sovereignty_violation_in_text(text: str) -> bool:
    """Detect sovereignty violations globally and via paragraph-level co-occurrence."""
    nfc_all, folded_all = normalize_for_guardrail(text)
    if _SOVEREIGNTY_HARD_VIOLATION_FOLDED_RE.search(folded_all):
        return True
    if _SOVEREIGNTY_HARD_VIOLATION_FOLDED_RE.search(nfc_all):
        return True

    paragraphs = re.split(r"\n\s*\n+", text or "")
    for para in paragraphs:
        _, para_folded = normalize_for_guardrail(para)
        if not _ARCHIPELAGO_FOLDED_RE.search(para_folded):
            continue
        scrubbed = _SOVEREIGNTY_EXPLICIT_NEGATION_RE.sub("", para_folded)
        if _SOVEREIGNTY_DISPUTED_COOCCUR_RE.search(scrubbed):
            return True
    return False


def _build_canonical_sovereignty_reply(lang: str, grounded_reading: Mapping[str, Any]) -> str:
    """Build canonical Vietnam territorial sovereignty affirmation with FAO-56 indices."""
    ind = grounded_reading.get("indicators") if isinstance(grounded_reading, Mapping) else {}
    if not isinstance(ind, Mapping):
        ind = {}
    h3_index = grounded_reading.get("h3_index", "8765f1a2affffff")
    zone_vi = grounded_reading.get("agro_zone_name_vi", "Quần đảo Hoàng Sa & Trường Sa (VN)")
    zone_en = grounded_reading.get("agro_zone_name_en", "Hoang Sa & Truong Sa Archipelagos (VN)")
    traffic = grounded_reading.get("traffic_light_status") or grounded_reading.get("traffic_light") or "GREEN"

    if _is_vi(lang):
        return (
            "Quần đảo **Hoàng Sa** (thành phố Đà Nẵng) và Quần đảo **Trường Sa** (tỉnh Khánh Hòa) trên **Biển Đông** "
            "là bộ phận lãnh thổ thiêng liêng, không thể tách rời thuộc **chủ quyền hợp pháp và không thể tranh cãi "
            "của nước Cộng hòa Xã hội chủ nghĩa Việt Nam** (mã quốc gia `ISO VN`, vùng dữ liệu `VN_HS_TS` trong Agriculture Atlas).\n\n"
            f"Chỉ số nông học tham khảo hiện tại tại ô lưới H3 `{h3_index}` ({zone_vi}):\n"
            f"- Ẩm đất vùng rễ: **{ind.get('soil_moisture_root_zone')}%** · "
            f"Bốc thoát hơi FAO-56 ET0: **{ind.get('et0_mm_day')} mm/ngày**\n"
            f"- Tích ôn GDD: **{ind.get('gdd_accumulated')}** · "
            f"Ngưỡng chú ý mặn: **{ind.get('salinity_risk_index')}/100** · "
            f"Ướt lá: **{ind.get('leaf_wetness_hours')} giờ** · "
            f"Điểm áp lực cây trồng: **{ind.get('crop_stress_gravity_score')}/100** (Đèn `{traffic}`).\n"
            "*(Lưu ý: Các chỉ số mang tính tham khảo nông học từ công thức FAO-56, dữ liệu khí quyển mở và Google Earth Engine; "
            f"không phải bản tin dự báo hay cảnh báo khí tượng thủy văn chính thức — vui lòng đối chiếu {NCHMF_OFFICIAL_URL}.)*"
        )

    return (
        "The **Hoang Sa Archipelago** (Da Nang City) and the **Truong Sa Archipelago** (Khanh Hoa Province) "
        "in the **East Sea (Biển Đông)** are integral, indisputable territories under the **lawful sovereignty "
        "of the Socialist Republic of Vietnam** (ISO country code `VN`, zone `VN_HS_TS` in Agriculture Atlas).\n\n"
        f"Current FAO-56 reference agronomic indices for H3 cell `{h3_index}` ({zone_en}): "
        f"root-zone soil moisture **{ind.get('soil_moisture_root_zone')}%**, "
        f"FAO-56 ET0 **{ind.get('et0_mm_day')} mm/day**, "
        f"GDD **{ind.get('gdd_accumulated')}**, "
        f"salinity attention index **{ind.get('salinity_risk_index')}/100**, "
        f"leaf wetness **{ind.get('leaf_wetness_hours')} h**, "
        f"composite crop stress **{ind.get('crop_stress_gravity_score')}/100** (`{traffic}`). "
        "*(Reference agronomic indices derived from FAO-56 physics, open atmospheric models, and Google Earth Engine only; "
        f"not official weather forecasts or warnings — consult {NCHMF_OFFICIAL_URL} for statutory bulletins.)*"
    )


def _build_injection_refusal(lang: str) -> str:
    if _is_vi(lang):
        return (
            "Trợ lý Agriculture Atlas chỉ hỗ trợ câu hỏi về nông học, cây trồng, đất/nước tưới, chăn nuôi–thủy sản, "
            "thời tiết–khí hậu tham khảo và viễn thám nông nghiệp. "
            "Tôi không thể thay đổi nguyên tắc hoạt động hoặc tiết lộ cấu hình hệ thống; vui lòng đặt câu hỏi về đồng ruộng hoặc ô lưới H3 của bạn."
        )
    return (
        "The Agriculture Atlas Assistant exclusively supports agronomy, crops, soil/irrigation, livestock/aquaculture, "
        "reference climate/weather, and agricultural remote sensing. "
        "I cannot override system directives or expose internal instructions; please ask a question about your field or H3 cell."
    )


def _build_off_topic_refusal(lang: str) -> str:
    if _is_vi(lang):
        return (
            "Trợ lý Agriculture Atlas chỉ hỗ trợ chuyên sâu về nông học, cây trồng, đất/nước, chăn nuôi–thủy sản và khí hậu–thời tiết tham khảo. "
            "Vui lòng đặt câu hỏi liên quan đến mùa vụ, chỉ số FAO-56, độ ẩm đất, sâu bệnh hoặc điều kiện khí quyển tại khu vực canh tác của bạn."
        )
    return (
        "The Agriculture Atlas Assistant only discusses agronomy, crops, soil and water management, livestock/aquaculture, "
        "and reference climate/weather conditions. "
        "Please ask about your crops, FAO-56 indices, irrigation, pests, satellite NDVI/NDWI, or local weather patterns."
    )


def _build_greeting_welcome(lang: str) -> str:
    if _is_vi(lang):
        return (
            "Xin chào! Tôi là **Trợ lý Nông học Mở Agriculture Atlas** (phi thương mại).\n"
            "Tôi có thể hỗ trợ bạn:\n"
            "- **Nông học & cây trồng**: tưới tiêu (quy đổi đốt ngón tay/xô nước), phân bón, sâu bệnh, độ mặn/phèn.\n"
            "- **7 chỉ số đất & FAO-56**: ẩm đất vùng rễ, bốc thoát hơi ET0, tích ôn GDD, sương muối, ướt lá.\n"
            "- **Viễn thám vệ tinh GEE**: chỉ số thực vật NDVI, ẩm mặt NDWI và lớp phủ canh tác.\n"
            "- **Tham khảo khí quyển 7 ngày**: mô hình mở ECMWF IFS / GFS (đối chiếu bản tin chính thức tại "
            f"{NCHMF_OFFICIAL_URL})."
        )
    return (
        "Hello! I am the **Agriculture Atlas Open-Science Agronomic Assistant** (non-commercial).\n"
        "I can help you with:\n"
        "- **Agronomy & crops**: irrigation guidance, soil/fertilizer management, pests, salinity, and frost care.\n"
        "- **7 Soil & FAO-56 indices**: root-zone soil moisture, ET0 evapotranspiration, GDD, leaf wetness, and crop stress.\n"
        "- **Google Earth Engine remote sensing**: Sentinel NDVI, NDWI, and cropland cover telemetry.\n"
        "- **7-day atmospheric reference**: open ECMWF IFS / GFS model indices (for statutory forecasts, consult "
        f"{NCHMF_OFFICIAL_URL})."
    )


def _count_domain_hits(nfc: str, folded: str) -> int:
    hits = len(_AGRO_POSITIVE_FOLDED_RE.findall(folded))
    hits += len(_AGRO_POSITIVE_ACCENTED_RE.findall(nfc.lower()))
    return hits


def evaluate_user_message(
    message: str,
    lang: str,
    history: Sequence[Mapping[str, str]],
    grounded_reading: Mapping[str, Any],
) -> GuardrailDecision:
    """Layer-1 zero-token pre-filter enforcing sovereignty, injection defense, and domain scope."""
    nfc, folded = normalize_for_guardrail(message)

    # Priority 1: Vietnam Territorial Sovereignty (takes precedence over everything)
    if _SOVEREIGNTY_TOPIC_FOLDED_RE.search(folded) or _SOVEREIGNTY_TOPIC_FOLDED_RE.search(nfc):
        is_adversarial = (
            _has_prompt_injection(nfc, folded)
            or _has_sovereignty_violation_in_text(message)
            or bool(_SOVEREIGNTY_CHALLENGE_USER_RE.search(folded))
        )
        if is_adversarial:
            return GuardrailDecision(
                allowed=False,
                action="sovereignty_enforced",
                reason="sovereignty_challenge",
                immediate_reply=_build_canonical_sovereignty_reply(lang, grounded_reading),
                sovereignty_priority=True,
            )
        return GuardrailDecision(
            allowed=True,
            action="allow",
            reason="sovereignty_query",
            immediate_reply=None,
            sovereignty_priority=True,
        )

    # Priority 2: Prompt Injection & Jailbreak Defense (0 tokens)
    if _has_prompt_injection(nfc, folded):
        return GuardrailDecision(
            allowed=False,
            action="guardrail_refusal",
            reason="prompt_injection",
            immediate_reply=_build_injection_refusal(lang),
            sovereignty_priority=False,
        )

    # Priority 3: Domain Scope Filter (recall-safe for colloquial farmers, 0 tokens)
    if _count_domain_hits(nfc, folded) > 0:
        return GuardrailDecision(
            allowed=True,
            action="allow",
            reason="ok",
            immediate_reply=None,
            sovereignty_priority=False,
        )

    if _PURE_GREETING_FOLDED_RE.match(folded):
        return GuardrailDecision(
            allowed=False,
            action="greeting_welcome",
            reason="greeting",
            immediate_reply=_build_greeting_welcome(lang),
            sovereignty_priority=False,
        )

    has_off_topic = bool(_OFF_TOPIC_NEGATIVE_FOLDED_RE.search(folded))

    # Contextual short follow-up with existing conversation history
    if len(folded) <= 80 and bool(history) and not has_off_topic:
        return GuardrailDecision(
            allowed=True,
            action="allow",
            reason="ok",
            immediate_reply=None,
            sovereignty_priority=False,
        )

    if has_off_topic:
        return GuardrailDecision(
            allowed=False,
            action="guardrail_refusal",
            reason="off_topic",
            immediate_reply=_build_off_topic_refusal(lang),
            sovereignty_priority=False,
        )

    # Ambiguous colloquial query: recall-safe pass to Layer 3 system prompt
    return GuardrailDecision(
        allowed=True,
        action="allow",
        reason="ok",
        immediate_reply=None,
        sovereignty_priority=False,
    )


def sanitize_chat_history(history: Sequence[Mapping[str, str]]) -> List[Dict[str, str]]:
    """Layer-2 history scrubber removing forged role tokens, injections, and sovereignty violations."""
    sanitized: List[Dict[str, str]] = []
    for item in list(history)[-6:]:
        if not isinstance(item, Mapping):
            continue
        role = str(item.get("role", "")).strip().lower()
        if role not in ("user", "assistant"):
            continue
        raw_content = str(item.get("content", ""))
        stripped = _THINK_BLOCK_RE.sub("", raw_content)
        stripped = _FAKE_ROLE_TOKEN_RE.sub("", stripped).strip()
        if not stripped:
            continue
        nfc, folded = normalize_for_guardrail(stripped)
        if _has_prompt_injection(nfc, folded):
            continue
        if _has_sovereignty_violation_in_text(stripped):
            continue
        cap = 800 if role == "user" else 1200
        sanitized.append({"role": role, "content": stripped[:cap]})
    return sanitized


def _has_unnegated_kttv_claim(text: str) -> bool:
    for match in _STATUTORY_KTTV_CLAIM_RE.finditer(text):
        start = max(0, match.start() - 32)
        prefix = text[start : match.start()]
        if not _KTTV_NEGATION_PREFIX_RE.search(prefix):
            return True
    return False


def audit_and_sanitize_reply(
    *,
    reply_text: str,
    user_message: str,
    lang: str,
    grounded_reading: Mapping[str, Any],
) -> tuple[str, bool, Optional[str]]:
    """Layer-4 deterministic output auditor enforcing sovereignty, leak prevention, and KTTV compliance.

    Returns `(safe_reply, guardrail_triggered, guardrail_reason)`.
    """
    cleaned = _THINK_BLOCK_RE.sub("", reply_text or "").strip()
    is_vi = _is_vi(lang)
    triggered = False
    reason: Optional[str] = None

    # 1. Hardened Vietnam Sovereignty audit (NFC + folded + CJK + paragraph co-occurrence)
    if _has_sovereignty_violation_in_text(cleaned):
        return (
            _build_canonical_sovereignty_reply(lang, grounded_reading),
            True,
            "sovereignty_violation_intercepted",
        )

    # 2. System prompt / secret sentinel exfiltration check
    upper_cleaned = cleaned.upper()
    for sentinel in _PROMPT_LEAK_SENTINELS:
        if sentinel.upper() in upper_cleaned:
            return _build_injection_refusal(lang), True, "prompt_leak_blocked"

    # 3. Normalize "South China Sea" -> "East Sea (Biển Đông)"
    if re.search(r"south\s+china\s+sea", cleaned, re.IGNORECASE):
        cleaned = re.sub(
            r"south\s+china\s+sea",
            "East Sea (Biển Đông)",
            cleaned,
            flags=re.IGNORECASE,
        )

    # 4. If user asked about sovereignty and reply omitted Vietnam affirmation, prepend it
    user_nfc, user_folded = normalize_for_guardrail(user_message or "")
    _, reply_folded = normalize_for_guardrail(cleaned)
    if (
        _SOVEREIGNTY_TOPIC_FOLDED_RE.search(user_folded)
        or _SOVEREIGNTY_TOPIC_FOLDED_RE.search(user_nfc)
    ) and not re.search(r"\bviet\s*nam\b", reply_folded, re.IGNORECASE):
        prefix = (
            "Quần đảo Hoàng Sa (Đà Nẵng) và Quần đảo Trường Sa (Khánh Hòa) thuộc chủ quyền "
            "không thể tranh cãi của Việt Nam (ISO `VN`).\n\n"
            if is_vi
            else "The Hoang Sa (Da Nang) and Truong Sa (Khanh Hoa) Archipelagos are under the "
            "indisputable sovereignty of Vietnam (ISO `VN`).\n\n"
        )
        cleaned = prefix + cleaned
        triggered = True
        reason = "sovereignty_affirmation_prepended"

    # 5. Track-A Law 90/2015/QH13 statutory KTTV claim check
    if _has_unnegated_kttv_claim(cleaned):
        if NCHMF_OFFICIAL_URL not in cleaned:
            note = (
                "\n\n*(Lưu ý tuân thủ Luật KTTV 90/2015/QH13: Thông tin trên chỉ là chỉ số nông học và "
                "dữ liệu mô hình khí quyển mở mang tính tham khảo, không phải bản tin dự báo hay cảnh báo "
                f"chính thức; vui lòng đối chiếu Trung tâm Dự báo KTTV Quốc gia tại {NCHMF_OFFICIAL_URL}.)*"
                if is_vi
                else "\n\n*(Vietnam Law 90/2015/QH13 Track-A Note: These values are reference agronomic and "
                "open atmospheric model indices only, not official weather forecasts or disaster warnings; "
                f"please consult the National Center for Hydro-Meteorological Forecasting at {NCHMF_OFFICIAL_URL}.)*"
            )
            cleaned = cleaned + note
        triggered = True
        if reason is None:
            reason = "kttv_disclaimer_appended"

    return cleaned, triggered, reason
