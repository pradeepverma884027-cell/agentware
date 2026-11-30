"""
Explicit State Machine for Detection lifecycle.
Predictable, auditable transitions using Python enum + match.
No LangGraph, no async queue.
"""
import math
from typing import Optional
from sqlalchemy.orm import Session
from app.models.detection import DetectionState
from app.core.audit import write_audit_entry


class InvalidTransition(Exception):
    """Raised when an invalid state transition is attempted."""
    pass


VALID_TRANSITIONS = {
    DetectionState.INGESTED: [DetectionState.CLASSIFIED],
    DetectionState.CLASSIFIED: [
        DetectionState.AWAITING_REVIEW,
        DetectionState.REVIEW_PENDING,
    ],
    DetectionState.AWAITING_REVIEW: [
        DetectionState.APPROVED,
        DetectionState.REJECTED,
    ],
    DetectionState.REVIEW_PENDING: [
        DetectionState.APPROVED,
        DetectionState.REJECTED,
    ],
    DetectionState.APPROVED: [
        DetectionState.EXECUTING,
        DetectionState.FAILED,
        DetectionState.CANCELLED,
    ],
    DetectionState.EXECUTING: [
        DetectionState.COMPLETED,
        DetectionState.FAILED,
        DetectionState.CANCELLED,
    ],
    DetectionState.COMPLETED: [],
    DetectionState.REJECTED: [],
    DetectionState.FAILED: [],
    DetectionState.CANCELLED: [],
}

KNOWN_EVENTS = {
    "classify",
    "review",
    "approve",
    "reject",
    "execute",
    "cancel",
    "complete",
    "fail",
}


def transition(
    current_state: DetectionState,
    event: str,
    db: Session = None,
    user_id: str = None,
    detection_id: str = None,
    confidence: Optional[float] = None,
    injection_detected: bool = False,
) -> DetectionState:
    """
    Transition to the next state based on the current state and event.

    Supports passing either a DetectionState enum or a Detection model instance
    as `current_state`.
    """
    if isinstance(current_state, DetectionState):
        state = current_state
    elif isinstance(current_state, str):
        try:
            state = DetectionState(current_state)
        except ValueError as exc:
            raise InvalidTransition(f"Invalid current state: {current_state!r}") from exc
    elif hasattr(current_state, "status"):
        raw_status = current_state.status
        if isinstance(raw_status, DetectionState):
            state = raw_status
        else:
            try:
                state = DetectionState(raw_status)
            except (ValueError, TypeError) as exc:
                raise InvalidTransition(f"Invalid current state: {raw_status!r}") from exc
        if confidence is None and getattr(current_state, "confidence", None) is not None:
            try:
                parsed_conf = float(current_state.confidence)
                confidence = parsed_conf if math.isfinite(parsed_conf) else 0.0
            except (TypeError, ValueError):
                confidence = 0.0
        if not injection_detected:
            injection_detected = bool(getattr(current_state, "injection_detected", False))
        if detection_id is None:
            detection_id = getattr(current_state, "id", None)
    else:
        raise InvalidTransition(f"Invalid current state: {current_state!r}")

    if confidence is not None:
        try:
            parsed_explicit = float(confidence)
            confidence = parsed_explicit if math.isfinite(parsed_explicit) else 0.0
        except (TypeError, ValueError):
            confidence = 0.0

    if event not in KNOWN_EVENTS:
        raise InvalidTransition(
            f"Unknown event: {event} for state {state.value}"
        )

    allowed_states = VALID_TRANSITIONS.get(state, [])
    target_state: Optional[DetectionState] = None

    match (state, event):
        case (DetectionState.INGESTED, "classify"):
            target_state = DetectionState.CLASSIFIED
        case (DetectionState.CLASSIFIED, "review"):
            if injection_detected or (confidence is not None and confidence < 0.7):
                target_state = DetectionState.AWAITING_REVIEW
            else:
                target_state = DetectionState.REVIEW_PENDING
        case (DetectionState.AWAITING_REVIEW | DetectionState.REVIEW_PENDING, "approve"):
            target_state = DetectionState.APPROVED
        case (DetectionState.AWAITING_REVIEW | DetectionState.REVIEW_PENDING, "reject"):
            target_state = DetectionState.REJECTED
        case (DetectionState.APPROVED, "execute"):
            target_state = DetectionState.EXECUTING
        case (DetectionState.EXECUTING, "complete"):
            target_state = DetectionState.COMPLETED
        case (DetectionState.APPROVED | DetectionState.EXECUTING, "cancel"):
            target_state = DetectionState.CANCELLED
        case (DetectionState.APPROVED | DetectionState.EXECUTING, "fail"):
            target_state = DetectionState.FAILED
        case _:
            target_state = None

    if target_state is None or target_state not in allowed_states:
        raise InvalidTransition(
            f"Invalid transition from {state.value} with event '{event}'. "
            f"Allowed next states: {[s.value for s in allowed_states]}"
        )

    if db and user_id and detection_id:
        write_audit_entry(
            db=db,
            user_id=user_id,
            action="STATE_TRANSITION",
            payload={
                "detection_id": detection_id,
                "from_state": state.value,
                "to_state": target_state.value,
                "event": event,
            },
        )

    return target_state