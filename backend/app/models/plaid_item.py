from sqlalchemy import Column, String, Text, DateTime, ForeignKey, func
from app.core.database import Base


class PlaidItem(Base):
    __tablename__ = "plaid_items"

    item_id = Column(String(255), primary_key=True)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False, index=True)
    access_token = Column(Text, nullable=False)
    institution_name = Column(String(255), nullable=True)
    transactions_cursor = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
