"""Opaque-box HTTP helper functions for E2E tests (httpx + stdlib only)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx


def unique_nonce(length: int = 8) -> str:
    """Return a short unique hex token for test isolation."""
    return uuid.uuid4().hex[:length]


def unique_idempotency_key(prefix: str = "e2e") -> str:
    """Return a unique idempotency key for non-colliding payment requests."""
    return f"{prefix}-{uuid.uuid4().hex}"


def unique_bill_email(
    merchant: str,
    amount_dollars: str,
    due_date: str = "Dec 15",
    account_hint: str | None = None,
    extra: str = "",
) -> str:
    """Build a clear bill email with a unique reference token to avoid collisions."""
    hint = account_hint or str(1000 + (uuid.uuid4().int % 9000))
    ref = unique_nonce(6).upper()
    parts = [
        f"{merchant} - Your monthly bill statement is ready.",
        f"Amount due: ${amount_dollars}.",
        f"Due by {due_date}.",
        f"Account ending in {hint}.",
        f"Ref #{ref}.",
    ]
    if extra:
        parts.append(extra)
    return " ".join(parts)


def extract_list(payload: Any, *candidate_keys: str) -> list[dict[str, Any]]:
    """Extract a list from either a raw JSON array or an object wrapper."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in candidate_keys:
            val = payload.get(key)
            if isinstance(val, list):
                return val
    raise AssertionError(f"Expected list or dict with {candidate_keys}, got: {payload!r}")


def get_accounts(client: httpx.Client) -> list[dict[str, Any]]:
    resp = client.get("/api/v1/accounts")
    assert resp.status_code == 200, f"GET /accounts failed: {resp.status_code} {resp.text}"
    return extract_list(resp.json(), "accounts", "items")


def get_first_account_id(client: httpx.Client) -> str:
    accounts = get_accounts(client)
    assert len(accounts) >= 1, "Expected at least one seeded funding account"
    return str(accounts[0]["id"])


def get_tasks(client: httpx.Client) -> list[dict[str, Any]]:
    resp = client.get("/api/v1/tasks")
    assert resp.status_code == 200, f"GET /tasks failed: {resp.status_code} {resp.text}"
    return extract_list(resp.json(), "tasks", "items")


def get_audit_entries(client: httpx.Client) -> list[dict[str, Any]]:
    resp = client.get("/api/v1/audit")
    assert resp.status_code == 200, f"GET /audit failed: {resp.status_code} {resp.text}"
    return extract_list(resp.json(), "entries", "audit_logs", "items")


def ingest_email(client: httpx.Client, raw_email: str) -> dict[str, Any]:
    resp = client.post("/api/v1/ingest/email", json={"raw_email": raw_email})
    assert resp.status_code in (200, 201), (
        f"POST /ingest/email failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def get_detection(client: httpx.Client, detection_id: str) -> dict[str, Any]:
    resp = client.get(f"/api/v1/detections/{detection_id}")
    assert resp.status_code == 200, (
        f"GET /detections/{detection_id} failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def approve_detection(
    client: httpx.Client,
    detection_id: str,
    tier_confirmed: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"action": "approve"}
    if tier_confirmed is not None:
        body["tier_confirmed"] = tier_confirmed
    resp = client.post(f"/api/v1/approvals/{detection_id}", json=body)
    assert resp.status_code == 200, (
        f"POST /approvals/{detection_id} approve failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def reject_detection(client: httpx.Client, detection_id: str) -> dict[str, Any]:
    resp = client.post(f"/api/v1/approvals/{detection_id}", json={"action": "reject"})
    assert resp.status_code == 200, (
        f"POST /approvals/{detection_id} reject failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def post_payment_intent(
    client: httpx.Client,
    detection_id: str,
    account_id: str,
    idempotency_key: str | None = None,
) -> httpx.Response:
    payload: dict[str, Any] = {
        "detection_id": detection_id,
        "account_id": account_id,
    }
    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key
    return client.post("/api/v1/payments/intent", json=payload)


def create_payment_intent(
    client: httpx.Client,
    detection_id: str,
    account_id: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    resp = post_payment_intent(client, detection_id, account_id, idempotency_key=idempotency_key)
    assert resp.status_code in (200, 201), (
        f"POST /payments/intent failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def execute_payment(client: httpx.Client, payment_id: str) -> dict[str, Any]:
    resp = client.post(f"/api/v1/payments/{payment_id}/execute", json={})
    assert resp.status_code == 200, (
        f"POST /payments/{payment_id}/execute failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def cancel_payment(client: httpx.Client, payment_id: str) -> dict[str, Any]:
    resp = client.post(f"/api/v1/payments/{payment_id}/cancel", json={})
    assert resp.status_code == 200, (
        f"POST /payments/{payment_id}/cancel failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def finalize_payment(client: httpx.Client, payment_id: str) -> dict[str, Any]:
    resp = client.post(f"/api/v1/payments/{payment_id}/finalize", json={})
    assert resp.status_code == 200, (
        f"POST /payments/{payment_id}/finalize failed: {resp.status_code} {resp.text}"
    )
    return resp.json()


def complete_payment_flow(
    client: httpx.Client,
    raw_email: str,
    account_id: str,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ingest -> approve -> create intent -> execute -> finalize."""
    det = ingest_email(client, raw_email)
    det_id = det["detection_id"]
    detail = get_detection(client, det_id)
    approve_detection(client, det_id, tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(
        client,
        det_id,
        account_id,
        idempotency_key=idempotency_key or unique_idempotency_key(),
    )
    execute_payment(client, intent["id"])
    finalized = finalize_payment(client, intent["id"])
    return det, finalized


def verify_audit_chain(client: httpx.Client) -> dict[str, Any]:
    resp = client.post("/api/v1/audit/verify", json={})
    assert resp.status_code == 200, f"POST /audit/verify failed: {resp.status_code} {resp.text}"
    return resp.json()
