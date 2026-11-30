from sqlalchemy import Column, String, Integer, ForeignKey, DateTime, func, Enum as SQLEnum, Text
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import relationship
from app.core.database import Base
import uuid
import enum


class PaymentStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    EXECUTING = "EXECUTING"
    READY = "READY"
    HOLD = "HOLD"
    BLOCKED_CAP = "BLOCKED_CAP"
    BLOCKED_DUPLICATE = "BLOCKED_DUPLICATE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class PaymentIntent(Base):
    __tablename__ = "payment_intents"

    id = Column(String(255), primary_key=True, default=lambda: f"pi_{uuid.uuid4().hex[:24]}")
    detection_id = Column(String(255), ForeignKey("detections.id"), nullable=False)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    account_id = Column(String(255), ForeignKey("plaid_accounts.id"), nullable=False)
    amount_cents = Column(Integer, nullable=False)
    idempotency_key = Column(String(255), nullable=False, unique=True)
    status = Column(SQLEnum(PaymentStatus), nullable=False, default=PaymentStatus.QUEUED)
    billpay_link = Column(Text, nullable=True)
    undo_expires_at = Column(DateTime, nullable=True)
    hold_until = Column(DateTime, nullable=True)
    safety_flags_json = Column(JSON, nullable=True, default=dict)
    created_at = Column(DateTime, server_default=func.now())

    # Relationships
    detection = relationship("Detection", back_populates="payment_intent")
    account = relationship("PlaidAccount", back_populates="payment_intents")
