from sqlalchemy import Column, String, Text, ForeignKey, DateTime, func
from sqlalchemy.dialects.sqlite import JSON
from app.core.database import Base
import uuid


class FormFillSession(Base):
    __tablename__ = "form_fill_sessions"

    id = Column(String(255), primary_key=True, default=lambda: f"ffs_{uuid.uuid4().hex[:24]}")
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    form_type = Column(String(50), nullable=False)  # 'insurance_claim', 'medical', 'dmv'
    field_map_json = Column(JSON, nullable=False)  # field_name -> {value, page, x, y}
    status = Column(String(20), nullable=False, default='started')  # started, completed
    created_at = Column(DateTime, server_default=func.now())