import hashlib
import hmac
import re
import secrets


_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def verify_admin_key(expected: str, supplied: str | None) -> bool:
    if not expected or len(expected) < 24 or not supplied:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def is_valid_hostname(host: str) -> bool:
    if not host or len(host) > 253 or ".." in host or "." not in host:
        return False
    labels = host.rstrip(".").split(".")
    return all(_DNS_LABEL_RE.match(label) for label in labels)
