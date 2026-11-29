"""Session cache: short-lived access sessions backed by Redis, refreshed with a refresh token."""
import secrets

SESSION_TTL_SECONDS = 900          # access session lifetime: 15 minutes
REFRESH_TTL_SECONDS = 14 * 86400   # refresh token lifetime: 14 days


def create_session(redis, user_id: int) -> str:
    sid = secrets.token_urlsafe(32)
    redis.setex(f"session:{sid}", SESSION_TTL_SECONDS, user_id)
    return sid


def refresh_session(redis, refresh_token: str) -> str | None:
    user_id = redis.get(f"refresh:{refresh_token}")
    return create_session(redis, int(user_id)) if user_id else None
