from sqlalchemy import Column, DateTime, ForeignKey, String, func
from app.core.database import Base


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(String(255), primary_key=True)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    provider = Column(String(255), nullable=True)
    location = Column(String(500), nullable=True)
    starts_at = Column(String(40), nullable=False)
    notes = Column(String(2000), nullable=True)
    status = Column(String(32), nullable=False, default="draft")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
