from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import Column, String, Integer, DateTime, func
from sqlalchemy.dialects.sqlite import JSON
from app.core.database import Base, get_db
from app.core.dependencies import get_current_user_id
from app.core.audit import write_audit_entry
import uuid

router = APIRouter(prefix="/api/v1", tags=["preferences"])


class UserPreferences(Base):
    __tablename__ = "user_preferences"

    id = Column(String(255), primary_key=True, default=lambda: f"pref_{uuid.uuid4().hex[:24]}")
    user_id = Column(String(255), nullable=False, unique=True)
    per_transaction_cap = Column(Integer, default=50000)  # $500
    daily_cap = Column(Integer, default=200000)  # $2000
    monthly_cap = Column(Integer, default=1000000)  # $10000
    notify_email = Column(JSON, default=True)
    notify_push = Column(JSON, default=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


@router.get("/preferences")
async def get_preferences(
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get user preferences including safety caps.
    """
    prefs = db.query(UserPreferences).filter(UserPreferences.user_id == user_id).first()

    if not prefs:
        # Create default preferences
        prefs = UserPreferences(user_id=user_id)
        db.add(prefs)
        db.commit()
        db.refresh(prefs)

    return {
        "per_transaction_cap": prefs.per_transaction_cap,
        "daily_cap": prefs.daily_cap,
        "monthly_cap": prefs.monthly_cap,
        "notify_email": prefs.notify_email,
        "notify_push": prefs.notify_push,
    }


@router.put("/preferences")
async def update_preferences(
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Update user preferences including safety caps.
    """
    prefs = db.query(UserPreferences).filter(UserPreferences.user_id == user_id).first()

    if not prefs:
        prefs = UserPreferences(user_id=user_id)
        db.add(prefs)

    ceilings = {"per_transaction_cap": 50000, "daily_cap": 200000, "monthly_cap": 1000000}
    for key, ceiling in ceilings.items():
        if key in request and (
            not isinstance(request[key], int)
            or isinstance(request[key], bool)
            or not 1 <= request[key] <= ceiling
        ):
            raise HTTPException(status_code=400, detail=f"{key} must be between 1 and {ceiling} cents")
    for key in ("notify_email", "notify_push"):
        if key in request and not isinstance(request[key], bool):
            raise HTTPException(status_code=400, detail=f"{key} must be a boolean")

    # Update fields if provided
    if "per_transaction_cap" in request:
        prefs.per_transaction_cap = request["per_transaction_cap"]
    if "daily_cap" in request:
        prefs.daily_cap = request["daily_cap"]
    if "monthly_cap" in request:
        prefs.monthly_cap = request["monthly_cap"]
    if "notify_email" in request:
        prefs.notify_email = request["notify_email"]
    if "notify_push" in request:
        prefs.notify_push = request["notify_push"]

    write_audit_entry(
        db=db,
        user_id=user_id,
        action="PREFERENCES_UPDATE",
        payload=request,
    )
    db.commit()
    db.refresh(prefs)

    return {
        "per_transaction_cap": prefs.per_transaction_cap,
        "daily_cap": prefs.daily_cap,
        "monthly_cap": prefs.monthly_cap,
        "notify_email": prefs.notify_email,
        "notify_push": prefs.notify_push,
    }
