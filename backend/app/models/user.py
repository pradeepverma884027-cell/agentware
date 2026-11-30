from sqlalchemy import Column, String, Text, DateTime, func
from sqlalchemy.dialects.sqlite import JSON
from app.core.database import Base
import uuid


class User(Base):
    __tablename__ = "users"

    id = Column(String(255), primary_key=True, default=lambda: f"user_{uuid.uuid4().hex[:24]}")
    email = Column(String(255), nullable=False, unique=True)
    name = Column(String(255))
    created_at = Column(DateTime, server_default=func.now())
    profile_json = Column(JSON, nullable=True)  # {name, address, phone, email, ssn_last4, dob, license_number, policy_number}
    security_pin_hash = Column(String(256), nullable=True)
    security_pin_salt = Column(String(64), nullable=True)
