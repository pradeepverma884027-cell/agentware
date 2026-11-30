from sqlalchemy import Column, String, Text, ForeignKey, DateTime, func
from sqlalchemy.orm import relationship
from app.core.database import Base
import uuid


class PlaidAccount(Base):
    __tablename__ = "plaid_accounts"

    id = Column(String(255), primary_key=True)  # Plaid account_id
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    name = Column(String(255), nullable=False)  # "Chase Checking"
    mask = Column(String(4), nullable=False)    # "4892"
    type = Column(String(50), nullable=False)   # "depository"
    balance_current = Column(String(20), nullable=True)  # Store as string for precision
    balance_available = Column(String(20), nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    # Relationship
    payment_intents = relationship("PaymentIntent", back_populates="account")