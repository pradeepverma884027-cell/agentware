from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from datetime import datetime, timedelta
import re
import uuid
from typing import Optional

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.audit import write_audit_entry
from app.core.state_machine import transition, InvalidTransition
from app.models.detection import Detection, DetectionState
from app.models.payment_intent import PaymentIntent, PaymentStatus
from app.models.plaid_account import PlaidAccount
from app.api.preferences import UserPreferences
from app.models.user import User
from app.core.pin import verify_pin
from app.models.approval import Approval
from app.api.webauthn import verify_payment_assertion

router = APIRouter(prefix="/api/v1", tags=["payments"])

# Safety caps (from PRD Section 6)
PER_TRANSACTION_CAP = 50000  # $500 in cents
DAILY_CAP = 200000  # $2000 in cents
MONTHLY_CAP = 1000000  # $10000 in cents


def bank_billpay_url(account_name: str) -> Optional[str]:
    """Return a bank's bill-pay landing page; details are never sent in the URL."""
    name = (account_name or "").casefold()
    if "chase" in name or "demo" in name:
        return "https://secure.chase.com/web/auth/dashboard#/dashboard/pay-bills"
    if "bank of america" in name or "bofa" in name:
        return "https://secure.bankofamerica.com/myaccounts/flows/billpay/"
    if "wells fargo" in name:
        return "https://connect.secure.wellsfargo.com/auth/login/present"
    if "citi" in name:
        return "https://online.citi.com/US/login.do"
    return None


def check_caps(db: Session, user_id: str, amount_cents: int, account_id: str) -> Optional[str]:
    """
    Check if payment would exceed safety caps.
    Returns error message if blocked, None if allowed.
    """
    # Per-transaction cap
    prefs = db.query(UserPreferences).filter(UserPreferences.user_id == user_id).first()
    configured_cap = prefs.per_transaction_cap if prefs else PER_TRANSACTION_CAP
    effective_cap = min(PER_TRANSACTION_CAP, configured_cap)
    if amount_cents > effective_cap:
        return f"Amount ${amount_cents/100:.2f} exceeds per-transaction cap of ${effective_cap/100:.2f}"

    # Daily cap
    rolling_day_start = datetime.utcnow() - timedelta(hours=24)
    daily_total = db.query(func.coalesce(func.sum(PaymentIntent.amount_cents), 0)).filter(
        PaymentIntent.user_id == user_id,
        PaymentIntent.created_at >= rolling_day_start,
        PaymentIntent.status.in_([PaymentStatus.HOLD, PaymentStatus.QUEUED, PaymentStatus.EXECUTING, PaymentStatus.READY, PaymentStatus.COMPLETED])
    ).scalar()

    daily_cap = min(DAILY_CAP, prefs.daily_cap if prefs else DAILY_CAP)
    if daily_total + amount_cents > daily_cap:
        return f"Daily total would exceed cap of ${daily_cap/100:.2f}"

    # Monthly cap
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    monthly_total = db.query(func.coalesce(func.sum(PaymentIntent.amount_cents), 0)).filter(
        PaymentIntent.user_id == user_id,
        PaymentIntent.created_at >= month_start,
        PaymentIntent.status.in_([PaymentStatus.HOLD, PaymentStatus.QUEUED, PaymentStatus.EXECUTING, PaymentStatus.READY, PaymentStatus.COMPLETED])
    ).scalar()

    monthly_cap = min(MONTHLY_CAP, prefs.monthly_cap if prefs else MONTHLY_CAP)
    if monthly_total + amount_cents > monthly_cap:
        return f"Monthly total would exceed cap of ${monthly_cap/100:.2f}"

    return None


def check_duplicate(db: Session, user_id: str, idempotency_key: str) -> bool:
    """
    Check if a payment with this idempotency key already exists.
    """
    existing = db.query(PaymentIntent).filter(
        PaymentIntent.user_id == user_id,
        PaymentIntent.idempotency_key == idempotency_key
    ).first()

    return existing is not None


@router.post("/payments/intent")
async def create_payment_intent(
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Create a payment intent after approval.
    Checks safety caps and idempotency.
    """
    detection_id = request.get("detection_id")
    account_id = request.get("account_id")
    idempotency_key = request.get("idempotency_key")

    if not detection_id or not account_id or not idempotency_key:
        raise HTTPException(status_code=400, detail="Missing required fields")

    # Get detection
    detection = db.query(Detection).filter(
        Detection.id == detection_id,
        Detection.user_id == user_id
    ).first()

    if not detection:
        raise HTTPException(status_code=404, detail="Detection not found")

    if not isinstance(detection.amount_cents, int) or not 1 <= detection.amount_cents <= PER_TRANSACTION_CAP:
        raise HTTPException(status_code=403, detail="Payment amount must be between $0.01 and the $500 per-transaction cap")

    if not isinstance(idempotency_key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency key must be 64 hexadecimal characters")

    # Get account
    account = db.query(PlaidAccount).filter(
        PlaidAccount.id == account_id,
        PlaidAccount.user_id == user_id
    ).first()

    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    # Check duplicate FIRST (before status check)
    if check_duplicate(db, user_id, idempotency_key):
        # Log blocked duplicate
        write_audit_entry(
            db=db,
            user_id=user_id,
            action="BLOCK_DUPLICATE",
            payload={"detection_id": detection_id, "idempotency_key": idempotency_key},
        )
        db.commit()
        raise HTTPException(status_code=409, detail="Duplicate payment prevented by idempotency key")

    if detection.status != DetectionState.APPROVED:
        raise HTTPException(status_code=400, detail="Detection not approved")

    # Check caps
    cap_error = check_caps(db, user_id, detection.amount_cents, account_id)
    if cap_error:
        # Log blocked by cap
        write_audit_entry(
            db=db,
            user_id=user_id,
            action="BLOCK_CAP",
            payload={
                "detection_id": detection_id,
                "amount_cents": detection.amount_cents,
                "reason": cap_error,
            },
        )
        db.commit()
        raise HTTPException(status_code=403, detail=cap_error)

    prior_payments = db.query(PaymentIntent).join(Detection).filter(
        PaymentIntent.user_id == user_id,
        func.lower(Detection.merchant) == detection.merchant.lower(),
        PaymentIntent.status == PaymentStatus.COMPLETED,
    ).count()
    hold_until = datetime.utcnow() + timedelta(hours=48) if prior_payments < 3 else None
    safety_flags = ["tier_3_human_approval"]
    payee_amounts = [row[0] for row in db.query(PaymentIntent.amount_cents).join(Detection).filter(
        PaymentIntent.user_id == user_id,
        func.lower(Detection.merchant) == detection.merchant.lower(),
        PaymentIntent.status == PaymentStatus.COMPLETED,
    ).all()]
    if len(payee_amounts) >= 3:
        mean = sum(payee_amounts) / len(payee_amounts)
        variance = sum((amount - mean) ** 2 for amount in payee_amounts) / len(payee_amounts)
        if variance > 0 and abs(detection.amount_cents - mean) > 3 * variance**0.5:
            safety_flags.append("odd_amount_over_3_sigma")
    if hold_until:
        safety_flags.append("new_payee_48h_probation")

    # Create payment intent
    payment = PaymentIntent(
        id=f"pi_{uuid.uuid4().hex[:24]}",
        detection_id=detection_id,
        user_id=user_id,
        account_id=account_id,
        amount_cents=detection.amount_cents,
        idempotency_key=idempotency_key,
        status=PaymentStatus.HOLD if hold_until else PaymentStatus.QUEUED,
        billpay_link=bank_billpay_url(account.name),
        hold_until=hold_until,
        safety_flags_json=safety_flags,
    )
    db.add(payment)
    db.flush()

    # Audit log
    write_audit_entry(
        db=db,
        user_id=user_id,
        action="PAYMENT_INTENT",
        payload={
            "payment_id": payment.id,
            "detection_id": detection_id,
            "amount_cents": detection.amount_cents,
            "account_id": account_id,
            "idempotency_key": idempotency_key,
            "status": payment.status.value,
            "hold_until": hold_until.isoformat() + "Z" if hold_until else None,
            "safety_flags": safety_flags,
        },
    )

    db.commit()

    return {
        "id": payment.id,
        "detection_id": detection_id,
        "amount_cents": payment.amount_cents,
        "account_id": account_id,
        "status": payment.status.value,
        "billpay_link": payment.billpay_link,
        "idempotency_key": idempotency_key,
        "tier": 3,
        "hold_until": hold_until.isoformat() + "Z" if hold_until else None,
        "safety_flags": safety_flags,
    }


@router.post("/payments/{payment_id}/execute")
async def execute_payment(
    payment_id: str,
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Prepare payment instructions after the user confirms with their approval PIN.
    """
    payment = db.query(PaymentIntent).filter(
        PaymentIntent.id == payment_id,
        PaymentIntent.user_id == user_id
    ).first()

    if not payment:
        raise HTTPException(status_code=404, detail="Payment intent not found")

    if payment.status != PaymentStatus.QUEUED:
        raise HTTPException(status_code=400, detail="Payment not in queued state")
    user = db.query(User).filter(User.id == user_id).first()
    supplied_pin = request.get("pin")
    passkey_verified = await verify_payment_assertion(db, user_id, request)
    if not passkey_verified:
        if not user or not user.security_pin_hash:
            raise HTTPException(status_code=428, detail="Register a passkey or set a 6-digit approval PIN in Settings")
        if not isinstance(supplied_pin, str) or not verify_pin(supplied_pin, user.security_pin_salt, user.security_pin_hash):
            raise HTTPException(status_code=403, detail="Approval PIN is incorrect")
    now = datetime.utcnow()
    if payment.hold_until and now < payment.hold_until:
        raise HTTPException(status_code=423, detail=f"New payee probation hold remains until {payment.hold_until.isoformat()}Z")
    payment.status = PaymentStatus.EXECUTING
    payment.undo_expires_at = now + timedelta(seconds=30)
    detection = db.query(Detection).filter(Detection.id == payment.detection_id).first()
    if detection:
        try:
            transition(
                current_state=detection.status,
                event="execute",
                db=db,
                user_id=user_id,
                detection_id=detection.id,
            )
            detection.status = DetectionState.EXECUTING
        except InvalidTransition as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    write_audit_entry(
        db=db,
        user_id=user_id,
        action="PAYMENT_UNDO_WINDOW",
        payload={
            "payment_id": payment.id,
            "detection_id": payment.detection_id,
            "amount_cents": payment.amount_cents,
            "confirmation_method": "passkey" if passkey_verified else "pin",
            "undo_expires_at": payment.undo_expires_at.isoformat() + "Z",
        },
    )

    db.commit()

    return {
        "id": payment.id,
        "status": payment.status.value,
        "billpay_link": payment.billpay_link,
        "idempotency_key": payment.idempotency_key,
        "undo_expires_at": payment.undo_expires_at.isoformat() + "Z",
        "undo_seconds_remaining": 30,
        "tier": 3,
        "hold_until": payment.hold_until.isoformat() + "Z" if payment.hold_until else None,
    }


def _get_payment_or_404(db: Session, user_id: str, payment_id: str) -> PaymentIntent:
    payment = db.query(PaymentIntent).filter(
        PaymentIntent.id == payment_id, PaymentIntent.user_id == user_id
    ).first()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment intent not found")
    return payment


@router.post("/payments/{payment_id}/cancel")
async def cancel_payment(payment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    payment = _get_payment_or_404(db, user_id, payment_id)
    if payment.status != PaymentStatus.EXECUTING or not payment.undo_expires_at or datetime.utcnow() > payment.undo_expires_at:
        raise HTTPException(status_code=409, detail="The 30-second undo window has expired")
    payment.status = PaymentStatus.CANCELLED
    detection = db.query(Detection).filter(Detection.id == payment.detection_id, Detection.user_id == user_id).first()
    if detection:
        try:
            detection.status = transition(detection.status, "cancel", db=db, user_id=user_id, detection_id=detection.id)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    write_audit_entry(db, user_id, "CANCEL_PAYMENT", {"payment_id": payment.id, "detection_id": payment.detection_id})
    db.commit()
    return {"id": payment.id, "status": payment.status.value}


@router.post("/payments/{payment_id}/finalize")
async def finalize_payment(payment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    payment = _get_payment_or_404(db, user_id, payment_id)
    if payment.status != PaymentStatus.EXECUTING or not payment.undo_expires_at:
        raise HTTPException(status_code=409, detail="Payment is not in the undo window")
    if datetime.utcnow() < payment.undo_expires_at:
        raise HTTPException(status_code=409, detail="Wait until the 30-second undo window expires")
    payment.status = PaymentStatus.READY
    write_audit_entry(db, user_id, "PAYMENT_QUEUED", {
        "payment_id": payment.id,
        "detection_id": payment.detection_id,
        "amount_cents": payment.amount_cents,
        "next_step": "user_pays_manually_through_bank_bill_pay",
    })
    db.commit()
    return {"id": payment.id, "status": payment.status.value, "billpay_link": payment.billpay_link}


@router.post("/payments/{payment_id}/confirm")
async def confirm_payment(payment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    payment = _get_payment_or_404(db, user_id, payment_id)
    if payment.status != PaymentStatus.READY:
        raise HTTPException(status_code=409, detail="Payment instructions are not ready")
    payment.status = PaymentStatus.COMPLETED
    detection = db.query(Detection).filter(Detection.id == payment.detection_id, Detection.user_id == user_id).first()
    if detection:
        try:
            detection.status = transition(detection.status, "complete", db=db, user_id=user_id, detection_id=detection.id)
        except InvalidTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    write_audit_entry(db, user_id, "PAYMENT_USER_CONFIRMED", {
        "payment_id": payment.id,
        "detection_id": payment.detection_id,
        "amount_cents": payment.amount_cents,
        "confirmation_source": "user_attestation_after_bank_bill_pay",
    })
    db.commit()
    return {"id": payment.id, "status": payment.status.value}


@router.post("/payments/{payment_id}/release")
async def release_payment_hold(payment_id: str, db: Session = Depends(get_db), user_id: str = Depends(get_current_user_id)):
    payment = _get_payment_or_404(db, user_id, payment_id)
    if payment.status != PaymentStatus.HOLD or not payment.hold_until:
        raise HTTPException(status_code=409, detail="Payment is not on a probation hold")
    if datetime.utcnow() < payment.hold_until:
        raise HTTPException(status_code=423, detail=f"Probation hold remains until {payment.hold_until.isoformat()}Z")
    payment.status = PaymentStatus.QUEUED
    write_audit_entry(db, user_id, "PAYMENT_HOLD_RELEASED", {"payment_id": payment.id})
    db.commit()
    return {"id": payment.id, "status": payment.status.value}


@router.post("/approvals/{detection_id}")
async def handle_approval(
    detection_id: str,
    request: dict,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Approve or reject a detection.
    """
    action = request.get("action")

    if action not in ["approve", "reject"]:
        raise HTTPException(status_code=400, detail="Invalid action")

    detection = db.query(Detection).filter(
        Detection.id == detection_id,
        Detection.user_id == user_id
    ).first()

    if not detection:
        raise HTTPException(status_code=404, detail="Detection not found")

    if detection.status not in (DetectionState.REVIEW_PENDING, DetectionState.AWAITING_REVIEW):
        raise HTTPException(status_code=400, detail="Detection not in review pending state")

    approval = db.query(Approval).filter(Approval.task_id == detection_id, Approval.status == "pending").order_by(Approval.requested_at.desc()).first()
    if not approval:
        raise HTTPException(status_code=409, detail="No pending approval decision exists for this detection")

    # Transition state
    try:
        transition(
            current_state=detection.status,
            event=action,
            db=db,
            user_id=user_id,
            detection_id=detection_id,
        )

        if action == "approve":
            detection.status = DetectionState.APPROVED
            detection.tier = 3  # Every payment is a Tier 3 action in the frozen PRD.
            approval.status = "approved"
        else:
            detection.status = DetectionState.REJECTED
            approval.status = "rejected"
        approval.tier = 3
        approval.actor_id = user_id
        approval.decided_at = datetime.utcnow()
        approval.decision_json = '{"action":"' + action + '","tier":3}'

        db.commit()

        return {"status": "ok", "detection_id": detection_id, "action": action}
    except InvalidTransition as e:
        raise HTTPException(status_code=400, detail=str(e))
