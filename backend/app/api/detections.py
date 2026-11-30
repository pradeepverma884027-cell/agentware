from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.models.detection import Detection, DetectionState
from app.models.payment_intent import PaymentIntent
from sqlalchemy import func
from datetime import datetime, timedelta
from app.core.audit import write_audit_entry

router = APIRouter(prefix="/api/v1", tags=["detections"])


@router.put("/detections/{detection_id}")
async def edit_detection(
    detection_id: str,
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    detection = db.query(Detection).filter(Detection.id == detection_id, Detection.user_id == user_id).first()
    if not detection:
        raise HTTPException(status_code=404, detail="Detection not found")
    if detection.status not in (DetectionState.AWAITING_REVIEW, DetectionState.REVIEW_PENDING):
        raise HTTPException(status_code=409, detail="Only a pending bill can be edited")
    if db.query(PaymentIntent).filter(PaymentIntent.detection_id == detection_id).first():
        raise HTTPException(status_code=409, detail="A bill with a payment intent cannot be edited")

    before = {"merchant": detection.merchant, "amount_cents": detection.amount_cents, "due_date": detection.due_date}
    merchant = request.get("merchant", detection.merchant)
    amount_cents = request.get("amount_cents", detection.amount_cents)
    due_date = request.get("due_date", detection.due_date)
    if not isinstance(merchant, str) or not merchant.strip() or len(merchant.strip()) > 128:
        raise HTTPException(status_code=400, detail="Payee must be 1 to 128 characters")
    if not isinstance(amount_cents, int) or isinstance(amount_cents, bool) or not 1 <= amount_cents <= 50000:
        raise HTTPException(status_code=400, detail="Amount must be between $0.01 and $500")
    if due_date is not None:
        try:
            datetime.strptime(due_date, "%Y-%m-%d")
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Due date must use YYYY-MM-DD") from exc

    detection.merchant = merchant.strip()
    detection.amount_cents = amount_cents
    detection.due_date = due_date
    amount_tier = 3 if amount_cents >= 50000 else 2 if amount_cents >= 10000 else 1
    detection.tier = max(detection.tier, amount_tier)
    write_audit_entry(db, user_id, "DETECTION_EDITED", {"detection_id": detection_id, "before": before,
                      "after": {"merchant": detection.merchant, "amount_cents": amount_cents, "due_date": due_date}})
    db.commit()
    return {"id": detection.id, "merchant": detection.merchant, "amount_cents": detection.amount_cents,
            "due_date": detection.due_date, "tier": detection.tier, "status": detection.status.value}


@router.get("/detections/{detection_id}")
async def get_detection(
    detection_id: str,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Get a specific detection by ID.
    """
    detection = db.query(Detection).filter(
        Detection.id == detection_id,
        Detection.user_id == user_id
    ).first()

    if not detection:
        raise HTTPException(status_code=404, detail="Detection not found")

    payment = db.query(PaymentIntent).filter(PaymentIntent.detection_id == detection.id).first()
    account_count = db.query(PaymentIntent).join(Detection).filter(
        Detection.user_id == user_id,
        func.lower(Detection.merchant) == detection.merchant.lower(),
        PaymentIntent.status == "COMPLETED",
    ).count()
    active_amounts = [
        row[0] for row in db.query(PaymentIntent.amount_cents).join(Detection).filter(
            Detection.user_id == user_id,
            func.lower(Detection.merchant) == detection.merchant.lower(),
            PaymentIntent.status == "COMPLETED",
        ).all()
    ]
    odd_amount = False
    if len(active_amounts) >= 3:
        import statistics
        mean = statistics.mean(active_amounts)
        deviation = statistics.pstdev(active_amounts)
        odd_amount = deviation > 0 and abs(detection.amount_cents - mean) > 3 * deviation

    per_tx_cap = 50000
    daily_cap = 200000
    from app.api.preferences import UserPreferences
    pref_row = db.query(UserPreferences).filter(UserPreferences.user_id == user_id).first()
    if pref_row:
        per_tx_cap = min(per_tx_cap, pref_row.per_transaction_cap)
        daily_cap = min(daily_cap, pref_row.daily_cap)
    daily_start = datetime.utcnow() - timedelta(hours=24)
    daily_used = db.query(func.coalesce(func.sum(PaymentIntent.amount_cents), 0)).filter(
        PaymentIntent.user_id == user_id,
        PaymentIntent.created_at >= daily_start,
        PaymentIntent.status.in_(["HOLD", "QUEUED", "EXECUTING", "READY", "COMPLETED"]),
    ).scalar() or 0

    result = {
        "id": detection.id,
        "detection_id": detection.id,
        "merchant": detection.merchant,
        "amount_cents": detection.amount_cents,
        "due_date": detection.due_date,
        "account_hint": detection.account_hint,
        "confidence": float(detection.confidence),
        "category": detection.category,
        "tier": max(detection.tier, 3 if odd_amount or account_count < 3 else 0),
        "review_reason": detection.review_reason,
        "injection_detected": detection.injection_detected,
        "hold_until": detection.hold_until.isoformat() + "Z" if detection.hold_until else None,
        "status": detection.status.value if hasattr(detection.status, 'value') else str(detection.status),
        "safety_checks": {
            "within_per_tx_cap": detection.amount_cents <= per_tx_cap,
            "within_daily_cap": daily_used + detection.amount_cents <= daily_cap,
            "is_odd_amount": odd_amount,
            "is_new_payee_probation": account_count < 3,
            "payee_payment_count": account_count,
            "injection_detected": detection.injection_detected,
            "low_confidence": float(detection.confidence) < 0.7,
            "reasons": [reason for reason, enabled in [
                ("per_transaction_cap", detection.amount_cents > per_tx_cap),
                ("daily_cap", daily_used + detection.amount_cents > daily_cap),
                ("odd_amount", odd_amount),
                ("new_payee_probation", account_count < 3),
                ("prompt_injection", detection.injection_detected),
                ("low_confidence", float(detection.confidence) < 0.7),
            ] if enabled],
        },
        "payment_intent": ({
            "id": payment.id,
            "detection_id": payment.detection_id,
            "account_id": payment.account_id,
            "amount_cents": payment.amount_cents,
            "idempotency_key": payment.idempotency_key,
            "status": payment.status.value,
            "billpay_link": payment.billpay_link,
            "tier": detection.tier,
            "hold_until": payment.hold_until.isoformat() + "Z" if payment.hold_until else None,
            "undo_expires_at": payment.undo_expires_at.isoformat() + "Z" if payment.undo_expires_at else None,
            "safety_flags": payment.safety_flags_json or [],
        } if payment else None),
    }
    return result
