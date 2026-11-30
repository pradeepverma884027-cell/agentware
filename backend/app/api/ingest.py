from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
import uuid
from datetime import datetime

from app.core.database import get_db
from app.core.dependencies import get_current_user_id
from app.core.classifier import classify_email
from app.core.audit import write_audit_entry
from app.models.email_ingestion import EmailIngestion
from app.models.detection import Detection, DetectionState
from app.schemas.ingest import IngestRequest, IngestResponse
from app.models.approval import Approval
from app.core.state_machine import transition


def create_detection_for_ingestion(db: Session, user_id: str, ingestion: EmailIngestion, result):
    detection = Detection(
        id=f"det_{uuid.uuid4().hex[:24]}",
        ingestion_id=ingestion.id,
        user_id=user_id,
        merchant=result.merchant,
        amount_cents=result.amount_cents,
        due_date=result.due_date,
        confidence=str(result.confidence),
        account_hint=result.account_hint,
        category=result.category,
        tier=result.tier,
        review_reason=result.review_reason,
        injection_detected=result.injection_detected,
        status=DetectionState.INGESTED,
    )
    db.add(detection)
    db.flush()
    detection.status = transition(detection.status, "classify", db=db, user_id=user_id, detection_id=detection.id)
    detection.status = transition(
        detection.status,
        "review",
        db=db,
        user_id=user_id,
        detection_id=detection.id,
        confidence=result.confidence,
        injection_detected=result.injection_detected,
    )
    if detection.status in (DetectionState.AWAITING_REVIEW, DetectionState.REVIEW_PENDING):
        db.add(Approval(task_id=detection.id, tier=detection.tier, status="pending"))
    return detection

router = APIRouter(prefix="/api/v1", tags=["ingest"])


@router.post("/ingest/email", response_model=IngestResponse)
async def ingest_email(
    request: IngestRequest,
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
):
    """
    Ingest raw email text, classify it, and return detection result.
    Stores raw email and detection for audit trail.
    """
    # 1. Store raw email ingestion
    ingestion = EmailIngestion(
        id=f"ing_{uuid.uuid4().hex[:24]}",
        user_id=user_id,
        raw_email_text=request.raw_email,
    )
    db.add(ingestion)
    db.flush()

    # 2. Run classifier
    detection_result = classify_email(request.raw_email)

    # 3. Store detection
    if not detection_result.is_admin:
        write_audit_entry(
            db=db,
            user_id=user_id,
            action="NON_ADMIN_FILTERED",
            payload={"ingestion_id": ingestion.id, "confidence": detection_result.confidence},
        )
        db.commit()
        return IngestResponse(
            ingestion_id=ingestion.id,
            merchant=detection_result.merchant,
            amount_cents=detection_result.amount_cents,
            due_date=detection_result.due_date,
            account_hint=detection_result.account_hint,
            confidence=detection_result.confidence,
            category=detection_result.category,
            tier=0,
            review_reason=detection_result.review_reason,
            is_admin=False,
            message="This email did not match an actionable bill or admin task, so no payment item was created.",
        )

    detection = create_detection_for_ingestion(db, user_id, ingestion, detection_result)

    # 4. Write audit log entries
    write_audit_entry(
        db=db,
        user_id=user_id,
        action="INGEST",
        payload={"ingestion_id": ingestion.id, "raw_email_length": len(request.raw_email)},
    )

    write_audit_entry(
        db=db,
        user_id=user_id,
        action="CLASSIFY",
        payload={
            "detection_id": detection.id,
            "merchant": detection.merchant,
            "amount_cents": detection.amount_cents,
            "due_date": detection.due_date,
            "confidence": detection.confidence,
            "account_hint": detection.account_hint,
        },
    )

    write_audit_entry(
        db=db,
        user_id=user_id,
        action=("LOW_CONFIDENCE" if detection.status == DetectionState.AWAITING_REVIEW else "REVIEW_PENDING"),
        payload={"detection_id": detection.id, "review_reason": detection.review_reason},
    )
    db.commit()

    return IngestResponse(
        detection_id=detection.id,
        merchant=detection.merchant,
        amount_cents=detection.amount_cents,
        due_date=detection.due_date,
        account_hint=detection.account_hint,
        confidence=float(detection.confidence),
        category=detection.category,
        tier=detection.tier,
        review_reason=detection.review_reason,
        injection_detected=detection.injection_detected,
        is_admin=True,
        status=detection.status.value,
    )
