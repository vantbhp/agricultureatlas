"""Security guardrails, session tokens, rate limits, and token-budget controls.

Provides zero-dependency (Python standard library + SQLite WAL) protection for
the agricultural gateway:
- Client IP extraction honoring edge proxy headers
- Constant-time researcher key verification and model-tier gating
- Vietnam pilot geofence validation (mainland, Hoang Sa, and Truong Sa)
- Cloudflare Turnstile verification and HMAC-SHA256 bound session tokens
- Per-IP sliding-window rate limiting and in-process concurrency slots
- Daily weighted LLM token budget accounting
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import math
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterator, Mapping, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

_LOGGER = logging.getLogger(__name__)

PUBLIC_ALLOWED_MODELS: tuple[str, ...] = (
    "DeepSeek-V4.1-Flash-1017",
    "gpt-4.1-mini",
    "gpt-5-nano",
)
RESEARCHER_ONLY_MODELS: tuple[str, ...] = ("gpt-4.1", "gpt-5.1")
MODEL_COST_WEIGHTS: Dict[str, float] = {
    "DeepSeek-V4.1-Flash-1017": 1.0,
    "gpt-4.1-mini": 1.5,
    "gpt-5-nano": 1.2,
    "gpt-4.1": 6.0,
    "gpt-5.1": 10.0,
}

VIETNAM_LAT_MIN = 6.0
VIETNAM_LAT_MAX = 23.6
VIETNAM_LON_MIN = 101.8
VIETNAM_LON_MAX = 118.0

_TURNSTILE_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_FALLBACK_SIGNING_SECRET = os.urandom(32)

_DB_LOCK = threading.Lock()
_CONCURRENCY_LOCK = threading.Lock()
_CONCURRENCY_COUNTS: Dict[str, int] = {}


def _get_db_path() -> str:
    """Return the configured SQLite WAL state database path."""
    return os.environ.get("GATEWAY_STATE_DB", "/tmp/agriatlas_gateway_state.sqlite3")


def _connect_db() -> sqlite3.Connection:
    """Open a WAL-mode SQLite connection and ensure security tables exist."""
    db_path = _get_db_path()
    parent_dir = os.path.dirname(db_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rate_hits (
            bucket TEXT NOT NULL,
            ip TEXT NOT NULL,
            ts REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_rate_hits_bucket_ip_ts
        ON rate_hits (bucket, ip, ts)
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_token_budget (
            day_utc TEXT PRIMARY KEY,
            weighted_tokens REAL NOT NULL DEFAULT 0.0,
            raw_tokens INTEGER NOT NULL DEFAULT 0,
            request_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    return conn


def _today_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _get_signing_secret() -> bytes:
    env_secret = os.environ.get("SESSION_SIGNING_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    return _FALLBACK_SIGNING_SECRET


def _ip_prefix(client_ip: str) -> str:
    """Extract coarse network prefix (IPv4 /24 or IPv6 first 4 blocks)."""
    cleaned = (client_ip or "").strip()
    if not cleaned:
        return "127.0.0"
    if ":" in cleaned:
        parts = cleaned.split(":")
        return ":".join(parts[:4])
    parts = cleaned.split(".")
    if len(parts) >= 3:
        return ".".join(parts[:3])
    return cleaned


def _ua_hash(user_agent: str) -> str:
    """Return 16-hex-char SHA-256 digest of normalized User-Agent."""
    normalized = (user_agent or "").strip().lower().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:16]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * ((4 - (len(encoded) % 4)) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def get_client_ip(headers: Mapping[str, str], client_host: Optional[str]) -> str:
    """Resolve real client IP from edge headers with safe fallback."""
    lowered: Dict[str, str] = {}
    for key, value in headers.items():
        if key is not None and value is not None:
            lowered[str(key).lower()] = str(value)

    cf_ip = lowered.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip

    xff = lowered.get("x-forwarded-for", "").strip()
    if xff:
        first_hop = xff.split(",")[0].strip()
        if first_hop:
            return first_hop

    if client_host and client_host.strip():
        return client_host.strip()

    return "127.0.0.1"


def is_researcher_authorized(api_key: Optional[str]) -> bool:
    """Validate optional researcher API key using constant-time comparison."""
    expected = os.environ.get("RESEARCHER_API_KEY", "").strip()
    provided = (api_key or "").strip()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def resolve_permitted_model(
    requested_model: str,
    researcher_authorized: bool,
    allowed_model_ids: Sequence[str],
) -> tuple[str, bool]:
    """Return (effective_model_id, was_downgraded_or_substituted)."""
    allowed_list = [m for m in allowed_model_ids if m] or list(PUBLIC_ALLOWED_MODELS)
    public_pool = [m for m in allowed_list if m not in RESEARCHER_ONLY_MODELS] or [
        allowed_list[0]
    ]

    if researcher_authorized:
        if requested_model in allowed_list:
            return (requested_model, False)
        return (allowed_list[0], True)

    if requested_model in public_pool:
        return (requested_model, False)
    return (public_pool[0], True)


def validate_vietnam_geofence(lat: float, lon: float) -> None:
    """Ensure coordinates are finite and within Vietnam pilot boundaries."""
    if (
        isinstance(lat, bool)
        or isinstance(lon, bool)
        or not isinstance(lat, (int, float))
        or not isinstance(lon, (int, float))
        or not math.isfinite(lat)
        or not math.isfinite(lon)
    ):
        raise ValueError(
            "Coordinates must be finite numbers within Vietnam pilot boundaries "
            "(including Hoang Sa and Truong Sa)."
        )

    if not (
        VIETNAM_LAT_MIN <= float(lat) <= VIETNAM_LAT_MAX
        and VIETNAM_LON_MIN <= float(lon) <= VIETNAM_LON_MAX
    ):
        raise ValueError(
            f"Coordinates ({lat}, {lon}) are outside Vietnam pilot boundaries "
            f"(lat {VIETNAM_LAT_MIN}..{VIETNAM_LAT_MAX}, "
            f"lon {VIETNAM_LON_MIN}..{VIETNAM_LON_MAX}, including Hoang Sa and Truong Sa)."
        )


def is_session_enforcement_enabled() -> bool:
    """Return True when Turnstile or explicit session enforcement is active."""
    if os.environ.get("TURNSTILE_SECRET_KEY", "").strip():
        return True
    return os.environ.get("ENFORCE_ATLAS_SESSION", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def verify_turnstile_token(token: str, remote_ip: str) -> tuple[bool, str]:
    """Verify a Cloudflare Turnstile response token against Siteverify."""
    secret = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
    if not secret:
        return (True, "dev_bypass")

    cleaned_token = (token or "").strip()
    if not cleaned_token:
        return (False, "missing_turnstile_token")

    form_body = urllib.parse.urlencode(
        {
            "secret": secret,
            "response": cleaned_token,
            "remoteip": (remote_ip or "").strip(),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        _TURNSTILE_SITEVERIFY_URL,
        data=form_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("success") is True:
            return (True, "verified")
        error_codes = (
            data.get("error-codes") if isinstance(data, dict) else None
        ) or ["verification_failed"]
        return (False, ",".join(str(code) for code in error_codes))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        _LOGGER.warning("Turnstile verification request failed: %s", type(exc).__name__)
        return (False, "siteverify_unreachable")


def mint_session_token(
    client_ip: str, user_agent: str, ttl_seconds: int = 1800
) -> Dict[str, Any]:
    """Mint an HMAC-SHA256 session token bound to IP prefix and User-Agent."""
    ttl = int(ttl_seconds)
    exp = int(time.time()) + ttl
    payload = {
        "ip": _ip_prefix(client_ip),
        "ua": _ua_hash(user_agent),
        "exp": exp,
    }
    payload_bytes = json.dumps(
        payload, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig = hmac.new(
        _get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    sig_b64 = _b64url_encode(sig)
    return {
        "session_token": f"{payload_b64}.{sig_b64}",
        "expires_at": exp,
        "ttl_seconds": ttl,
    }


def verify_session_token(
    token: Optional[str], client_ip: str, user_agent: str
) -> bool:
    """Verify HMAC signature, expiry, IP prefix, and User-Agent binding."""
    if not token or not isinstance(token, str) or "." not in token:
        return False

    parts = token.strip().split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return False
    payload_b64, sig_b64 = parts

    try:
        expected_sig = hmac.new(
            _get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        expected_sig_b64 = _b64url_encode(expected_sig)
        if not hmac.compare_digest(
            sig_b64.encode("ascii"), expected_sig_b64.encode("ascii")
        ):
            return False

        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeError):
        return False

    if not isinstance(payload, dict):
        return False

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        return False
    if time.time() >= float(exp):
        return False

    expected_ip = _ip_prefix(client_ip)
    expected_ua = _ua_hash(user_agent)
    token_ip = str(payload.get("ip", ""))
    token_ua = str(payload.get("ua", ""))

    return hmac.compare_digest(token_ip, expected_ip) and hmac.compare_digest(
        token_ua, expected_ua
    )


def check_rate_limit(
    bucket: str, client_ip: str, per_minute: int, per_hour: int
) -> tuple[bool, int]:
    """Enforce sliding 60s and 3600s per-IP rate limits in SQLite WAL."""
    now = time.time()
    cutoff_hour = now - 3600.0
    cutoff_min = now - 60.0

    with _DB_LOCK:
        conn = _connect_db()
        try:
            conn.execute(
                "DELETE FROM rate_hits WHERE bucket = ? AND ip = ? AND ts < ?",
                (bucket, client_ip, cutoff_hour),
            )
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END), 0),
                    COUNT(*)
                FROM rate_hits
                WHERE bucket = ? AND ip = ? AND ts >= ?
                """,
                (cutoff_min, bucket, client_ip, cutoff_hour),
            ).fetchone()
            count_60s = int(row[0]) if row else 0
            count_3600s = int(row[1]) if row else 0

            if count_60s >= int(per_minute):
                conn.commit()
                return (False, 60)
            if count_3600s >= int(per_hour):
                conn.commit()
                return (False, 300)

            conn.execute(
                "INSERT INTO rate_hits (bucket, ip, ts) VALUES (?, ?, ?)",
                (bucket, client_ip, now),
            )
            conn.commit()
            return (True, 0)
        finally:
            conn.close()


@contextmanager
def acquire_concurrency_slot(
    client_ip: str, max_concurrent: int = 2
) -> Iterator[bool]:
    """Acquire an in-process per-IP concurrency slot without blocking."""
    acquired = False
    with _CONCURRENCY_LOCK:
        current = _CONCURRENCY_COUNTS.get(client_ip, 0)
        if current < int(max_concurrent):
            _CONCURRENCY_COUNTS[client_ip] = current + 1
            acquired = True
    try:
        yield acquired
    finally:
        if acquired:
            with _CONCURRENCY_LOCK:
                remaining = _CONCURRENCY_COUNTS.get(client_ip, 1) - 1
                if remaining <= 0:
                    _CONCURRENCY_COUNTS.pop(client_ip, None)
                else:
                    _CONCURRENCY_COUNTS[client_ip] = remaining


def check_daily_token_budget() -> tuple[bool, Dict[str, Any]]:
    """Return whether today's UTC weighted token spend is below daily limit."""
    limit = int(os.environ.get("DAILY_TOKEN_BUDGET", "1500000"))
    day_utc = _today_utc_str()

    with _DB_LOCK:
        conn = _connect_db()
        try:
            row = conn.execute(
                """
                SELECT weighted_tokens, raw_tokens, request_count
                FROM daily_token_budget
                WHERE day_utc = ?
                """,
                (day_utc,),
            ).fetchone()
        finally:
            conn.close()

    weighted = float(row[0]) if row else 0.0
    raw = int(row[1]) if row else 0
    req_count = int(row[2]) if row else 0
    stats: Dict[str, Any] = {
        "day_utc": day_utc,
        "weighted_tokens": round(weighted, 2),
        "raw_tokens": raw,
        "request_count": req_count,
        "daily_limit": limit,
    }
    return (weighted < float(limit), stats)


def record_token_usage(model_id: str, total_tokens: int) -> Dict[str, Any]:
    """Atomically increment daily weighted and raw token usage in SQLite."""
    tokens = max(0, int(total_tokens))
    weight = float(MODEL_COST_WEIGHTS.get(model_id, 1.5))
    added_weighted = float(tokens) * weight
    day_utc = _today_utc_str()
    limit = int(os.environ.get("DAILY_TOKEN_BUDGET", "1500000"))

    with _DB_LOCK:
        conn = _connect_db()
        try:
            conn.execute(
                """
                INSERT INTO daily_token_budget (
                    day_utc, weighted_tokens, raw_tokens, request_count
                )
                VALUES (?, ?, ?, 1)
                ON CONFLICT(day_utc) DO UPDATE SET
                    weighted_tokens = weighted_tokens + excluded.weighted_tokens,
                    raw_tokens = raw_tokens + excluded.raw_tokens,
                    request_count = request_count + 1
                """,
                (day_utc, added_weighted, tokens),
            )
            conn.commit()
            row = conn.execute(
                """
                SELECT weighted_tokens, raw_tokens, request_count
                FROM daily_token_budget
                WHERE day_utc = ?
                """,
                (day_utc,),
            ).fetchone()
        finally:
            conn.close()

    weighted = float(row[0]) if row else added_weighted
    raw = int(row[1]) if row else tokens
    req_count = int(row[2]) if row else 1
    return {
        "day_utc": day_utc,
        "weighted_tokens": round(weighted, 2),
        "raw_tokens": raw,
        "request_count": req_count,
        "daily_limit": limit,
        "model_id": model_id,
        "weight": weight,
    }


def reset_security_state_for_tests(db_path: Optional[str] = None) -> None:
    """Clear persisted rate-limit, token-budget, and concurrency test state."""
    if db_path:
        os.environ["GATEWAY_STATE_DB"] = db_path
    with _DB_LOCK:
        conn = _connect_db()
        try:
            conn.execute("DELETE FROM rate_hits")
            conn.execute("DELETE FROM daily_token_budget")
            conn.commit()
        finally:
            conn.close()
    with _CONCURRENCY_LOCK:
        _CONCURRENCY_COUNTS.clear()
