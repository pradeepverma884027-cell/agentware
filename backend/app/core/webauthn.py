"""Minimal WebAuthn challenge and assertion verification for platform passkeys."""
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

_CHALLENGES: dict[tuple[str, str], dict[str, object]] = {}
_TTL_SECONDS = 300


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def request_relying_party(request: Request) -> tuple[str, str]:
    origin = request.headers.get("origin", "")
    parsed = urlparse(origin)
    host = (parsed.hostname or "").lower()
    local_secure_exception = host in {"localhost", "127.0.0.1", "::1"}
    allowed_origins = {item.strip().rstrip("/") for item in request.app.state.allowed_cors_origins}
    allowed_remote = host.endswith(".ngrok-free.app") and parsed.scheme == "https"
    if not origin or (origin.rstrip("/") not in allowed_origins and not local_secure_exception and not allowed_remote):
        raise HTTPException(status_code=400, detail="This site is not allowed to register passkeys")
    if parsed.scheme not in ({"https"} if not local_secure_exception else {"http", "https"}):
        raise HTTPException(status_code=400, detail="Passkeys need HTTPS or localhost. Open the app at http://localhost instead of its LAN IP.")
    return origin, host


def make_challenge(user_id: str, action: str, origin: str, rp_id: str) -> str:
    value = b64url(secrets.token_bytes(32))
    _CHALLENGES[(user_id, action)] = {"value": value, "origin": origin, "rp_id": rp_id, "created": time.time()}
    return value


def consume_challenge(user_id: str, action: str, client_data_json: bytes) -> dict[str, object]:
    try:
        client = json.loads(client_data_json)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid WebAuthn client data") from exc
    record = _CHALLENGES.pop((user_id, action), None)
    if not record or time.time() - float(record["created"]) > _TTL_SECONDS:
        raise HTTPException(status_code=400, detail="Passkey challenge expired; try again")
    expected_type = "webauthn.create" if action == "register" else "webauthn.get"
    if client.get("type") != expected_type or client.get("challenge") != record["value"] or client.get("origin") != record["origin"]:
        raise HTTPException(status_code=403, detail="Passkey challenge or origin did not match")
    return record


def validate_authenticator_data(raw: bytes, rp_id: str, require_counter: bool = False) -> int:
    if len(raw) < 37:
        raise HTTPException(status_code=400, detail="Passkey authenticator data is incomplete")
    if raw[:32] != hashlib.sha256(rp_id.encode("utf-8")).digest():
        raise HTTPException(status_code=403, detail="Passkey is registered for a different site")
    flags = raw[32]
    if flags & 0x05 != 0x05:  # user present and user verified
        raise HTTPException(status_code=403, detail="Passkey user verification was not completed")
    if require_counter and (not flags & 0x40 or len(raw) < 55):
        raise HTTPException(status_code=400, detail="Passkey registration did not include attested credential data")
    return int.from_bytes(raw[33:37], "big")


def verify_signature(public_key_pem: str, algorithm: int, signed: bytes, signature: bytes) -> None:
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
        if algorithm == -7 and isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        elif algorithm == -257 and isinstance(key, rsa.RSAPublicKey):
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        elif algorithm == -8 and isinstance(key, ed25519.Ed25519PublicKey):
            key.verify(signature, signed)
        else:
            raise HTTPException(status_code=400, detail="Unsupported passkey public key algorithm")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Passkey signature verification failed") from exc
