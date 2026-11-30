from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.audit import write_audit_entry, verify_chain
from app.models.audit_log import AuditLog

router = APIRouter(prefix="/api/v1", tags=["audit"])


@router.get("/audit")
async def get_audit_log(
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get audit log entries for the user.
    """
    entries = db.query(AuditLog).filter(AuditLog.user_id == user_id).order_by(AuditLog.id.desc()).limit(100).all()

    return {
        "entries": [
            {
                "id": entry.id,
                "entry_id": entry.entry_id,
                "prev_hash": entry.prev_hash,
                "curr_hash": entry.curr_hash,
                "action": entry.action,
                "payload_json": entry.payload_json,
                "timestamp": entry.timestamp.isoformat() + "Z" if entry.timestamp else None,
            }
            for entry in entries
        ]
    }


@router.post("/audit/verify")
async def verify_audit_chain(
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Verify the SHA256 hash chain integrity.
    """
    valid, checked = verify_chain(db)

    write_audit_entry(
        db=db,
        user_id=user_id,
        action="VERIFY_CHAIN",
        payload={"valid": valid, "checked_entries": checked},
    )
    db.commit()

    return {
        "valid": valid,
        "checked_entries": checked,
        "broken_at": None if valid else checked,
    }
