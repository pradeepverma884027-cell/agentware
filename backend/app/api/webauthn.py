from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from cryptography.hazmat.primitives import serialization

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.webauthn import (
    b64url, consume_challenge, make_challenge, request_relying_party,
    unb64url, validate_authenticator_data, verify_signature,
)
from app.models.webauthn_credential import WebAuthnCredential
from app.models.user import User
from app.core.audit import write_audit_entry

router = APIRouter(prefix="/api/v1/me/webauthn", tags=["webauthn"])


@router.get("/credentials")
async def list_credentials(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    rows = db.query(WebAuthnCredential).filter(WebAuthnCredential.user_id == user_id).all()
    return {"credentials": [{"id": row.credential_id, "created_at": row.created_at.isoformat() if row.created_at else None} for row in rows]}


@router.post("/registration-options")
async def registration_options(request: Request, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    user = db.query(User).filter_by(id=user_id).first()
    origin, rp_id = request_relying_party(request)
    challenge = make_challenge(user_id, "register", origin, rp_id)
    name = user.name or user.email if user else user_id
    return {"challenge": challenge, "rp": {"name": "Life Admin Agent", "id": rp_id},
            "user": {"id": b64url(user_id.encode()), "name": user.email if user else user_id, "displayName": name},
            "pubKeyCredParams": [{"type": "public-key", "alg": alg} for alg in (-7, -257, -8)],
            "timeout": 60000, "attestation": "none",
            "authenticatorSelection": {"residentKey": "preferred", "userVerification": "required"}}


@router.post("/registration-verify")
async def registration_verify(request: Request, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    body = await request.json()
    try:
        client_data = unb64url(body["client_data_json"])
        authenticator_data = unb64url(body["authenticator_data"])
        public_key_der = unb64url(body["public_key_der"])
        credential_id = body["credential_id"]
        algorithm = int(body["algorithm"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Passkey registration data is incomplete") from exc
    challenge = consume_challenge(user_id, "register", client_data)
    validate_authenticator_data(authenticator_data, str(challenge["rp_id"]), require_counter=True)
    credential_length = int.from_bytes(authenticator_data[53:55], "big")
    if len(authenticator_data) < 55 + credential_length or b64url(authenticator_data[55:55 + credential_length]) != credential_id:
        raise HTTPException(status_code=400, detail="Registered credential ID does not match the authenticator data")
    try:
        public_key = serialization.load_der_public_key(public_key_der)
        pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid passkey public key") from exc
    if db.query(WebAuthnCredential).filter_by(credential_id=credential_id).first():
        raise HTTPException(status_code=409, detail="This passkey is already registered")
    db.add(WebAuthnCredential(user_id=user_id, credential_id=credential_id, public_key_pem=pem, algorithm=algorithm,
                              sign_count=int.from_bytes(authenticator_data[33:37], "big")))
    write_audit_entry(db, user_id, "PASSKEY_REGISTERED", {"credential_id_suffix": credential_id[-12:]})
    db.commit()
    return {"registered": True}


@router.post("/authentication-options")
async def authentication_options(request: Request, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    credentials = db.query(WebAuthnCredential).filter_by(user_id=user_id).all()
    if not credentials:
        raise HTTPException(status_code=404, detail="No passkey is registered")
    origin, rp_id = request_relying_party(request)
    challenge = make_challenge(user_id, "authenticate", origin, rp_id)
    return {"challenge": challenge, "rpId": rp_id, "timeout": 60000, "userVerification": "required",
            "allowCredentials": [{"type": "public-key", "id": row.credential_id} for row in credentials]}


@router.post("/authentication-verify")
async def authentication_verify(request: Request, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    body = await request.json()
    try:
        credential_id = body["credential_id"]
        client_data = unb64url(body["client_data_json"])
        authenticator_data = unb64url(body["authenticator_data"])
        signature = unb64url(body["signature"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Passkey assertion data is incomplete") from exc
    challenge = consume_challenge(user_id, "authenticate", client_data)
    counter = validate_authenticator_data(authenticator_data, str(challenge["rp_id"]))
    credential = db.query(WebAuthnCredential).filter_by(user_id=user_id, credential_id=credential_id).first()
    if not credential:
        raise HTTPException(status_code=403, detail="Passkey is not registered to this account")
    if counter and credential.sign_count and counter <= credential.sign_count:
        raise HTTPException(status_code=403, detail="Passkey counter did not advance")
    signed_data = authenticator_data + __import__("hashlib").sha256(client_data).digest()
    verify_signature(credential.public_key_pem, credential.algorithm, signed_data, signature)
    credential.sign_count = max(counter, credential.sign_count)
    write_audit_entry(db, user_id, "PASSKEY_AUTHENTICATED", {"credential_id_suffix": credential_id[-12:]})
    db.commit()
    return {"verified": True}


@router.delete("/credentials/{credential_id}")
async def delete_credential(credential_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    row = db.query(WebAuthnCredential).filter_by(user_id=user_id, credential_id=credential_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Passkey not found")
    db.delete(row)
    write_audit_entry(db, user_id, "PASSKEY_REMOVED", {"credential_id_suffix": credential_id[-12:]})
    db.commit()
    return {"removed": True}


async def verify_payment_assertion(db: Session, user_id: str, body: dict) -> bool:
    """Verify a passkey assertion included in the execute-payment request."""
    assertion = body.get("passkey_assertion")
    if not isinstance(assertion, dict):
        return False
    try:
        credential_id = assertion["credential_id"]
        client_data = unb64url(assertion["client_data_json"])
        authenticator_data = unb64url(assertion["authenticator_data"])
        signature = unb64url(assertion["signature"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Passkey assertion data is incomplete") from exc
    challenge = consume_challenge(user_id, "authenticate", client_data)
    counter = validate_authenticator_data(authenticator_data, str(challenge["rp_id"]))
    credential = db.query(WebAuthnCredential).filter_by(user_id=user_id, credential_id=credential_id).first()
    if not credential:
        raise HTTPException(status_code=403, detail="Passkey is not registered to this account")
    if counter and credential.sign_count and counter <= credential.sign_count:
        raise HTTPException(status_code=403, detail="Passkey counter did not advance")
    verify_signature(credential.public_key_pem, credential.algorithm,
                     authenticator_data + __import__("hashlib").sha256(client_data).digest(), signature)
    credential.sign_count = max(counter, credential.sign_count)
    return True
