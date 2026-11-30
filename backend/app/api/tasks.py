from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.models.detection import Detection
from app.models.payment_intent import PaymentIntent
from app.models.form_fill_session import FormFillSession

router = APIRouter(prefix="/api/v1", tags=["tasks"])


@router.get("/tasks")
async def get_tasks(db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    tasks = []
    detections = db.query(Detection).filter(Detection.user_id == user_id).order_by(Detection.created_at.desc()).all()
    for detection in detections:
        payment = db.query(PaymentIntent).filter(PaymentIntent.detection_id == detection.id).first()
        status = payment.status.value.lower() if payment else detection.status.value.lower()
        tasks.append({
            "id": detection.id,
            "type": "bill_pay",
            "title": detection.merchant,
            "merchant": detection.merchant,
            "category": detection.category,
            "amount_cents": detection.amount_cents,
            "due_date": detection.due_date,
            "status": status,
            "tier": detection.tier,
            "review_reason": detection.review_reason,
            "confidence": float(detection.confidence),
            "created_at": detection.created_at.isoformat() if detection.created_at else None,
        })
    forms = db.query(FormFillSession).filter(FormFillSession.user_id == user_id).order_by(FormFillSession.created_at.desc()).all()
    for form in forms:
        tasks.append({
            "id": form.id,
            "type": "form_fill",
            "title": f"{form.form_type.replace('_', ' ').title()} Form",
            "merchant": form.form_type,
            "category": "forms",
            "amount_cents": 0,
            "due_date": None,
            "status": form.status.lower(),
            "tier": 0,
            "confidence": 0.9,
            "created_at": form.created_at.isoformat() if form.created_at else None,
        })
    return {"tasks": tasks}
