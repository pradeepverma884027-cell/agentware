import hashlib
import json
import uuid
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from app.models.audit_log import AuditLog


def _format_timestamp(dt: datetime) -> str:
    """Format a datetime deterministically as naive UTC ISO-8601 with microseconds + Z."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(timespec="microseconds") + "Z"


def compute_hash(prev_hash: str, action: str, payload: dict, timestamp: str) -> str:
    """
    Compute SHA256 hash for audit chain.
    curr_hash = SHA256(prev_hash + action + payload_json + timestamp)
    """
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    data = f"{prev_hash}{action}{payload_json}{timestamp}"
    return hashlib.sha256(data.encode()).hexdigest()


def get_last_hash(db: Session) -> str:
    """Get the curr_hash of the most recent audit log entry, or genesis hash."""
    last_entry = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
    if last_entry:
        return last_entry.curr_hash
    return "0" * 64  # Genesis hash


def write_audit_entry(
    db: Session,
    user_id: str,
    action: str,
    payload: dict,
) -> AuditLog:
    """
    Write an audit log entry with SHA256 hash chain.
    Returns the created AuditLog entry.
    """
    prev_hash = get_last_hash(db)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    timestamp = _format_timestamp(now_utc)
    curr_hash = compute_hash(prev_hash, action, payload, timestamp)

    entry = AuditLog(
        user_id=user_id,
        entry_id=f"aud_{uuid.uuid4().hex[:24]}",
        prev_hash=prev_hash,
        curr_hash=curr_hash,
        action=action,
        payload_json=payload,
        timestamp=now_utc,
    )
    db.add(entry)
    db.flush()
    return entry


def verify_chain(db: Session) -> tuple[bool, int]:
    """
    Verify the entire audit chain from genesis.
    Returns (is_valid, checked_entries_count) when valid,
    or (False, broken_index) when invalid/tampered.
    """
    entries = db.query(AuditLog).order_by(AuditLog.id.asc()).all()
    if not entries:
        return True, 0

    expected_prev = "0" * 64
    for i, entry in enumerate(entries):
        if entry.prev_hash != expected_prev or entry.timestamp is None:
            return False, i
        # Recompute current hash
        computed = compute_hash(
            entry.prev_hash,
            entry.action,
            entry.payload_json,
            _format_timestamp(entry.timestamp),
        )
        if computed != entry.curr_hash:
            return False, i
        expected_prev = entry.curr_hash

    return True, len(entries)
