from sqlalchemy import Column, String, Integer, DateTime, ForeignKey, Text, func
from app.core.database import Base
import uuid


class Approval(Base):
    __tablename__ = "approvals"

    id = Column(String(255), primary_key=True, default=lambda: f"apr_{uuid.uuid4().hex[:24]}")
    task_id = Column(String(255), ForeignKey("detections.id"), nullable=False, index=True)
    tier = Column(Integer, nullable=False, default=3)
    status = Column(String(20), nullable=False, default="pending")
    requested_at = Column(DateTime, server_default=func.now())
    decided_at = Column(DateTime, nullable=True)
    decision_json = Column(Text, nullable=True)
    actor_id = Column(String(255), ForeignKey("users.id"), nullable=True)
