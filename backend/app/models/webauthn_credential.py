from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, func
from app.core.database import Base


class WebAuthnCredential(Base):
    __tablename__ = "webauthn_credentials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(255), ForeignKey("users.id"), nullable=False, index=True)
    credential_id = Column(String(1024), nullable=False, unique=True)
    public_key_pem = Column(Text, nullable=False)
    algorithm = Column(Integer, nullable=False)
    sign_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, server_default=func.now())
