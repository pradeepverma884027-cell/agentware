from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.database import init_db, get_db
from app.core.dependencies import get_current_user_id
from app.models.user import User
from app.models.plaid_account import PlaidAccount
from app.core.audit import write_audit_entry
from sqlalchemy.orm import Session
from pathlib import Path
import json
import os
import asyncio
from contextlib import asynccontextmanager
from app.core.pin import hash_pin, verify_pin

# Initialize database on startup
init_db()

@asynccontextmanager
async def lifespan(_app: FastAPI):
    digest_task = None
    if settings.SENDGRID_API_KEY:
        from app.api.notifications import daily_digest_scheduler
        digest_task = asyncio.create_task(daily_digest_scheduler())
    try:
        yield
    finally:
        if digest_task:
            digest_task.cancel()
            await asyncio.gather(digest_task, return_exceptions=True)


app = FastAPI(
    title="Life Admin Agent API",
    version="0.1.0",
    description="Backend for Life Admin Agent - automates personal paperwork with human-in-the-loop approval",
    lifespan=lifespan,
)

# CORS configuration
origins = [o.strip() for o in settings.CORS_ORIGINS.split(",")]
app.state.allowed_cors_origins = origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"https://[a-z0-9-]+\.ngrok-free\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    """Health check endpoint - returns ok if service is running."""
    return {"status": "ok"}


def ensure_user(db: Session, user_id: str) -> User:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        is_demo = user_id == "demo_user_123"
        user = User(
            id=user_id,
            email="demo@example.com" if is_demo else f"{user_id}@local.invalid",
            name="Demo User" if is_demo else None,
            profile_json={"name": "Demo User", "email": "demo@example.com"} if is_demo else {},
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


@app.get("/api/v1/me")
async def get_me(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    user = ensure_user(db, user_id)
    profile = user.profile_json or {}
    return {"user_id": user.id, "email": profile.get("email", user.email), "name": profile.get("name", user.name), "profile": profile}


@app.put("/api/v1/me/profile")
async def update_profile(request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    user = ensure_user(db, user_id)
    profile = request.get("profile", {key: value for key, value in request.items() if key != "profile"})
    if not isinstance(profile, dict):
        raise HTTPException(status_code=400, detail="Profile must be an object")
    allowed = {"name", "email", "address", "phone", "dob", "ssn_last4", "license_number", "policy_number", "default_account_id"}
    sanitized = {key: value for key, value in profile.items() if key in allowed and (isinstance(value, str) or value is None)}
    if sanitized.get("email") and "@" not in sanitized["email"]:
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    default_account_id = sanitized.get("default_account_id")
    if default_account_id and not db.query(PlaidAccount).filter(
        PlaidAccount.id == default_account_id, PlaidAccount.user_id == user_id
    ).first():
        raise HTTPException(status_code=400, detail="Default funding account must belong to this user")
    user.profile_json = {**(user.profile_json or {}), **sanitized}
    if sanitized.get("name"):
        user.name = sanitized["name"]
    write_audit_entry(db, user_id, "PROFILE_UPDATE", {"fields": sorted(sanitized)})
    db.commit()
    return {"profile": user.profile_json}


@app.get("/api/v1/me/pin/status")
async def pin_status(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    user = ensure_user(db, user_id)
    return {"configured": bool(user.security_pin_hash and user.security_pin_salt)}


@app.put("/api/v1/me/pin")
async def set_security_pin(request: dict, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    user = ensure_user(db, user_id)
    pin = request.get("pin")
    current_pin = request.get("current_pin")
    if not isinstance(pin, str) or not pin.isdigit() or len(pin) != 6:
        raise HTTPException(status_code=400, detail="PIN must be exactly 6 digits")
    if user.security_pin_hash:
        if not isinstance(current_pin, str) or not user.security_pin_salt:
            raise HTTPException(status_code=403, detail="Current PIN is required")
        if not verify_pin(current_pin, user.security_pin_salt, user.security_pin_hash):
            raise HTTPException(status_code=403, detail="Current PIN is incorrect")
    salt = os.urandom(16)
    user.security_pin_salt = salt.hex()
    user.security_pin_hash = hash_pin(pin, salt)
    write_audit_entry(db, user_id, "SECURITY_PIN_SET", {"updated": True})
    db.commit()
    return {"configured": True}


@app.get("/api/v1/metrics")
async def get_metrics(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    from app.models.demo_metric import DemoMetric
    metrics = db.query(DemoMetric).order_by(DemoMetric.updated_at.desc()).first()
    path = Path(__file__).resolve().parents[1] / "data" / "eval" / "metrics.json"
    try:
        evaluation = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        evaluation = {}
    if metrics and metrics.total_samples > 0:
        return {
            "detection_recall": metrics.detection_recall,
            "field_extraction_accuracy": metrics.field_extraction_accuracy,
            "approval_flow_success": metrics.approval_flow_success,
            "false_positive_rate": metrics.false_positive_rate,
            "injection_block_rate": metrics.injection_block_rate,
            "total_samples": metrics.total_samples,
            "non_admin_samples": metrics.non_admin_samples,
            "categories": metrics.categories,
            "updated_at": metrics.updated_at.isoformat() if metrics.updated_at else None,
        }
    if not evaluation:
        raise HTTPException(status_code=404, detail="No evaluation metrics have been recorded")
    return {
        "detection_recall": evaluation.get("detection_rate"),
        "field_extraction_accuracy": evaluation.get("extraction_accuracy"),
            "approval_flow_success": (
                evaluation.get("approval_flow_success")
                if evaluation.get("approval_flow_samples", 0) >= 5
                else None
            ),
        "false_positive_rate": (
            evaluation.get("false_positive_rate")
            if evaluation.get("false_positive_samples", 0) >= 100
            else None
        ),
        "injection_block_rate": (
            evaluation.get("injection_block_rate")
            if evaluation.get("injection_samples", 0) >= 20
            else None
        ),
        "total_samples": evaluation.get("total_samples", 0),
        "non_admin_samples": (
            evaluation.get("false_positive_samples")
            if evaluation.get("false_positive_samples", 0) >= 100
            else None
        ),
        "updated_at": None,
        "categories": {},
        "source": "backend/data/eval/metrics.json",
    }


from app.api import ingest, tasks, detections, accounts, payments, audit, forms, preferences, integrations, webauthn, appointments, notifications
app.include_router(ingest.router)
app.include_router(tasks.router)
app.include_router(detections.router)
app.include_router(accounts.router)
app.include_router(payments.router)
app.include_router(audit.router)
app.include_router(forms.router)
app.include_router(preferences.router)
app.include_router(integrations.router)
app.include_router(webauthn.router)
app.include_router(appointments.router)
app.include_router(notifications.router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8001)
