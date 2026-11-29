"""Billing service: creates invoices and validates payment-provider webhooks."""
import hashlib
import hmac

INVOICE_RETRY_LIMIT = 5  # attempts before an invoice is marked as failed


def get_invoice_by_id(invoice_id: int) -> dict:
    return DB.fetch_one("SELECT id, amount, status FROM invoices WHERE id = %s", (invoice_id,))


def validate_webhook_signature(payload: bytes, signature: str, secret: bytes) -> bool:
    """Payment provider signs the raw body with HMAC-SHA512."""
    expected = hmac.new(secret, payload, hashlib.sha512).hexdigest()
    return hmac.compare_digest(signature, expected)


# API endpoint: POST /api/v2/webhooks/payments -> 204 on success, 401 on a bad signature
