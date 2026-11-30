from pydantic import BaseModel, Field
from typing import Optional


class IngestRequest(BaseModel):
    raw_email: str = Field(..., description="Raw email text to process", max_length=50000)


class IngestResponse(BaseModel):
    detection_id: Optional[str] = None
    ingestion_id: Optional[str] = None
    merchant: str
    amount_cents: int
    due_date: Optional[str] = None
    account_hint: Optional[str] = None
    confidence: float
    category: Optional[str] = None
    tier: Optional[int] = None
    review_reason: Optional[str] = None
    injection_detected: bool = False
    is_admin: bool = True
    status: Optional[str] = None
    message: Optional[str] = None
