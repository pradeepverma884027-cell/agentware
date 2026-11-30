import hashlib
import hmac


def hash_pin(pin: str, salt: bytes) -> str:
    return hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=2**14, r=8, p=1).hex()


def verify_pin(pin: str, salt_hex: str | None, digest: str | None) -> bool:
    if not salt_hex or not digest:
        return False
    try:
        candidate = hash_pin(pin, bytes.fromhex(salt_hex))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, digest)
