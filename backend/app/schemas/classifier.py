from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class AdminCategory(str, Enum):
    UTILITIES = "utilities"
    TELECOM = "telecom"
    INSURANCE = "insurance"
    HOUSING = "housing"
    HEALTHCARE = "healthcare"
    AUTO_DMV = "auto_dmv"
    EDUCATION_CHILDCARE = "education_childcare"
    SUBSCRIPTIONS = "subscriptions"
    BANKING_CREDIT = "banking_credit"
    TAXES_GOV = "taxes_gov"
    SERVICES = "services"
    GENERAL_ADMIN = "general_admin"
    NON_ADMIN = "non_admin"


ADMIN_CATEGORIES = tuple(c.value for c in AdminCategory if c != AdminCategory.NON_ADMIN)


class DetectionResult(BaseModel):
    merchant: str
    amount_cents: int
    due_date: Optional[str] = None
    confidence: float
    account_hint: Optional[str] = None
    category: str = AdminCategory.NON_ADMIN.value
    tier: int = 1
    review_reason: Optional[str] = None
    injection_detected: bool = False
    injection_reasons: list[str] = Field(default_factory=list)
    sanitized_text: str = ""
    is_admin: bool = False