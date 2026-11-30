from sqlalchemy import Column, String, Text, DateTime, ForeignKey, func
from sqlalchemy.orm import relationship
from app.core.database import Base
import uuid


class EmailIngestion(Base):
    __tablename__ = "email_ingestions"

    id = Column(String(255), primary_key=True, default=lambda: f"ing_{uuid.uuid4().hex[:24]}")
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    raw_email_text = Column(Text, nullable=False)
    source_id = Column(String(255), nullable=True)
    received_at = Column(DateTime, server_default=func.now())

    # Relationship
    detection = relationship("Detection", back_populates="ingestion", uselist=False)
