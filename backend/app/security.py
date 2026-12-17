import hashlib
import hmac
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .config import get_settings
from .database import get_db
from .models.rate_limit import RateLimitBucket

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "devonboard_session"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 30  # 30 days

_fallback_lock = threading.Lock()
_fallback_buckets: Dict[str, Tuple[int, float]] = {}


def _sign_value(value: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _verify_signed_token(token: Optional[str], secret_key: str) -> Optional[str]:
    if not token or "." not in token:
        return None
    session_id, signature = token.rsplit(".", 1)
    if not session_id or not signature:
        return None
    expected = _sign_value(session_id, secret_key)
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        uuid.UUID(session_id)
    except ValueError:
        return None
    return session_id


def get_verified_session_id(request: Request) -> Optional[str]:
    """Return the verified session ID from the signed HttpOnly cookie, or None."""
    settings = get_settings()
    raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    return _verify_signed_token(raw_cookie, settings.secret_key)


def get_or_create_session(request: Request, response: Response) -> str:
    """Return the caller's verified session ID, issuing a signed cookie if missing."""
    existing = get_verified_session_id(request)
    if existing:
        return existing

    settings = get_settings()
    session_id = str(uuid.uuid4())
    signed_token = f"{session_id}.{_sign_value(session_id, settings.secret_key)}"

    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=signed_token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return session_id


def get_client_ip(request: Request) -> str:
    """Extract client IP safely behind Vercel's reverse proxy."""
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _check_memory_fallback(bucket_key: str, limit: int, window_seconds: int) -> Optional[int]:
    now = time.time()
    with _fallback_lock:
        # Opportunistically prune expired entries
        expired = [k for k, (_, exp) in _fallback_buckets.items() if exp <= now]
        for key in expired:
            del _fallback_buckets[key]

        count, expires_at = _fallback_buckets.get(bucket_key, (0, now + window_seconds))
        if expires_at <= now:
            count = 0
            expires_at = now + window_seconds
        count += 1
        _fallback_buckets[bucket_key] = (count, expires_at)
        if count > limit:
            return max(1, int(expires_at - now))
        return None


def enforce_rate_limit(scope: str, limit: int, window_seconds: int, request: Request, db: Session) -> None:
    """Enforce a persistent DB-backed fixed-window rate limit with in-memory fallback."""
    settings = get_settings()
    client_ip = get_client_ip(request)
    window_id = int(time.time() // window_seconds)
    ip_hash = hashlib.sha256(
        f"{settings.secret_key}:{scope}:{client_ip}".encode("utf-8")
    ).hexdigest()[:32]
    bucket_key = f"{scope}:{window_id}:{ip_hash}"

    now_dt = datetime.now(timezone.utc)
    window_end_ts = (window_id + 1) * window_seconds
    retry_after = max(1, int(window_end_ts - time.time()))
    expires_dt = datetime.fromtimestamp(window_end_ts, tz=timezone.utc)

    try:
        # Opportunistic cleanup of old buckets (bounded)
        db.query(RateLimitBucket).filter(RateLimitBucket.expires_at < now_dt).delete()

        bucket = (
            db.query(RateLimitBucket)
            .filter(RateLimitBucket.bucket_key == bucket_key)
            .first()
        )
        if bucket:
            bucket.count += 1
            current_count = bucket.count
        else:
            bucket = RateLimitBucket(
                bucket_key=bucket_key,
                count=1,
                expires_at=expires_dt,
            )
            db.add(bucket)
            current_count = 1

        db.commit()

        if current_count > limit:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Rate limit exceeded for {scope}. "
                    f"Please wait {retry_after} seconds before trying again."
                ),
                headers={"Retry-After": str(retry_after)},
            )
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        logger.warning("Persistent rate limit check failed, using memory fallback: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        mem_retry = _check_memory_fallback(bucket_key, limit, window_seconds)
        if mem_retry is not None:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Rate limit exceeded for {scope}. "
                    f"Please wait {mem_retry} seconds before trying again."
                ),
                headers={"Retry-After": str(mem_retry)},
            )


def rate_limit_generate(request: Request, db: Session = Depends(get_db)) -> None:
    """Rate limiter for expensive AI + GitHub onboarding generation."""
    settings = get_settings()
    enforce_rate_limit(
        scope="generate",
        limit=settings.rate_limit_generate_max,
        window_seconds=settings.rate_limit_window_seconds,
        request=request,
        db=db,
    )


def rate_limit_analyze(request: Request, db: Session = Depends(get_db)) -> None:
    """Rate limiter for GitHub repository analysis and script generation."""
    settings = get_settings()
    enforce_rate_limit(
        scope="analyze",
        limit=settings.rate_limit_analyze_max,
        window_seconds=settings.rate_limit_window_seconds,
        request=request,
        db=db,
    )
