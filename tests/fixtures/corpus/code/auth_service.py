"""Authentication service: issues and validates session tokens."""
import hmac
import time

TOKEN_TTL_SECONDS = 3600  # configuration parameter: session lifetime


def get_user_by_id(user_id: int) -> dict:
    return DB.fetch_one("SELECT id, email FROM users WHERE id = %s", (user_id,))


def validate_token(token: str, secret: bytes) -> bool:
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(secret, body.encode(), "sha256").hexdigest()
    return hmac.compare_digest(sig, expected) and int(body.split(":")[1]) > time.time()


# API endpoint: POST /api/v2/login -> returns a token valid for TOKEN_TTL_SECONDS
