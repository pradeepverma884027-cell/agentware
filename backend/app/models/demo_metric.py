from sqlalchemy import Column, Integer, Float, DateTime, func
from sqlalchemy.dialects.sqlite import JSON
from app.core.database import Base


class DemoMetric(Base):
    __tablename__ = "demo_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    detection_recall = Column(Float, nullable=False, default=0.0)
    field_extraction_accuracy = Column(Float, nullable=False, default=0.0)
    approval_flow_success = Column(Float, nullable=False, default=0.0)
    false_positive_rate = Column(Float, nullable=False, default=0.0)
    injection_block_rate = Column(Float, nullable=False, default=0.0)
    total_samples = Column(Integer, nullable=False, default=0)
    non_admin_samples = Column(Integer, nullable=False, default=0)
    categories_json = Column(JSON, nullable=True, default=dict)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    @property
    def categories(self) -> dict:
        return self.categories_json or {}
