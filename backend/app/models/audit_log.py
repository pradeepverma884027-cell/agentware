from sqlalchemy import Column, String, Text, DateTime, Integer, func
from sqlalchemy.dialects.sqlite import JSON
from app.core.database import Base
import uuid


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(255), nullable=True, index=True)
    entry_id = Column(String(255), nullable=False, unique=True, default=lambda: f"aud_{uuid.uuid4().hex[:24]}")
    prev_hash = Column(String(64), nullable=False)  # 64-char hex, "0"*64 for genesis
    curr_hash = Column(String(64), nullable=False)  # SHA256(prev_hash + action + payload + timestamp)
    action = Column(String(50), nullable=False)  # INGEST, CLASSIFY, REVIEW_PENDING, APPROVE, REJECT, PAYMENT_INTENT, BLOCK_CAP, BLOCK_DUPLICATE, FORM_FILL, VERIFY_CHAIN
    payload_json = Column(JSON, nullable=False)
    timestamp = Column(DateTime, server_default=func.now())
