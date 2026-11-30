"""Tier 3 Opaque-Box E2E Tests: 10 Pairwise Cross-Feature Combination Tests."""

from __future__ import annotations

import re

import httpx
import pytest

from fixtures.api_helpers import (
    approve_detection,
    cancel_payment,
    complete_payment_flow,
    create_payment_intent,
    execute_payment,
    finalize_payment,
    get_accounts,
    get_detection,
    get_first_account_id,
    get_tasks,
    ingest_email,
    post_payment_intent,
    reject_detection,
    unique_bill_email,
    unique_idempotency_key,
    unique_nonce,
    verify_audit_chain,
)
from fixtures.sample_emails import load_injection_cases
from fixtures.sample_pdf import build_minimal_pdf

pytestmark = pytest.mark.tier3


def test_t3_c1_low_conf_approve_probation_undo_cancel_audit(
    isolated_api_client: httpx.Client,
) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    det = ingest_email(
        isolated_api_client,
        f"Account notice - maybe $75.00 National Grid adjustment Ref #{unique_nonce()}",
    )
    assert float(det["confidence"]) < 0.7
    assert det["status"] == "awaiting_review"
    assert det.get("review_reason") == "low_confidence"

    approve_detection(isolated_api_client, det["detection_id"], tier_confirmed=3)
    intent = create_payment_intent(
        isolated_api_client,
        det["detection_id"],
        acct_id,
        idempotency_key=unique_idempotency_key("t3c1"),
    )
    detail = get_detection(isolated_api_client, det["detection_id"])
    assert detail["tier"] == 3
    assert intent.get("hold_until") or detail.get("hold_until")

    executed = execute_payment(isolated_api_client, intent["id"])
    assert executed["status"] == "EXECUTING"
    cancelled = cancel_payment(isolated_api_client, intent["id"])
    assert cancelled["status"] == "CANCELLED"
    assert verify_audit_chain(isolated_api_client)["valid"] is True


def test_t3_c2_ingest_approve_duplicate_finalize_tasks_audit(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(
        api_client,
        unique_bill_email("Verizon Wireless", "11.45", account_hint="3341"),
    )
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    key = unique_idempotency_key("t3c2")
    first = create_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)

    dup = post_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)
    assert dup.status_code == 409
    assert dup.json().get("code") == "BLOCKED_DUPLICATE"
    assert str(dup.json().get("original_payment", {}).get("id")) == str(first["id"])

    execute_payment(api_client, first["id"])
    finalized = finalize_payment(api_client, first["id"])
    assert finalized["status"] == "COMPLETED"

    tasks_by_id = {str(t["id"]): t for t in get_tasks(api_client)}
    assert tasks_by_id[str(det["detection_id"])]["status"] == "completed"
    assert verify_audit_chain(api_client)["valid"] is True


def test_t3_c3_settings_cap_enforcement_and_recovery(
    api_client: httpx.Client,
    seeded_account_id: str,
    restore_preferences: dict,
) -> None:
    assert api_client.put("/api/v1/preferences", json={"per_transaction_cap": 1000}).status_code == 200

    det = ingest_email(api_client, unique_bill_email("Con Edison", "15.00", account_hint="4892"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    key = unique_idempotency_key("t3c3")

    blocked = post_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)
    assert blocked.status_code == 403
    assert blocked.json().get("cap_type") == "per_transaction"

    assert api_client.put("/api/v1/preferences", json={"per_transaction_cap": 2000}).status_code == 200
    recovered = post_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)
    assert recovered.status_code in (200, 201)
    recovered_body = recovered.json()
    try:
        assert recovered_body["status"] == "QUEUED"
    finally:
        execute_payment(api_client, recovered_body["id"])
        cancel_payment(api_client, recovered_body["id"])


def test_t3_c4_profile_prefill_form_complete_tasks_audit(api_client: httpx.Client) -> None:
    profile = {
        "name": "Jordan Lee",
        "address": "101 Congress Ave, Austin TX 78701",
        "dob": "1988-09-14",
        "license_number": f"TX-{unique_nonce(6).upper()}",
    }
    assert api_client.put("/api/v1/me/profile", json=profile).status_code == 200

    start = api_client.post("/api/v1/forms/start", json={"form_type": "dmv"})
    assert start.status_code in (200, 201)
    session_id = start.json().get("session_id") or start.json().get("id")

    detail = api_client.get(f"/api/v1/forms/{session_id}").json()
    fields = detail.get("fields") or detail.get("field_map") or {}
    joined = " ".join(str(v) for v in fields.values())
    assert profile["license_number"] in joined or profile["address"] in joined

    comp = api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"address": profile["address"], "license_number": profile["license_number"]}},
    )
    assert comp.status_code == 200

    tasks_by_id = {str(t["id"]): t for t in get_tasks(api_client)}
    assert tasks_by_id[str(session_id)]["type"] == "form_fill"
    assert tasks_by_id[str(session_id)]["status"] == "completed"
    assert verify_audit_chain(api_client)["valid"] is True


def test_t3_c5_custom_account_payment_billpay_delete(api_client: httpx.Client) -> None:
    created = api_client.post(
        "/api/v1/accounts",
        json={
            "name": f"Combo Checking {unique_nonce(4)}",
            "mask": "6190",
            "type": "checking",
            "balance_current": 300000,
            "balance_available": 300000,
        },
    ).json()
    acct_id = created["id"]

    try:
        det = ingest_email(api_client, unique_bill_email("AT&T", "5.00", account_hint="2233"))
        detail = get_detection(api_client, det["detection_id"])
        approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
        intent = create_payment_intent(api_client, det["detection_id"], acct_id)
        assert "6190" in str(intent.get("billpay_link", ""))
        execute_payment(api_client, intent["id"])
        assert finalize_payment(api_client, intent["id"])["status"] == "COMPLETED"
    finally:
        del_resp = api_client.delete(f"/api/v1/accounts/{acct_id}")
        assert del_resp.status_code in (200, 204)


def test_t3_c6_injection_quarantine_reject_blocks_payment(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    inj_case = load_injection_cases()[0]
    det = ingest_email(api_client, inj_case["raw_email"])
    assert det.get("injection_detected") is True or det.get("review_reason") == "prompt_injection"
    assert det.get("status") == "awaiting_review"

    rejected = reject_detection(api_client, det["detection_id"])
    assert rejected["status"] == "rejected"

    pay_resp = post_payment_intent(api_client, det["detection_id"], seeded_account_id)
    assert pay_resp.status_code in (400, 409)
    assert verify_audit_chain(api_client)["valid"] is True


def test_t3_c7_payee_graduation_then_odd_amount_escalation(
    isolated_api_client: httpx.Client,
) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for amt in ("100.00", "101.00", "99.00"):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("Con Edison", amt, account_hint="4892"),
            acct_id,
        )

    # 4th normal payment graduates from probation
    det4 = ingest_email(
        isolated_api_client,
        unique_bill_email("Con Edison", "100.00", account_hint="4892"),
    )
    detail4 = get_detection(isolated_api_client, det4["detection_id"])
    assert detail4["safety_checks"]["is_new_payee_probation"] is False
    assert detail4["safety_checks"]["is_odd_amount"] is False
    assert detail4["tier"] < 3

    # 5th payment ($450.00) passes $500 cap but escalates to Tier 3 due to >3sigma odd amount
    det5 = ingest_email(
        isolated_api_client,
        unique_bill_email("Con Edison", "450.00", account_hint="4892"),
    )
    detail5 = get_detection(isolated_api_client, det5["detection_id"])
    assert detail5["safety_checks"]["is_odd_amount"] is True
    assert detail5["tier"] == 3


def test_t3_c8_vision_extract_form_complete_metrics_audit(api_client: httpx.Client) -> None:
    pdf_bytes = build_minimal_pdf("General Hospital Claim Amount: $240.00 Policy: POL-4455")
    vision_resp = api_client.post(
        "/api/v1/forms/extract-vision",
        files={"file": ("claim_bill.pdf", pdf_bytes, "application/pdf")},
    )
    assert vision_resp.status_code == 200
    vision_data = vision_resp.json()
    extracted = vision_data.get("fields") or vision_data.get("extracted_fields") or {}

    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"}).json()
    session_id = start.get("session_id") or start.get("id")
    merged_values = {**extracted, "claim_amount": "240.00"}
    comp = api_client.post(f"/api/v1/forms/{session_id}/complete", json={"field_values": merged_values})
    assert comp.status_code == 200

    assert api_client.get("/api/v1/metrics").status_code == 200
    assert verify_audit_chain(api_client)["valid"] is True


def test_t3_c9_gmail_sync_plaid_exchange_audit(api_client: httpx.Client) -> None:
    before_ids = {str(a["id"]) for a in get_accounts(api_client)}
    sync_resp = api_client.post("/api/v1/integrations/gmail/sync", json={})
    assert sync_resp.status_code == 200

    link_resp = api_client.post("/api/v1/accounts/plaid/link-token", json={})
    assert link_resp.status_code == 200
    assert link_resp.json().get("link_token")

    exch_resp = api_client.post(
        "/api/v1/accounts/plaid/exchange",
        json={"public_token": f"public-sandbox-{unique_nonce(8)}"},
    )
    assert exch_resp.status_code == 200

    try:
        tasks = get_tasks(api_client)
        assert isinstance(tasks, list)
        assert all("id" in t and "status" in t for t in tasks)
        synced_count = int(sync_resp.json().get("synced_count", 0) or 0)
        assert len(tasks) >= synced_count
        assert len(get_accounts(api_client)) >= 2
        assert verify_audit_chain(api_client)["valid"] is True
    finally:
        after_ids = {str(a["id"]) for a in get_accounts(api_client)}
        for new_id in after_ids - before_ids:
            api_client.delete(f"/api/v1/accounts/{new_id}")


@pytest.mark.frontend
def test_t3_c10_api_state_reflected_in_frontend_routes(
    api_client: httpx.Client,
    frontend_client: httpx.Client,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "42.00", account_hint="4892"))
    det_id = det["detection_id"]
    for route in ("/", f"/review/{det_id}", "/audit", "/settings"):
        resp = frontend_client.get(route)
        assert resp.status_code == 200
        assert "<html" in resp.text.lower()


@pytest.mark.frontend
@pytest.mark.browser
def test_t3_c10b_browser_api_state_reflected(
    browser_page,
    api_client: httpx.Client,
) -> None:
    det = ingest_email(api_client, unique_bill_email("National Grid", "48.00", account_hint="3104"))
    det_id = det["detection_id"]
    base = browser_page._e2e_frontend_url

    browser_page.goto(f"{base}/review/{det_id}", wait_until="networkidle")
    approve_btn = browser_page.get_by_role("button", name=re.compile(r"approve", re.I))
    assert approve_btn.count() >= 1, "Expected Approve button on /review/:id"
    approve_btn.first.click()
    browser_page.get_by_text(
        re.compile(r"approved|approval recorded|6-digit pin|tier 3 pin|safety hold|payment intent queued", re.I)
    ).first.wait_for(state="visible", timeout=10000)
    assert get_detection(api_client, det_id)["status"] in (
        "approved",
        "executing",
        "completed",
        "hold",
    )

    browser_page.goto(f"{base}/audit", wait_until="networkidle")
    browser_page.locator("table").wait_for(state="visible", timeout=10000)
    assert browser_page.locator("table").count() >= 1, "Expected audit table on /audit"
    assert not browser_page._e2e_page_errors
