from sqlalchemy import Column, String, Text, DateTime, ForeignKey, func
from app.core.database import Base


class GmailConnection(Base):
    __tablename__ = "gmail_connections"

    user_id = Column(String(255), ForeignKey("users.id"), primary_key=True)
    access_token = Column(Text, nullable=False)
    refresh_token = Column(Text, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    email = Column(String(255), nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class GmailOAuthState(Base):
    __tablename__ = "gmail_oauth_states"

    state = Column(String(64), primary_key=True)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())
