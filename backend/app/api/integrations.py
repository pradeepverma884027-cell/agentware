import base64
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.classifier import classify_email
from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.audit import write_audit_entry
from app.models.email_ingestion import EmailIngestion
from app.models.gmail_connection import GmailConnection, GmailOAuthState
from app.api.ingest import create_detection_for_ingestion

router = APIRouter(prefix="/api/v1/integrations/gmail", tags=["integrations"])


def _configured() -> bool:
    return bool(settings.GMAIL_CLIENT_ID and settings.GMAIL_CLIENT_SECRET)


@router.get("/status")
async def gmail_status(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    connection = db.query(GmailConnection).filter(GmailConnection.user_id == user_id).first()
    configured = _configured()
    return {
        "configured": configured,
        "connected": bool(connection),
        "email": connection.email if connection else None,
        "message": ("Connected to Gmail" if connection else "Connect Gmail to sync bills") if configured else "Gmail OAuth credentials are not configured — paste raw emails below",
    }


@router.get("/auth-url")
async def gmail_auth_url(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    if not _configured():
        raise HTTPException(status_code=503, detail="Gmail OAuth credentials are not configured")
    state = secrets.token_urlsafe(32)
    db.add(GmailOAuthState(state=state, user_id=user_id))
    db.commit()
    params = {
        "client_id": settings.GMAIL_CLIENT_ID,
        "redirect_uri": settings.GMAIL_REDIRECT_URI,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/gmail.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return {"auth_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}


@router.get("/callback", response_class=HTMLResponse)
async def gmail_callback(code: str = Query(...), state: str = Query(...), db: Session = Depends(get_db)):
    oauth_state = db.query(GmailOAuthState).filter(GmailOAuthState.state == state).first()
    if not oauth_state or not oauth_state.created_at or datetime.utcnow() - oauth_state.created_at > timedelta(minutes=10):
        raise HTTPException(status_code=400, detail="Gmail authorization state expired; try connecting again")
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post("https://oauth2.googleapis.com/token", data={
            "code": code,
            "client_id": settings.GMAIL_CLIENT_ID,
            "client_secret": settings.GMAIL_CLIENT_SECRET,
            "redirect_uri": settings.GMAIL_REDIRECT_URI,
            "grant_type": "authorization_code",
        })
        if response.status_code >= 400:
            raise HTTPException(status_code=502, detail="Google could not complete Gmail authorization")
        tokens = response.json()
        user_info = await client.get("https://www.googleapis.com/oauth2/v2/userinfo", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    connection = db.query(GmailConnection).filter(GmailConnection.user_id == oauth_state.user_id).first()
    if not connection:
        connection = GmailConnection(user_id=oauth_state.user_id, access_token=tokens["access_token"])
        db.add(connection)
    connection.access_token = tokens["access_token"]
    connection.refresh_token = tokens.get("refresh_token") or connection.refresh_token
    connection.expires_at = datetime.utcnow() + timedelta(seconds=int(tokens.get("expires_in", 3600)))
    connection.email = user_info.json().get("email") if user_info.status_code == 200 else None
    db.delete(oauth_state)
    write_audit_entry(db, oauth_state.user_id, "GMAIL_CONNECTED", {"email": connection.email})
    db.commit()
    return "<html><body><h2>Gmail connected</h2><p>You can close this window and return to Life Admin Agent.</p></body></html>"


async def _access_token(client: httpx.AsyncClient, connection: GmailConnection, db: Session) -> str:
    if connection.expires_at and connection.expires_at > datetime.utcnow() + timedelta(minutes=2):
        return connection.access_token
    if not connection.refresh_token:
        raise HTTPException(status_code=401, detail="Gmail authorization expired — reconnect Gmail")
    response = await client.post("https://oauth2.googleapis.com/token", data={
        "client_id": settings.GMAIL_CLIENT_ID,
        "client_secret": settings.GMAIL_CLIENT_SECRET,
        "refresh_token": connection.refresh_token,
        "grant_type": "refresh_token",
    })
    if response.status_code >= 400:
        raise HTTPException(status_code=401, detail="Gmail authorization expired — reconnect Gmail")
    data = response.json()
    connection.access_token = data["access_token"]
    connection.expires_at = datetime.utcnow() + timedelta(seconds=int(data.get("expires_in", 3600)))
    db.commit()
    return connection.access_token


def _message_text(message: dict) -> str:
    payload = message.get("payload") or {}
    headers = {h.get("name", "").lower(): h.get("value", "") for h in payload.get("headers", [])}
    pieces = [f"From: {headers.get('from', '')}", f"Subject: {headers.get('subject', '')}", message.get("snippet", "")]
    def visit(part: dict) -> None:
        body = part.get("body", {}).get("data")
        mime = part.get("mimeType", "")
        if body and mime == "text/plain":
            try:
                pieces.append(base64.urlsafe_b64decode(body + "==").decode("utf-8", "replace"))
            except (ValueError, UnicodeError):
                pass
        for child in part.get("parts", []):
            visit(child)
    visit(payload)
    return "\n".join(pieces)[:50000]


@router.post("/sync")
async def gmail_sync(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    connection = db.query(GmailConnection).filter(GmailConnection.user_id == user_id).first()
    if not connection:
        raise HTTPException(status_code=409, detail="Connect Gmail before syncing")
    ingested = 0
    filtered = 0
    async with httpx.AsyncClient(timeout=20) as client:
        token = await _access_token(client, connection, db)
        response = await client.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", params={"q": "newer_than:7d", "maxResults": 50}, headers={"Authorization": f"Bearer {token}"})
        if response.status_code >= 400:
            raise HTTPException(status_code=502, detail="Gmail message list request failed")
        messages = response.json().get("messages", [])
        for item in messages:
            existing = db.query(EmailIngestion).filter(
                EmailIngestion.user_id == user_id,
                EmailIngestion.source_id == item["id"],
            ).first()
            if existing:
                continue
            detail = await client.get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{item['id']}", params={"format": "full"}, headers={"Authorization": f"Bearer {token}"})
            if detail.status_code >= 400:
                continue
            raw = _message_text(detail.json())
            # Store only actionable bills; avoid creating tasks for newsletters and receipts.
            classified = classify_email(raw)
            ingestion = EmailIngestion(id=f"ing_{secrets.token_hex(12)}", user_id=user_id, raw_email_text=raw, source_id=item["id"])
            db.add(ingestion)
            db.flush()
            if not classified.is_admin:
                filtered += 1
                write_audit_entry(db, user_id, "NON_ADMIN_FILTERED", {"ingestion_id": ingestion.id, "source": "gmail"})
                continue
            detection = create_detection_for_ingestion(db, user_id, ingestion, classified)
            write_audit_entry(db, user_id, "GMAIL_INGEST", {"ingestion_id": ingestion.id, "detection_id": detection.id, "category": detection.category})
            ingested += 1
    db.commit()
    return {"synced_count": ingested, "filtered_count": filtered, "message": f"Synced {ingested} actionable emails; filtered {filtered} non-admin messages."}
