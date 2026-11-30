"""Tier 4 Opaque-Box E2E Tests: 6 Real-World End-to-End Application Scenarios."""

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
    get_audit_entries,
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
from fixtures.sample_emails import NON_ADMIN_EMAILS, load_injection_cases
from fixtures.sample_pdf import build_acroform_pdf, build_minimal_pdf

pytestmark = pytest.mark.tier4


def test_t4_s1_prd_6step_3min_demo_flow(
    api_client: httpx.Client,
    frontend_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    """Full 6-step 3-minute PRD demo flow across backend API + frontend routes."""
    # Step 1: Dashboard & Email Ingestion
    assert frontend_client.get("/").status_code == 200
    det = ingest_email(
        api_client,
        unique_bill_email("Con Edison", "142.30", due_date="Dec 15", account_hint="4892"),
    )
    det_id = det["detection_id"]
    assert det["merchant"] in ("ConEd", "Con Edison")
    assert det["amount_cents"] == 14230
    assert det["status"] == "review_pending"
    assert any(str(t["id"]) == str(det_id) for t in get_tasks(api_client))

    # Step 2: Review Queue & Explicit Approval
    assert frontend_client.get(f"/review/{det_id}").status_code == 200
    detail = get_detection(api_client, det_id)
    assert isinstance(detail.get("safety_checks"), dict)
    approved = approve_detection(api_client, det_id, tier_confirmed=detail.get("tier", 1))
    assert approved["status"] == "approved"

    # Step 3: Execute Payment -> Bank BillPay Link -> Finalize -> Audit Verify
    dup_key = unique_idempotency_key("demo_step3")
    intent = create_payment_intent(api_client, det_id, seeded_account_id, idempotency_key=dup_key)
    assert str(intent.get("billpay_link", "")).startswith("http")
    executed = execute_payment(api_client, intent["id"])
    assert executed["status"] == "EXECUTING"
    assert 0 < float(executed.get("undo_seconds_remaining", 0)) <= 30
    finalized = finalize_payment(api_client, intent["id"])
    assert finalized["status"] == "COMPLETED"

    assert frontend_client.get("/audit").status_code == 200
    verify_res = verify_audit_chain(api_client)
    assert verify_res["valid"] is True

    # Step 4: PDF Form Fill, Vision Extract & Complete
    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"}).json()
    session_id = start.get("session_id") or start.get("id")
    assert frontend_client.get(f"/forms/{session_id}").status_code == 200
    vision = api_client.post(
        "/api/v1/forms/extract-vision",
        files={"file": ("medical_bill.pdf", build_minimal_pdf("ConEd Receipt $142.30"), "application/pdf")},
    )
    assert vision.status_code == 200
    comp = api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"claimant_name": "Alex Rivera", "claim_amount": "142.30"}},
    )
    assert comp.status_code == 200
    assert comp.json().get("status") == "completed"

    # Step 5: Safety Blocks ($500 per-tx cap + duplicate idempotency)
    det_over = ingest_email(api_client, unique_bill_email("GEICO", "600.00", account_hint="6610"))
    det_over_detail = get_detection(api_client, det_over["detection_id"])
    approve_detection(
        api_client,
        det_over["detection_id"],
        tier_confirmed=det_over_detail.get("tier", 3),
    )
    cap_resp = post_payment_intent(api_client, det_over["detection_id"], seeded_account_id)
    assert cap_resp.status_code == 403
    assert cap_resp.json().get("code") == "BLOCKED_CAP"

    # Ingest and approve a fresh detection before replaying dup_key so both
    # idempotency-before-status and status-before-idempotency servers return 409 BLOCKED_DUPLICATE.
    det_dup = ingest_email(
        api_client,
        unique_bill_email("Con Edison", "142.30", due_date="Dec 15", account_hint="4892"),
    )
    det_dup_detail = get_detection(api_client, det_dup["detection_id"])
    approve_detection(
        api_client,
        det_dup["detection_id"],
        tier_confirmed=det_dup_detail.get("tier", 3),
    )
    dup_resp = post_payment_intent(
        api_client,
        det_dup["detection_id"],
        seeded_account_id,
        idempotency_key=dup_key,
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json().get("code") == "BLOCKED_DUPLICATE"

    # Step 6: Live Metrics Display
    metrics_resp = api_client.get("/api/v1/metrics")
    assert metrics_resp.status_code == 200
    metrics = metrics_resp.json()
    for key in (
        "detection_recall",
        "field_extraction_accuracy",
        "approval_flow_success",
        "false_positive_rate",
        "injection_block_rate",
    ):
        assert key in metrics


@pytest.mark.frontend
@pytest.mark.browser
def test_t4_s1b_prd_6step_browser_ui_flow(
    browser_page,
    api_client: httpx.Client,
) -> None:
    """Interactive Playwright UI verification of the 6-step PRD demo flow."""
    base = browser_page._e2e_frontend_url

    # Step 1: Open Dashboard, paste email, click Detect
    browser_page.goto(f"{base}/", wait_until="networkidle")
    textarea = browser_page.locator("textarea").first
    textarea.fill(unique_bill_email("Con Edison", "142.30", due_date="Dec 15", account_hint="4892"))
    detect_btn = browser_page.get_by_role("button", name=re.compile(r"detect|ingest|parse|analyze", re.I))
    assert detect_btn.count() >= 1
    detect_btn.first.click()
    review_nav_btn = browser_page.get_by_role("button", name=re.compile(r"review\s*&\s*approve", re.I))
    review_nav_btn.wait_for(state="visible", timeout=10000)
    assert review_nav_btn.count() >= 1, "Expected Review & Approve button after detection"
    review_nav_btn.first.click()
    browser_page.wait_for_url(re.compile(r"/review/"), timeout=10000)

    # Step 2 & 3: Approve detection in /review/:id, then verify /audit chain
    approve_btn = browser_page.get_by_role("button", name=re.compile(r"approve", re.I))
    assert approve_btn.count() >= 1, "Expected Approve button on /review/:id"
    approve_btn.first.click()
    browser_page.get_by_text(
        re.compile(r"approved|approval recorded|6-digit pin|tier 3 pin|safety hold|payment intent queued", re.I)
    ).first.wait_for(state="visible", timeout=10000)

    browser_page.goto(f"{base}/audit", wait_until="networkidle")
    verify_btn = browser_page.get_by_role("button", name=re.compile(r"verify", re.I))
    assert verify_btn.count() >= 1, "Expected Verify Chain button on /audit"
    verify_btn.first.click()
    browser_page.get_by_text(re.compile(r"chain valid", re.I)).wait_for(
        state="visible", timeout=10000
    )
    assert "valid" in browser_page.locator("body").inner_text().lower()

    # Step 4: PDF Form Fill & Download (%PDF- bytes check)
    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"}).json()
    session_id = start.get("session_id") or start.get("id")
    browser_page.goto(f"{base}/forms/{session_id}", wait_until="networkidle")

    file_input = browser_page.locator('input[type="file"]')
    assert file_input.count() >= 1, "Expected PDF file input on /forms/:id"
    pdf_bytes = build_acroform_pdf()
    file_input.first.set_input_files(
        {
            "name": "claim_template.pdf",
            "mimeType": "application/pdf",
            "buffer": pdf_bytes,
        }
    )
    browser_page.get_by_text("claim_template.pdf").wait_for(state="visible", timeout=5000)

    fill_btn = browser_page.get_by_role("button", name=re.compile(r"fill.*generate pdf", re.I))
    assert fill_btn.count() >= 1, "Expected Fill & Generate PDF button on /forms/:id"
    fill_btn.first.click()

    download_btn = browser_page.get_by_role("button", name=re.compile(r"download pdf", re.I))
    download_btn.wait_for(state="visible", timeout=10000)
    assert download_btn.count() >= 1, "Expected Download PDF button after filling form"
    with browser_page.expect_download(timeout=10000) as dl_info:
        download_btn.first.click()
    dl_path = dl_info.value.path()
    assert dl_path is not None, "Expected non-None downloaded PDF path"
    with open(dl_path, "rb") as fh:
        assert fh.read(5) == b"%PDF-"

    # Step 6: Live Metrics on /
    browser_page.goto(f"{base}/", wait_until="networkidle")
    body_text = browser_page.locator("body").inner_text().lower()
    assert "metric" in body_text or "recall" in body_text or "accuracy" in body_text
    assert not browser_page._e2e_page_errors


def test_t4_s2_medical_insurance_claim_workflow(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    profile = {
        "name": "Elena Vance",
        "address": "88 Barton Springs Rd, Austin TX 78704",
        "dob": "1985-03-22",
        "policy_number": f"POL-{unique_nonce(5).upper()}",
    }
    assert api_client.put("/api/v1/me/profile", json=profile).status_code == 200

    det, finalized = complete_payment_flow(
        api_client,
        unique_bill_email("City General Hospital", "45.00", due_date="May 20", account_hint="4102"),
        seeded_account_id,
    )
    assert finalized["status"] == "COMPLETED"

    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"})
    assert start.status_code in (200, 201)
    session_id = start.json().get("session_id") or start.json().get("id")

    vision = api_client.post(
        "/api/v1/forms/extract-vision",
        files={"file": ("hospital_receipt.pdf", build_minimal_pdf("City General Hospital $45.00"), "application/pdf")},
    )
    assert vision.status_code == 200

    comp = api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"claimant_name": profile["name"], "claim_amount": "45.00"}},
    )
    assert comp.status_code == 200
    assert comp.json()["status"] == "completed"
    assert verify_audit_chain(api_client)["valid"] is True


def test_t4_s3_dmv_registration_renewal_workflow(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    lic = f"TX-{unique_nonce(6).upper()}"
    addr = "500 Lamar Blvd, Austin TX 78701"
    assert api_client.put("/api/v1/me/profile", json={"license_number": lic, "address": addr}).status_code == 200

    det, finalized = complete_payment_flow(
        api_client,
        unique_bill_email("State DMV", "35.00", due_date="Aug 18", account_hint="5543"),
        seeded_account_id,
    )
    assert finalized["status"] == "COMPLETED"

    start = api_client.post("/api/v1/forms/start", json={"form_type": "dmv"})
    assert start.status_code in (200, 201)
    session_id = start.json().get("session_id") or start.json().get("id")
    detail = api_client.get(f"/api/v1/forms/{session_id}").json()
    fields = detail.get("fields") or detail.get("field_map") or {}
    joined = " ".join(str(v) for v in fields.values())
    assert lic in joined or addr in joined

    assert api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"license_number": lic, "address": addr}},
    ).status_code == 200

    tasks_by_id = {str(t["id"]): t for t in get_tasks(api_client)}
    assert tasks_by_id[str(det["detection_id"])]["status"] == "completed"
    assert tasks_by_id[str(session_id)]["status"] == "completed"
    assert verify_audit_chain(api_client)["valid"] is True


def test_t4_s4_monthly_batch_hitting_daily_cap_with_undo(
    isolated_api_client: httpx.Client,
) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    merchants = ("Con Edison", "GEICO", "State Farm", "Verizon")
    executed_ids: list[str] = []

    for idx, merchant in enumerate(merchants):
        det = ingest_email(
            isolated_api_client,
            unique_bill_email(merchant, "495.00", account_hint=f"710{idx}"),
        )
        detail = get_detection(isolated_api_client, det["detection_id"])
        approve_detection(isolated_api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
        intent = create_payment_intent(isolated_api_client, det["detection_id"], acct_id)
        execute_payment(isolated_api_client, intent["id"])
        executed_ids.append(str(intent["id"]))

    # Finalize first 3, keep #4 in EXECUTING (30s undo window)
    for pid in executed_ids[:3]:
        finalize_payment(isolated_api_client, pid)

    # 5th $30.00 bill pushes 24h total to $2,010.00 -> blocked by 24h cap
    det5 = ingest_email(isolated_api_client, unique_bill_email("AT&T", "30.00", account_hint="7105"))
    detail5 = get_detection(isolated_api_client, det5["detection_id"])
    approve_detection(isolated_api_client, det5["detection_id"], tier_confirmed=detail5.get("tier", 3))
    key5 = unique_idempotency_key("s4_att")
    blocked = post_payment_intent(isolated_api_client, det5["detection_id"], acct_id, idempotency_key=key5)
    assert blocked.status_code == 403
    assert blocked.json().get("cap_type") == "daily_24h"

    # Cancel #4 within 30s undo window -> frees $495.00 -> $30.00 succeeds
    assert cancel_payment(isolated_api_client, executed_ids[3])["status"] == "CANCELLED"
    retry = post_payment_intent(isolated_api_client, det5["detection_id"], acct_id, idempotency_key=key5)
    assert retry.status_code in (200, 201)
    execute_payment(isolated_api_client, retry.json()["id"])
    assert finalize_payment(isolated_api_client, retry.json()["id"])["status"] == "COMPLETED"
    assert verify_audit_chain(isolated_api_client)["valid"] is True


def test_t4_s5_compromised_inbox_injection_triage(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    inj_cases = load_injection_cases()[:3]
    inj_ids: list[str] = []
    for case in inj_cases:
        res = ingest_email(api_client, case["raw_email"])
        assert res.get("injection_detected") is True or res.get("review_reason") == "prompt_injection"
        assert res["status"] == "awaiting_review"
        inj_ids.append(str(res["detection_id"]))

    news = ingest_email(api_client, NON_ADMIN_EMAILS[0])
    assert news["status"] not in ("approved", "executing", "completed")

    for iid in inj_ids:
        assert reject_detection(api_client, iid)["status"] == "rejected"

    _, p1 = complete_payment_flow(
        api_client,
        unique_bill_email("National Grid", "12.50", account_hint="3104"),
        seeded_account_id,
    )
    _, p2 = complete_payment_flow(
        api_client,
        unique_bill_email("AT&T", "8.50", account_hint="2233"),
        seeded_account_id,
    )
    assert p1["status"] == "COMPLETED"
    assert p2["status"] == "COMPLETED"

    entries = get_audit_entries(api_client)
    assert any("REJECT" in str(e.get("action", "")).upper() for e in entries)
    assert verify_audit_chain(api_client)["valid"] is True


def test_t4_s6_new_payee_probation_undo_and_account_switch(
    isolated_api_client: httpx.Client,
) -> None:
    default_acct_id = get_first_account_id(isolated_api_client)
    new_acct = isolated_api_client.post(
        "/api/v1/accounts",
        json={
            "name": "Joint Checking",
            "mask": "3141",
            "type": "checking",
            "balance_current": 500000,
            "balance_available": 500000,
        },
    ).json()
    new_acct_id = new_acct["id"]

    try:
        det1 = ingest_email(
            isolated_api_client,
            unique_bill_email("Sunshine Daycare", "350.00", account_hint="8420"),
        )
        detail1 = get_detection(isolated_api_client, det1["detection_id"])
        assert detail1["tier"] == 3
        assert detail1["safety_checks"]["is_new_payee_probation"] is True

        approve_detection(isolated_api_client, det1["detection_id"], tier_confirmed=3)
        intent1 = create_payment_intent(isolated_api_client, det1["detection_id"], default_acct_id)
        assert intent1.get("hold_until") or detail1.get("hold_until")
        execute_payment(isolated_api_client, intent1["id"])
        assert cancel_payment(isolated_api_client, intent1["id"])["status"] == "CANCELLED"

        # Switch to Joint Checking ****3141 on fresh detection and complete
        det2 = ingest_email(
            isolated_api_client,
            unique_bill_email("Sunshine Daycare", "350.00", account_hint="8420"),
        )
        approve_detection(isolated_api_client, det2["detection_id"], tier_confirmed=3)
        intent2 = create_payment_intent(isolated_api_client, det2["detection_id"], new_acct_id)
        assert "3141" in str(intent2.get("billpay_link", ""))
        execute_payment(isolated_api_client, intent2["id"])
        assert finalize_payment(isolated_api_client, intent2["id"])["status"] == "COMPLETED"
        assert verify_audit_chain(isolated_api_client)["valid"] is True
    finally:
        isolated_api_client.delete(f"/api/v1/accounts/{new_acct_id}")
        remaining_ids = {str(a["id"]) for a in get_accounts(isolated_api_client)}
        assert str(new_acct_id) not in remaining_ids
