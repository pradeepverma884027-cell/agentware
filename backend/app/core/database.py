from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, declarative_base
from app.core.config import settings

# Create SQLite engine
engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False},  # Needed for SQLite
    echo=False,  # Set to True for SQL debugging
)

# Session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Base class for models
Base = declarative_base()


def get_db():
    """Dependency for FastAPI to get DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate_sqlite_columns(target_engine) -> None:
    """Safely add missing M1 columns to existing SQLite tables."""
    if target_engine.dialect.name != "sqlite":
        return

    detection_migrations = {
        "category": "VARCHAR(64) NOT NULL DEFAULT 'general_admin'",
        "tier": "INTEGER NOT NULL DEFAULT 1",
        "review_reason": "VARCHAR(100)",
        "hold_until": "DATETIME",
        "injection_detected": "BOOLEAN NOT NULL DEFAULT 0",
    }
    payment_migrations = {
        "undo_expires_at": "DATETIME",
        "hold_until": "DATETIME",
        "safety_flags_json": "JSON",
    }
    user_migrations = {
        "profile_json": "JSON",
        "security_pin_hash": "VARCHAR(256)",
        "security_pin_salt": "VARCHAR(64)",
    }
    ingestion_migrations = {"source_id": "VARCHAR(255)"}

    with target_engine.begin() as conn:
        det_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(detections)")).fetchall()
        }
        if det_cols:
            for col_name, col_def in detection_migrations.items():
                if col_name not in det_cols:
                    conn.execute(
                        text(f"ALTER TABLE detections ADD COLUMN {col_name} {col_def}")
                    )

        pay_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(payment_intents)")).fetchall()
        }
        if pay_cols:
            for col_name, col_def in payment_migrations.items():
                if col_name not in pay_cols:
                    conn.execute(
                        text(f"ALTER TABLE payment_intents ADD COLUMN {col_name} {col_def}")
                    )

        user_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
        }
        if user_cols:
            for col_name, col_def in user_migrations.items():
                if col_name not in user_cols:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}"))

        ingestion_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(email_ingestions)")).fetchall()
        }
        if ingestion_cols and "source_id" not in ingestion_cols:
            conn.execute(text("ALTER TABLE email_ingestions ADD COLUMN source_id VARCHAR(255)"))
        if ingestion_cols:
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_email_ingestions_user_source ON email_ingestions(user_id, source_id)"))

        plaid_item_cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(plaid_items)")).fetchall()
        }
        if plaid_item_cols and "transactions_cursor" not in plaid_item_cols:
            conn.execute(text("ALTER TABLE plaid_items ADD COLUMN transactions_cursor TEXT"))

        audit_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(audit_log)")).fetchall()}
        if audit_cols and "user_id" not in audit_cols:
            conn.execute(text("ALTER TABLE audit_log ADD COLUMN user_id VARCHAR(255)"))
        if audit_cols:
            conn.execute(text("UPDATE audit_log SET user_id = 'demo_user_123' WHERE user_id IS NULL"))


def _seed_demo_data(db) -> None:
    """Idempotently seed demo user, preferences, and 2 Plaid accounts."""
    from app.models.user import User
    from app.models.plaid_account import PlaidAccount
    from app.models.demo_metric import DemoMetric
    from app.models.detection import Detection, DetectionState
    from app.models.email_ingestion import EmailIngestion
    from app.models.form_fill_session import FormFillSession
    from app.models.approval import Approval
    from app.api.preferences import UserPreferences
    from app.core.classifier import classify_email

    demo_user_id = "demo_user_123"
    user = db.query(User).filter(User.id == demo_user_id).first()
    if not user:
        user = User(
            id=demo_user_id,
            email="demo@example.com",
            name="Demo User",
            profile_json={
                "name": "Demo User",
                "address": "123 Main St, New York, NY 10001",
                "phone": "555-0100",
                "email": "demo@example.com",
                "ssn_last4": "1234",
                "dob": "1990-01-15",
                "license_number": "D1234567",
                "policy_number": "POL-987654",
            },
        )
        db.add(user)
        db.flush()

    prefs = (
        db.query(UserPreferences)
        .filter(UserPreferences.user_id == demo_user_id)
        .first()
    )
    if not prefs:
        prefs = UserPreferences(
            user_id=demo_user_id,
            per_transaction_cap=50000,
            daily_cap=200000,
            monthly_cap=1000000,
            notify_email=True,
            notify_push=False,
        )
        db.add(prefs)

    existing_accounts = (
        db.query(PlaidAccount)
        .filter(PlaidAccount.user_id == demo_user_id)
        .all()
    )
    if not existing_accounts:
        db.add_all(
            [
                PlaidAccount(
                    id="acc_demo_checking_4521",
                    user_id=demo_user_id,
                    name="Demo Checking",
                    mask="4521",
                    type="depository",
                    balance_current="5420.50",
                    balance_available="5420.50",
                ),
                PlaidAccount(
                    id="acc_demo_savings_8890",
                    user_id=demo_user_id,
                    name="Demo Savings",
                    mask="8890",
                    type="depository",
                    balance_current="12500.00",
                    balance_available="12500.00",
                ),
            ]
        )
    else:
        for acct in existing_accounts:
            if acct.id == "acc_demo_checking_4521" and acct.mask == "4892":
                acct.name = "Demo Checking"
                acct.mask = "4521"
            elif acct.id == "acc_demo_savings_8890" and acct.mask == "1234":
                acct.name = "Demo Savings"
                acct.mask = "8890"

    if db.query(Detection).filter(Detection.user_id == demo_user_id).count() == 0:
        samples = [
            "Con Edison - Your electric bill is ready. Amount due: $142.30. Due by Dec 15, 2026. Account ending in 4892.",
            "Verizon monthly statement. Total amount due: $89.95. Due by Dec 04, 2026. Account ending in 7741.",
            "National Grid gas bill. Amount due: $87.50. Due by Dec 10, 2026. Account ending in 9012.",
        ]
        for index, raw_email in enumerate(samples, start=1):
            ingestion = EmailIngestion(
                id=f"ing_demo_{index:02d}",
                user_id=demo_user_id,
                raw_email_text=raw_email,
            )
            result = classify_email(raw_email)
            detection = Detection(
                id=f"det_demo_{index:02d}",
                ingestion_id=ingestion.id,
                user_id=demo_user_id,
                merchant=result.merchant,
                amount_cents=result.amount_cents,
                due_date=result.due_date,
                confidence=str(result.confidence),
                account_hint=result.account_hint,
                category=result.category,
                tier=result.tier,
                review_reason=result.review_reason,
                injection_detected=result.injection_detected,
                status=DetectionState.REVIEW_PENDING,
            )
            db.add_all([ingestion, detection])
            db.flush()
            db.add(Approval(task_id=detection.id, tier=3, status="pending"))

    # Keep approvals actionable for pre-existing installations upgraded from
    # earlier versions that stored review detections without Approval rows.
    pending_detections = db.query(Detection).filter(
        Detection.user_id == demo_user_id,
        Detection.status.in_([DetectionState.REVIEW_PENDING, DetectionState.AWAITING_REVIEW]),
    ).all()
    for detection in pending_detections:
        if not db.query(Approval.id).filter(Approval.task_id == detection.id, Approval.status == "pending").first():
            db.add(Approval(task_id=detection.id, tier=3, status="pending"))

    if db.query(FormFillSession).filter(FormFillSession.user_id == demo_user_id).count() == 0:
        db.add(FormFillSession(
            id="ffs_demo_medical",
            user_id=demo_user_id,
            form_type="medical",
            field_map_json={
                "patient_name": {"page": 0, "x": 100, "y": 150},
                "date_of_birth": {"page": 0, "x": 100, "y": 180},
                "insurance_id": {"page": 0, "x": 100, "y": 210},
                "visit_date": {"page": 0, "x": 100, "y": 270},
                "doctor_name": {"page": 0, "x": 100, "y": 300},
                "icd10_code": {"page": 0, "x": 100, "y": 330},
                "total_charges": {"page": 0, "x": 100, "y": 360},
                "patient_signature": {"page": 0, "x": 100, "y": 450},
            },
            status="started",
        ))

    if db.query(DemoMetric).count() == 0:
        db.add(
            DemoMetric(
                detection_recall=0.0,
                field_extraction_accuracy=0.0,
                approval_flow_success=0.0,
                false_positive_rate=0.0,
                injection_block_rate=0.0,
                total_samples=0,
                non_admin_samples=0,
                categories_json={},
            )
        )

    db.commit()


def init_db(target_engine=None, session_factory=None):
    """Create all tables, run column migrations, and seed demo data."""
    from app.models import (
        user,
        email_ingestion,
        detection,
        approval,
        plaid_account,
        plaid_item,
        payment_intent,
        audit_log,
        form_fill_session,
        demo_metric,
        gmail_connection,
        webauthn_credential,
        appointment,
    )
    # Import API models that define tables
    from app.api import preferences

    effective_engine = target_engine or engine
    effective_session_factory = session_factory or SessionLocal

    Base.metadata.create_all(bind=effective_engine)
    _migrate_sqlite_columns(effective_engine)

    db = effective_session_factory()
    try:
        _seed_demo_data(db)
    finally:
        db.close()
