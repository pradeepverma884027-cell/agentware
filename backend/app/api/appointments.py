from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session
import uuid

from app.core.audit import write_audit_entry
from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.models.appointment import Appointment
import re
import calendar

router = APIRouter(prefix="/api/v1/appointments", tags=["appointments"])


def _serialize(item: Appointment) -> dict:
    return {"id": item.id, "title": item.title, "provider": item.provider, "location": item.location,
            "starts_at": item.starts_at, "notes": item.notes, "status": item.status,
            "created_at": item.created_at.isoformat() if item.created_at else None}


@router.get("")
async def list_appointments(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    rows = db.query(Appointment).filter_by(user_id=user_id).order_by(Appointment.starts_at.asc()).all()
    return {"appointments": [_serialize(item) for item in rows]}


@router.post("")
async def create_appointment(request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    title = str(request.get("title", "")).strip()
    starts_at = str(request.get("starts_at", "")).strip()
    if not title or len(title) > 255:
        raise HTTPException(status_code=400, detail="Appointment title is required (255 characters maximum)")
    try:
        parsed = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Choose a valid appointment date and time") from exc
    item = Appointment(id=f"apt_{uuid.uuid4().hex[:24]}", user_id=user_id, title=title,
                       provider=str(request.get("provider", "")).strip()[:255] or None,
                       location=str(request.get("location", "")).strip()[:500] or None,
                       starts_at=parsed.isoformat(), notes=str(request.get("notes", "")).strip()[:2000] or None,
                       status="draft")
    db.add(item)
    write_audit_entry(db, user_id, "APPOINTMENT_DRAFT_CREATED", {"appointment_id": item.id, "title": item.title})
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.post("/from-email")
async def draft_appointment_from_email(request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    raw = str(request.get("raw_email", ""))[:50000]
    if not raw:
        raise HTTPException(status_code=400, detail="Paste the appointment email first")
    date_match = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b|\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:,?\s+(20\d{2}))?", raw, re.I)
    time_match = re.search(r"\b(?:at\s+)?(0?[1-9]|1[0-2])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)\b", raw, re.I)
    if not date_match or not time_match:
        raise HTTPException(status_code=422, detail="Could not confidently find both a date and time. Create the draft manually and review it.")
    try:
        if date_match.group(1):
            date_value = datetime(int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3))).date()
        else:
            month = next((index for index in range(1, 13) if calendar.month_name[index].lower().startswith(date_match.group(4).lower()[:3])), 0)
            if not month:
                raise ValueError("unknown month")
            date_value = datetime(int(date_match.group(6) or datetime.now().year), month, int(date_match.group(5))).date()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The appointment email contains an invalid date") from exc
    hour = int(time_match.group(1)) % 12 + (12 if time_match.group(3).lower().startswith("p") else 0)
    minute = int(time_match.group(2) or 0)
    starts_at = datetime.combine(date_value, datetime.min.time()).replace(hour=hour, minute=minute).astimezone().isoformat()
    provider_match = re.search(r"\bwith\s+([^\n,.;]{2,80})", raw, re.I)
    subject_match = re.search(r"(?im)^subject:\s*(.+)$", raw)
    title = (subject_match.group(1).strip() if subject_match else "Appointment")[:255]
    item = Appointment(id=f"apt_{uuid.uuid4().hex[:24]}", user_id=user_id, title=title,
                       provider=provider_match.group(1).strip()[:255] if provider_match else None,
                       starts_at=starts_at, notes="Draft extracted from pasted email. Review all details before confirming.", status="draft")
    db.add(item)
    write_audit_entry(db, user_id, "APPOINTMENT_DRAFT_EXTRACTED", {"appointment_id": item.id, "source": "manual_email", "title": item.title})
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.put("/{appointment_id}")
async def update_appointment(appointment_id: str, request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    item = db.query(Appointment).filter_by(id=appointment_id, user_id=user_id).first()
    if not item or item.status != "draft":
        raise HTTPException(status_code=404, detail="Editable appointment draft not found")
    title = str(request.get("title", item.title)).strip()
    if not title or len(title) > 255:
        raise HTTPException(status_code=400, detail="Appointment title is required (255 characters maximum)")
    starts_at = str(request.get("starts_at", item.starts_at)).strip()
    try:
        starts_at = datetime.fromisoformat(starts_at.replace("Z", "+00:00")).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Choose a valid appointment date and time") from exc
    item.title = title
    item.provider = str(request.get("provider", item.provider or "")).strip()[:255] or None
    item.location = str(request.get("location", item.location or "")).strip()[:500] or None
    item.starts_at = starts_at
    item.notes = str(request.get("notes", item.notes or "")).strip()[:2000] or None
    write_audit_entry(db, user_id, "APPOINTMENT_DRAFT_UPDATED", {"appointment_id": item.id})
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.post("/{appointment_id}/confirm")
async def confirm_appointment(appointment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    item = db.query(Appointment).filter_by(id=appointment_id, user_id=user_id).first()
    if not item or item.status != "draft":
        raise HTTPException(status_code=404, detail="Appointment draft not found")
    item.status = "scheduled"
    write_audit_entry(db, user_id, "APPOINTMENT_CONFIRMED", {"appointment_id": item.id, "starts_at": item.starts_at})
    db.commit()
    db.refresh(item)
    return _serialize(item)


@router.post("/{appointment_id}/skip")
async def skip_appointment(appointment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    item = db.query(Appointment).filter_by(id=appointment_id, user_id=user_id).first()
    if not item or item.status != "draft":
        raise HTTPException(status_code=404, detail="Appointment draft not found")
    item.status = "skipped"
    write_audit_entry(db, user_id, "APPOINTMENT_SKIPPED", {"appointment_id": item.id})
    db.commit()
    return _serialize(item)


@router.get("/{appointment_id}/calendar.ics")
async def appointment_calendar_file(appointment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    item = db.query(Appointment).filter_by(id=appointment_id, user_id=user_id, status="scheduled").first()
    if not item:
        raise HTTPException(status_code=404, detail="Confirmed appointment not found")
    start = datetime.fromisoformat(item.starts_at.replace("Z", "+00:00"))
    end = start + timedelta(minutes=30)
    def esc(value: str | None) -> str:
        return (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    def stamp(value: datetime) -> str:
        return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    contents = "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Life Admin Agent//Appointment//EN", "BEGIN:VEVENT",
        f"UID:{item.id}@life-admin-agent", f"DTSTAMP:{datetime.now().astimezone().strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{stamp(start)}", f"DTEND:{stamp(end)}", f"SUMMARY:{esc(item.title)}",
        f"LOCATION:{esc(item.location)}", f"DESCRIPTION:{esc(item.notes)}", "END:VEVENT", "END:VCALENDAR", "",
    ])
    return Response(contents, media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="{item.id}.ics"'})
