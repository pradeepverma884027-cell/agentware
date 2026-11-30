from sqlalchemy import Column, String, Integer, Text, Boolean, ForeignKey, DateTime, func, Enum as SQLEnum
from sqlalchemy.orm import relationship
from app.core.database import Base
import uuid
import enum


class DetectionState(str, enum.Enum):
    INGESTED = "ingested"
    CLASSIFIED = "classified"
    AWAITING_REVIEW = "awaiting_review"
    REVIEW_PENDING = "review_pending"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Detection(Base):
    __tablename__ = "detections"

    id = Column(String(255), primary_key=True, default=lambda: f"det_{uuid.uuid4().hex[:24]}")
    ingestion_id = Column(String(255), ForeignKey("email_ingestions.id"), nullable=False)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    merchant = Column(String(255), nullable=False)
    amount_cents = Column(Integer, nullable=False)
    due_date = Column(String(20), nullable=True)  # ISO date string
    confidence = Column(String(10), nullable=False)  # Store as string to avoid float precision
    account_hint = Column(String(255), nullable=True)
    category = Column(String(64), nullable=False, default="general_admin")
    tier = Column(Integer, nullable=False, default=1)
    review_reason = Column(String(100), nullable=True)
    hold_until = Column(DateTime, nullable=True)
    injection_detected = Column(Boolean, nullable=False, default=False)
    status = Column(SQLEnum(DetectionState), nullable=False, default=DetectionState.CLASSIFIED)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    # Relationships
    ingestion = relationship("EmailIngestion", back_populates="detection")
    payment_intent = relationship("PaymentIntent", back_populates="detection", uselist=False)