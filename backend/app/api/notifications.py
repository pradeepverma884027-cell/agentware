import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.audit import write_audit_entry
from app.core.config import settings
from app.core.database import SessionLocal, get_db
from app.core.dependencies import get_current_user_id
from app.models.audit_log import AuditLog
from app.models.appointment import Appointment
from app.models.detection import Detection, DetectionState
from app.models.user import User
from app.api.preferences import UserPreferences

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def make_digest(db: Session, user_id: str) -> dict:
    pending = db.query(Detection).filter(
        Detection.user_id == user_id,
        Detection.status.in_([DetectionState.AWAITING_REVIEW, DetectionState.REVIEW_PENDING]),
    ).order_by(Detection.due_date.asc()).limit(20).all()
    appointments = db.query(Appointment).filter(
        Appointment.user_id == user_id, Appointment.status == "draft",
    ).order_by(Appointment.starts_at.asc()).limit(20).all()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pending_count": len(pending),
        "pending_bills": [{"merchant": row.merchant, "amount_cents": row.amount_cents, "due_date": row.due_date} for row in pending],
        "appointment_drafts": [{"id": row.id, "title": row.title, "starts_at": row.starts_at} for row in appointments],
    }


async def send_digest(db: Session, user_id: str) -> dict:
    if not settings.SENDGRID_API_KEY:
        raise HTTPException(status_code=503, detail="Set SENDGRID_API_KEY to send digest email")
    user = db.query(User).filter_by(id=user_id).first()
    if not user or not user.email or user.email.endswith("@local.invalid"):
        raise HTTPException(status_code=400, detail="Add a deliverable email address in your profile first")
    prefs = db.query(UserPreferences).filter_by(user_id=user_id).first()
    if prefs and not prefs.notify_email:
        raise HTTPException(status_code=409, detail="Email digests are disabled in Settings")
    data = make_digest(db, user_id)
    lines = [f"{item['merchant']}: ${item['amount_cents'] / 100:.2f} (due {item['due_date'] or 'date not provided'})" for item in data["pending_bills"]]
    lines.extend([f"Appointment draft: {item['title']} ({item['starts_at']})" for item in data["appointment_drafts"]])
    body = "Your Life Admin Agent daily digest\n\n" + ("\n".join(lines) if lines else "You have no bills awaiting review or appointment drafts.")
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post("https://api.sendgrid.com/v3/mail/send", headers={
            "Authorization": f"Bearer {settings.SENDGRID_API_KEY}", "Content-Type": "application/json",
        }, json={
            "personalizations": [{"to": [{"email": user.email}]}],
            "from": {"email": settings.SENDGRID_FROM_EMAIL},
            "subject": "Your Life Admin Agent daily digest",
            "content": [{"type": "text/plain", "value": body}],
        })
    if response.status_code not in (200, 202):
        raise HTTPException(status_code=502, detail="SendGrid rejected the daily digest")
    write_audit_entry(db, user_id, "DAILY_DIGEST_SENT", {"pending_count": data["pending_count"], "recipient": user.email})
    db.commit()
    return {"sent": True, "recipient": user.email, "pending_count": data["pending_count"]}


@router.get("/digest")
async def digest_preview(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    return make_digest(db, user_id)


@router.post("/digest/send")
async def send_digest_now(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    return await send_digest(db, user_id)


@router.get("/stream")
async def stream_notifications(request: Request, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    prefs = db.query(UserPreferences).filter_by(user_id=user_id).first()
    if prefs and not prefs.notify_push:
        raise HTTPException(status_code=409, detail="Push notifications are disabled in Settings")
    cursor = db.query(AuditLog.id).order_by(AuditLog.id.desc()).first()
    initial_id = int(request.query_params.get("after_id", cursor[0] if cursor else 0))

    async def events():
        last_id = initial_id
        while not await request.is_disconnected():
            session = SessionLocal()
            try:
                rows = session.query(AuditLog).filter(AuditLog.user_id == user_id, AuditLog.id > last_id).order_by(AuditLog.id.asc()).limit(50).all()
                for row in rows:
                    last_id = row.id
                    payload = {"id": row.id, "action": row.action, "payload": row.payload_json, "timestamp": row.timestamp.isoformat() if row.timestamp else None}
                    yield f"id: {row.id}\nevent: audit\ndata: {json.dumps(payload, default=str)}\n\n"
            finally:
                session.close()
            if not rows:
                yield ": keep-alive\n\n"
                await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no",
    })


async def daily_digest_scheduler():
    """Send enabled digests daily at UTC midnight when SendGrid is configured."""
    if not settings.SENDGRID_API_KEY:
        return
    while True:
        now = datetime.now(timezone.utc)
        next_run = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        await asyncio.sleep(max(1, (next_run - now).total_seconds()))
        db = SessionLocal()
        try:
            user_ids = [row.user_id for row in db.query(UserPreferences).all() if row.notify_email]
            for user_id in user_ids:
                try:
                    await send_digest(db, user_id)
                except Exception:
                    db.rollback()
        finally:
            db.close()
