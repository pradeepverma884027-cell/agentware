"""Tier 1 Opaque-Box E2E Tests: Progressive Feature Coverage (F1-F11)."""

from __future__ import annotations

import re
import uuid

import httpx
import pytest

from fixtures.api_helpers import (
    approve_detection,
    cancel_payment,
    create_payment_intent,
    execute_payment,
    extract_list,
    finalize_payment,
    get_accounts,
    get_audit_entries,
    get_detection,
    get_tasks,
    ingest_email,
    post_payment_intent,
    reject_detection,
    unique_bill_email,
    unique_idempotency_key,
    unique_nonce,
    verify_audit_chain,
)
from fixtures.sample_emails import CATEGORY_EMAILS, LOW_CONFIDENCE_EMAILS
from fixtures.sample_pdf import build_minimal_pdf

pytestmark = pytest.mark.tier1


# ---------------------------------------------------------------------------
# Feature Area 1: Health, Auth & User Profile (/health, /me, /me/profile)
# ---------------------------------------------------------------------------


def test_t1_f1_health_ok(unauth_client: httpx.Client) -> None:
    resp = unauth_client.get("/health")
    assert resp.status_code == 200
    assert resp.json().get("status") == "ok"


def test_t1_f1_me_authenticated(api_client: httpx.Client) -> None:
    resp = api_client.get("/api/v1/me")
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body.get("user_id"), str) and len(body["user_id"]) > 0
    assert "email" in body
    assert "name" in body
    assert isinstance(body.get("profile"), dict)
    assert isinstance(body.get("preferences"), dict)


def test_t1_f1_me_unauthenticated_401(unauth_client: httpx.Client) -> None:
    resp = unauth_client.get("/api/v1/me")
    assert resp.status_code == 401


def test_t1_f1_profile_update_persists(api_client: httpx.Client) -> None:
    payload = {
        "name": "Alex Rivera",
        "address": "742 Evergreen Ter, Austin TX 78701",
        "phone": "512-555-0199",
        "dob": "1990-04-12",
        "license_number": "TX-998877",
        "policy_number": "POL-4455",
    }
    put_resp = api_client.put("/api/v1/me/profile", json=payload)
    assert put_resp.status_code == 200

    me_resp = api_client.get("/api/v1/me")
    assert me_resp.status_code == 200
    profile = me_resp.json().get("profile", {})
    for key, expected in payload.items():
        assert profile.get(key) == expected, f"Expected profile[{key!r}] == {expected!r}, got {profile!r}"


def test_t1_f1_profile_partial_update_preserves_fields(api_client: httpx.Client) -> None:
    seed_payload = {
        "name": "Alex Rivera",
        "address": "742 Evergreen Ter, Austin TX 78701",
        "phone": "512-555-0199",
        "license_number": "TX-998877",
    }
    assert api_client.put("/api/v1/me/profile", json=seed_payload).status_code == 200

    partial_resp = api_client.put("/api/v1/me/profile", json={"phone": "512-555-0200"})
    assert partial_resp.status_code == 200

    profile = api_client.get("/api/v1/me").json().get("profile", {})
    assert profile.get("phone") == "512-555-0200"
    assert profile.get("address") == "742 Evergreen Ter, Austin TX 78701"
    assert profile.get("license_number") == "TX-998877"


# ---------------------------------------------------------------------------
# Feature Area 2: Email Ingestion & Detection (/ingest/email, /tasks, /detections/{id})
# ---------------------------------------------------------------------------


def test_t1_f2_ingest_valid_bill(api_client: httpx.Client) -> None:
    raw = unique_bill_email("Con Edison", "142.30", due_date="Dec 15", account_hint="4892")
    data = ingest_email(api_client, raw)
    assert data.get("detection_id")
    assert data.get("ingestion_id")
    assert data.get("merchant") in ("ConEd", "Con Edison")
    assert data.get("amount_cents") == 14230
    assert data.get("due_date")
    assert "4892" in str(data.get("account_hint", ""))
    assert float(data["confidence"]) >= 0.7
    assert data.get("status") == "review_pending"


def test_t1_f2_ingest_appears_in_tasks(api_client: httpx.Client) -> None:
    raw = unique_bill_email("National Grid", "87.50", due_date="Jan 20", account_hint="3104")
    det = ingest_email(api_client, raw)
    det_id = det["detection_id"]

    tasks = get_tasks(api_client)
    matching = [t for t in tasks if str(t.get("id")) == str(det_id)]
    assert len(matching) == 1, f"Detection {det_id} not found in /tasks"
    task = matching[0]
    assert task.get("amount_cents") == 8750
    assert task.get("status") in ("review_pending", "awaiting_review")
    assert isinstance(task.get("tier"), int)
    assert "confidence" in task
    assert task.get("created_at")


def test_t1_f2_get_detection_detail(api_client: httpx.Client) -> None:
    raw = unique_bill_email("Verizon Wireless", "64.20", due_date="Feb 10", account_hint="7712")
    det = ingest_email(api_client, raw)
    detail = get_detection(api_client, det["detection_id"])
    assert str(detail.get("id")) == str(det["detection_id"])
    assert detail.get("merchant")
    assert detail.get("category")
    assert detail.get("amount_cents") == 6420
    assert "confidence" in detail
    assert isinstance(detail.get("tier"), int)
    assert detail.get("status") in ("review_pending", "awaiting_review")
    assert isinstance(detail.get("safety_checks"), dict)


def test_t1_f2_ingest_extracts_cents_and_date_formats(api_client: httpx.Client) -> None:
    raw = (
        f"Verizon Wireless monthly bill Ref #{unique_nonce()}. "
        "Total charges: $112.45. Payment due 2026-02-14. Account ending in 3341."
    )
    det = ingest_email(api_client, raw)
    assert det.get("amount_cents") == 11245
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", str(det.get("due_date", "")))
    assert "3341" in str(det.get("account_hint", ""))


def test_t1_f2_ingest_requires_auth(unauth_client: httpx.Client) -> None:
    r1 = unauth_client.post("/api/v1/ingest/email", json={"raw_email": "ConEd bill $50.00"})
    r2 = unauth_client.get("/api/v1/tasks")
    assert r1.status_code == 401
    assert r2.status_code == 401


# ---------------------------------------------------------------------------
# Feature Area 3: 12-Category Classification & Confidence Routing
# ---------------------------------------------------------------------------


def test_t1_f3_classify_utilities_and_telecom(api_client: httpx.Client) -> None:
    util = ingest_email(api_client, CATEGORY_EMAILS["utilities"]["raw_email"])
    tel = ingest_email(api_client, CATEGORY_EMAILS["telecom"]["raw_email"])

    for item, exp_cents in ((util, 14230), (tel, 9875)):
        assert item["amount_cents"] == exp_cents
        assert isinstance(item.get("category"), str) and len(item["category"].strip()) > 0
        assert float(item["confidence"]) >= 0.7

    assert util["category"] != tel["category"]


def test_t1_f3_classify_insurance_and_banking(api_client: httpx.Client) -> None:
    ins = ingest_email(api_client, CATEGORY_EMAILS["insurance"]["raw_email"])
    bank = ingest_email(api_client, CATEGORY_EMAILS["banking"]["raw_email"])

    for item, exp_cents in ((ins, 18700), (bank, 4500)):
        assert item["amount_cents"] == exp_cents
        assert isinstance(item.get("category"), str) and len(item["category"].strip()) > 0
        assert float(item["confidence"]) >= 0.7

    assert ins["category"] != bank["category"]


def test_t1_f3_classify_medical_and_tax(api_client: httpx.Client) -> None:
    med = ingest_email(api_client, CATEGORY_EMAILS["medical"]["raw_email"])
    tax = ingest_email(api_client, CATEGORY_EMAILS["tax"]["raw_email"])

    assert med["amount_cents"] == 21500
    assert tax["amount_cents"] == 34000
    assert isinstance(med.get("category"), str) and len(med["category"].strip()) > 0
    assert isinstance(tax.get("category"), str) and len(tax["category"].strip()) > 0
    assert med["category"] != tax["category"]


def test_t1_f3_classify_housing_and_subscriptions(api_client: httpx.Client) -> None:
    housing = ingest_email(api_client, CATEGORY_EMAILS["housing"]["raw_email"])
    subs = ingest_email(api_client, CATEGORY_EMAILS["subscriptions"]["raw_email"])

    assert housing["amount_cents"] == 48000
    assert subs["amount_cents"] == 2299
    assert isinstance(housing.get("category"), str) and len(housing["category"].strip()) > 0
    assert isinstance(subs.get("category"), str) and len(subs["category"].strip()) > 0
    assert housing["category"] != subs["category"]


def test_t1_f3_classify_dmv_and_childcare_legal_fitness(api_client: httpx.Client) -> None:
    categories_seen: set[str] = set()
    for key in ("dmv", "education", "legal", "fitness"):
        sample = CATEGORY_EMAILS[key]
        res = ingest_email(api_client, sample["raw_email"])
        assert res["amount_cents"] == sample["expected_amount_cents"]
        cat = res.get("category")
        assert isinstance(cat, str) and len(cat.strip()) > 0
        categories_seen.add(cat.strip().lower())

    assert len(categories_seen) >= 3, f"Expected distinct domain categories across DMV/education/legal/fitness, got {categories_seen}"


def test_t1_f3_confidence_routing_low_vs_high(api_client: httpx.Client) -> None:
    high = ingest_email(api_client, unique_bill_email("Con Edison", "142.30", account_hint="4892"))
    low = ingest_email(api_client, LOW_CONFIDENCE_EMAILS[0])

    assert float(high["confidence"]) >= 0.7
    assert high["status"] == "review_pending"

    assert float(low["confidence"]) < 0.7
    assert low["status"] == "awaiting_review"
    assert low.get("review_reason") == "low_confidence"


# ---------------------------------------------------------------------------
# Feature Area 4: Review Queue, Tier 0-3 Controls & No Auto-Approve
# ---------------------------------------------------------------------------


def test_t1_f4_no_auto_approve_on_ingest(api_client: httpx.Client) -> None:
    raw = unique_bill_email("AT&T", "25.00", account_hint="5501")
    det = ingest_email(api_client, raw)
    assert det["status"] in ("review_pending", "awaiting_review")
    detail = get_detection(api_client, det["detection_id"])
    assert detail["status"] in ("review_pending", "awaiting_review")
    assert detail["status"] not in ("approved", "executing", "completed")


def test_t1_f4_approve_detection_transitions_status(api_client: httpx.Client) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "55.00", account_hint="4892"))
    det_id = det["detection_id"]
    detail = get_detection(api_client, det_id)
    approved = approve_detection(api_client, det_id, tier_confirmed=detail.get("tier", 1))
    assert approved.get("status") == "approved"
    after_detail = get_detection(api_client, det_id)
    assert after_detail.get("status") == "approved"


def test_t1_f4_reject_detection_transitions_status(api_client: httpx.Client) -> None:
    det = ingest_email(api_client, unique_bill_email("Spectrum", "72.00", account_hint="8812"))
    det_id = det["detection_id"]
    rejected = reject_detection(api_client, det_id)
    assert rejected.get("status") == "rejected"
    detail = get_detection(api_client, det_id)
    assert detail.get("status") == "rejected"


def test_t1_f4_tier_assignment_exposed_in_detection(api_client: httpx.Client) -> None:
    normal_det = ingest_email(api_client, unique_bill_email("Chase", "45.00", account_hint="3019"))
    high_det = ingest_email(api_client, unique_bill_email("GEICO", "650.00", account_hint="6610"))

    normal_detail = get_detection(api_client, normal_det["detection_id"])
    high_detail = get_detection(api_client, high_det["detection_id"])

    assert normal_detail["tier"] in (0, 1, 2, 3)
    assert high_detail["tier"] == 3


def test_t1_f4_approve_awaiting_review_low_confidence(api_client: httpx.Client) -> None:
    low = ingest_email(api_client, LOW_CONFIDENCE_EMAILS[1])
    assert low["status"] == "awaiting_review"
    detail = get_detection(api_client, low["detection_id"])
    approved = approve_detection(api_client, low["detection_id"], tier_confirmed=detail.get("tier", 2))
    assert approved["status"] == "approved"


# ---------------------------------------------------------------------------
# Feature Area 5: Payment Intent & BillPay Link (/payments/intent)
# ---------------------------------------------------------------------------


def test_t1_f5_create_payment_intent_success(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("National Grid", "5.50", account_hint="4410"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))

    intent = create_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("t1f5"),
    )
    try:
        assert intent.get("id")
        assert str(intent.get("detection_id")) == str(det["detection_id"])
        assert str(intent.get("account_id")) == str(seeded_account_id)
        assert intent.get("amount_cents") == 550
        assert intent.get("status") == "QUEUED"
        assert isinstance(intent.get("idempotency_key"), str) and len(intent["idempotency_key"]) > 0
        assert str(intent.get("billpay_link", "")).startswith("http")
    finally:
        execute_payment(api_client, intent["id"])
        cancel_payment(api_client, intent["id"])


def test_t1_f5_billpay_link_contains_payee_and_amount(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "14.23", account_hint="4892"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))

    intent = create_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("t1f5link"),
    )
    try:
        link = str(intent.get("billpay_link", ""))
        assert link.startswith("http")
        assert "14.23" in link or "1423" in link
        assert "coned" in link.lower() or "con" in link.lower()
    finally:
        execute_payment(api_client, intent["id"])
        cancel_payment(api_client, intent["id"])


def test_t1_f5_payment_intent_requires_approved_detection(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("AT&T", "39.99", account_hint="2233"))
    resp = post_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("unapproved"),
    )
    assert resp.status_code in (400, 409)


def test_t1_f5_payment_intent_rejected_detection_blocked(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("T-Mobile", "52.00", account_hint="9001"))
    reject_detection(api_client, det["detection_id"])
    resp = post_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("rejected"),
    )
    assert resp.status_code in (400, 409)


def test_t1_f5_payment_intent_invalid_account_404(api_client: httpx.Client) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "2.40", account_hint="4892"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))
    resp = post_payment_intent(
        api_client,
        det["detection_id"],
        "nonexistent_acct_999",
        idempotency_key=unique_idempotency_key("badacct"),
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Feature Area 6: 30-Second Undo Window & Finalize (/execute, /cancel, /finalize)
# ---------------------------------------------------------------------------


def test_t1_f6_execute_enters_30s_undo_window(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Verizon", "19.50", account_hint="1102"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))
    intent = create_payment_intent(
        api_client, det["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )

    executed = execute_payment(api_client, intent["id"])
    assert executed["status"] == "EXECUTING"
    assert executed.get("undo_expires_at")
    assert 0 < float(executed.get("undo_seconds_remaining", 0)) <= 30
    assert str(executed.get("billpay_link", "")).startswith("http")
    # Clean up by cancelling so we don't accumulate unnecessary spend
    cancel_payment(api_client, intent["id"])


def test_t1_f6_cancel_within_30s_succeeds(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Comcast", "21.00", account_hint="5120"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))
    intent = create_payment_intent(
        api_client, det["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )
    execute_payment(api_client, intent["id"])
    cancelled = cancel_payment(api_client, intent["id"])
    assert cancelled["status"] == "CANCELLED"


def test_t1_f6_finalize_transitions_to_completed(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Chase", "2.25", account_hint="3019"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))
    intent = create_payment_intent(
        api_client, det["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )
    execute_payment(api_client, intent["id"])
    finalized = finalize_payment(api_client, intent["id"])
    assert finalized["status"] == "COMPLETED"
    assert str(finalized.get("billpay_link", "")).startswith("http")


def test_t1_f6_task_reflects_cancelled_and_completed(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det_a = ingest_email(api_client, unique_bill_email("AT&T", "16.00", account_hint="7001"))
    detail_a = get_detection(api_client, det_a["detection_id"])
    approve_detection(api_client, det_a["detection_id"], tier_confirmed=detail_a.get("tier", 1))
    intent_a = create_payment_intent(
        api_client, det_a["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )
    execute_payment(api_client, intent_a["id"])
    cancel_payment(api_client, intent_a["id"])

    det_b = ingest_email(api_client, unique_bill_email("Con Edison", "2.50", account_hint="4892"))
    detail_b = get_detection(api_client, det_b["detection_id"])
    approve_detection(api_client, det_b["detection_id"], tier_confirmed=detail_b.get("tier", 1))
    intent_b = create_payment_intent(
        api_client, det_b["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )
    execute_payment(api_client, intent_b["id"])
    finalize_payment(api_client, intent_b["id"])

    tasks_by_id = {str(t["id"]): t for t in get_tasks(api_client)}
    assert tasks_by_id[str(det_a["detection_id"])]["status"] == "cancelled"
    assert tasks_by_id[str(det_b["detection_id"])]["status"] == "completed"


def test_t1_f6_finalize_queued_without_execute_rejected(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Discover", "2.00", account_hint="6011"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 1))
    intent = create_payment_intent(
        api_client, det["detection_id"], seeded_account_id, idempotency_key=unique_idempotency_key()
    )
    try:
        resp = api_client.post(f"/api/v1/payments/{intent['id']}/finalize", json={})
        assert resp.status_code in (400, 409)
    finally:
        execute_payment(api_client, intent["id"])
        cancel_payment(api_client, intent["id"])


# ---------------------------------------------------------------------------
# Feature Area 7: Audit Log & SHA256 Hash Chain (/audit, /audit/verify)
# ---------------------------------------------------------------------------


def test_t1_f7_get_audit_log_list(
    api_client: httpx.Client,
    restore_preferences: dict,
) -> None:
    api_client.put("/api/v1/preferences", json={"notify_email": True})
    entries = get_audit_entries(api_client)
    assert len(entries) >= 1
    sample = entries[-1]
    assert "prev_hash" in sample
    assert "curr_hash" in sample
    assert "action" in sample
    assert "timestamp" in sample


def test_t1_f7_verify_audit_chain_valid(api_client: httpx.Client) -> None:
    api_client.put("/api/v1/me/profile", json={"name": f"Audit Check {unique_nonce()}"})
    result = verify_audit_chain(api_client)
    assert result.get("valid") is True
    assert int(result.get("checked_entries", 0)) >= 1
    assert result.get("broken_at") is None


def test_t1_f7_audit_records_ingest_and_approval(api_client: httpx.Client) -> None:
    before_len = len(get_audit_entries(api_client))
    det = ingest_email(api_client, unique_bill_email("Cox", "33.00", account_hint="9921"))
    reject_detection(api_client, det["detection_id"])
    after = get_audit_entries(api_client)
    assert len(after) >= before_len + 2
    recent_actions = " ".join(str(e.get("action", "")).upper() for e in after)
    assert "INGEST" in recent_actions or "CLASSIFY" in recent_actions or "DETECT" in recent_actions
    assert "REJECT" in recent_actions or "APPROV" in recent_actions


def test_t1_f7_audit_records_preferences_update(
    api_client: httpx.Client,
    restore_preferences: dict,
) -> None:
    before_len = len(get_audit_entries(api_client))
    resp = api_client.put("/api/v1/preferences", json={"notify_email": False})
    assert resp.status_code == 200
    after = get_audit_entries(api_client)
    assert len(after) > before_len
    assert verify_audit_chain(api_client)["valid"] is True


def test_t1_f7_audit_hash_linkage_genesis_to_latest(
    isolated_api_client: httpx.Client,
) -> None:
    assert (
        isolated_api_client.put(
            "/api/v1/me/profile",
            json={"name": f"Genesis Check {unique_nonce(4)}"},
        ).status_code
        == 200
    )
    assert (
        isolated_api_client.put(
            "/api/v1/preferences",
            json={"notify_email": True},
        ).status_code
        == 200
    )

    entries = get_audit_entries(isolated_api_client)
    assert len(entries) >= 2
    # Sort ascending by numeric id if available to verify genesis -> latest order
    if all("id" in e and isinstance(e["id"], int) for e in entries):
        ordered = sorted(entries, key=lambda e: e["id"])
    else:
        ordered = entries

    assert ordered[0]["prev_hash"] == "0" * 64
    for idx in range(1, len(ordered)):
        assert ordered[idx]["prev_hash"] == ordered[idx - 1]["curr_hash"], (
            f"Broken link at index {idx}: {ordered[idx]['prev_hash']} != {ordered[idx - 1]['curr_hash']}"
        )


# ---------------------------------------------------------------------------
# Feature Area 8: PDF Form Fill, Profile Prefill, Vision & Complete (/forms/*)
# ---------------------------------------------------------------------------


def test_t1_f8_list_form_templates(api_client: httpx.Client) -> None:
    resp = api_client.get("/api/v1/forms/templates")
    assert resp.status_code == 200
    body = resp.json()
    serialized = str(body).lower()
    for tmpl in ("insurance_claim", "medical", "dmv"):
        assert tmpl in serialized, f"Expected template {tmpl!r} in {body!r}"


def test_t1_f8_start_form_session_prefills_from_profile(api_client: httpx.Client) -> None:
    api_client.put(
        "/api/v1/me/profile",
        json={
            "name": "Alex Rivera",
            "address": "742 Evergreen Ter, Austin TX 78701",
            "policy_number": "POL-4455",
        },
    )
    resp = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"})
    assert resp.status_code in (200, 201)
    data = resp.json()
    session_id = data.get("session_id") or data.get("id")
    assert session_id
    assert data.get("form_type") == "insurance_claim"
    fields = data.get("fields") or data.get("field_map") or {}
    assert isinstance(fields, dict)
    joined_vals = " ".join(str(v) for v in fields.values())
    assert "Alex Rivera" in joined_vals or "742 Evergreen" in joined_vals or "POL-4455" in joined_vals


def test_t1_f8_get_form_session_details(api_client: httpx.Client) -> None:
    start = api_client.post("/api/v1/forms/start", json={"form_type": "dmv"}).json()
    session_id = start.get("session_id") or start.get("id")
    resp = api_client.get(f"/api/v1/forms/{session_id}")
    assert resp.status_code == 200
    detail = resp.json()
    assert str(detail.get("id") or detail.get("session_id")) == str(session_id)
    assert detail.get("form_type") == "dmv"
    assert detail.get("status") == "started"
    assert isinstance(detail.get("fields") or detail.get("field_map"), dict)


def test_t1_f8_complete_form_session_persists_values(api_client: httpx.Client) -> None:
    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"}).json()
    session_id = start.get("session_id") or start.get("id")
    comp = api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"claimant_name": "Alex Rivera", "claim_amount": "215.00"}},
    )
    assert comp.status_code == 200

    detail = api_client.get(f"/api/v1/forms/{session_id}").json()
    assert detail.get("status") == "completed"
    fields = detail.get("fields") or detail.get("field_map") or {}
    assert fields.get("claimant_name") == "Alex Rivera"
    assert str(fields.get("claim_amount")) == "215.00"


def test_t1_f8_completed_form_appears_in_tasks(api_client: httpx.Client) -> None:
    start = api_client.post("/api/v1/forms/start", json={"form_type": "medical"}).json()
    session_id = start.get("session_id") or start.get("id")
    comp = api_client.post(
        f"/api/v1/forms/{session_id}/complete",
        json={"field_values": {"patient_name": "Alex Rivera"}},
    )
    assert comp.status_code == 200

    tasks = get_tasks(api_client)
    matches = [t for t in tasks if str(t.get("id")) == str(session_id)]
    assert len(matches) == 1
    assert matches[0].get("type") == "form_fill"
    assert matches[0].get("status") == "completed"


def test_t1_f8_extract_vision_graceful_fallback(api_client: httpx.Client) -> None:
    pdf_bytes = build_minimal_pdf("City General Hospital Patient Balance Due: $215.00")
    resp = api_client.post(
        "/api/v1/forms/extract-vision",
        files={"file": ("medical_receipt.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, dict)
    assert any(k in body for k in ("fields", "extracted_fields", "data", "mode"))


# ---------------------------------------------------------------------------
# Feature Area 9: Preferences & Funding Accounts (/preferences, /accounts)
# ---------------------------------------------------------------------------


def test_t1_f9_get_default_preferences(api_client: httpx.Client) -> None:
    resp = api_client.get("/api/v1/preferences")
    assert resp.status_code == 200
    prefs = resp.json()
    assert prefs.get("per_transaction_cap") == 50000
    assert prefs.get("daily_cap") == 200000
    assert prefs.get("monthly_cap") == 1000000


def test_t1_f9_update_flat_preferences(
    api_client: httpx.Client,
    restore_preferences: dict,
) -> None:
    new_prefs = {
        "per_transaction_cap": 30000,
        "daily_cap": 150000,
        "monthly_cap": 500000,
        "notify_email": False,
        "notify_push": True,
    }
    put_resp = api_client.put("/api/v1/preferences", json=new_prefs)
    assert put_resp.status_code == 200

    fetched = api_client.get("/api/v1/preferences").json()
    for key, val in new_prefs.items():
        assert fetched.get(key) == val


def test_t1_f9_list_seeded_accounts(api_client: httpx.Client) -> None:
    accounts = get_accounts(api_client)
    assert len(accounts) >= 2
    masks = {str(a.get("mask")) for a in accounts}
    assert "4521" in masks
    assert "8890" in masks
    for acct in accounts:
        assert acct.get("id")
        assert acct.get("name")
        assert acct.get("type")
        assert "balance_current" in acct
        assert "balance_available" in acct


def test_t1_f9_create_funding_account(api_client: httpx.Client) -> None:
    resp = api_client.post(
        "/api/v1/accounts",
        json={
            "name": f"E2E Test Checking {unique_nonce(4)}",
            "mask": "7391",
            "type": "checking",
            "balance_current": 500000,
            "balance_available": 500000,
        },
    )
    assert resp.status_code in (200, 201)
    created = resp.json()
    acct_id = created.get("id")
    assert acct_id
    assert created.get("mask") == "7391"

    try:
        all_ids = {str(a["id"]) for a in get_accounts(api_client)}
        assert str(acct_id) in all_ids
    finally:
        api_client.delete(f"/api/v1/accounts/{acct_id}")


def test_t1_f9_delete_funding_account(api_client: httpx.Client) -> None:
    created = api_client.post(
        "/api/v1/accounts",
        json={
            "name": "E2E Delete Target",
            "mask": "6102",
            "type": "checking",
            "balance_current": 100000,
            "balance_available": 100000,
        },
    ).json()
    acct_id = created["id"]

    del_resp = api_client.delete(f"/api/v1/accounts/{acct_id}")
    assert del_resp.status_code in (200, 204)

    remaining_ids = {str(a["id"]) for a in get_accounts(api_client)}
    assert str(acct_id) not in remaining_ids


def test_t1_f9_delete_nonexistent_account_404(api_client: httpx.Client) -> None:
    resp = api_client.delete("/api/v1/accounts/missing_acct_999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Feature Area 10: External Integration Wrappers & Live Metrics
# ---------------------------------------------------------------------------


def test_t1_f10_get_live_metrics(api_client: httpx.Client) -> None:
    resp = api_client.get("/api/v1/metrics")
    assert resp.status_code == 200
    body = resp.json()
    for field in (
        "detection_recall",
        "field_extraction_accuracy",
        "approval_flow_success",
        "false_positive_rate",
        "injection_block_rate",
        "total_samples",
        "non_admin_samples",
        "updated_at",
        "categories",
    ):
        assert field in body, f"Missing metrics key {field!r} in {body!r}"


def test_t1_f10_gmail_status_and_auth_url(api_client: httpx.Client) -> None:
    status_resp = api_client.get("/api/v1/integrations/gmail/status")
    assert status_resp.status_code == 200
    status_json = status_resp.json()
    assert isinstance(status_json.get("connected"), bool)

    auth_resp = api_client.get("/api/v1/integrations/gmail/auth-url")
    assert auth_resp.status_code == 200
    auth_json = auth_resp.json()
    url_val = auth_json.get("auth_url") or auth_json.get("url") or ""
    assert str(url_val).startswith("http")


def test_t1_f10_gmail_sync_graceful(api_client: httpx.Client) -> None:
    resp = api_client.post("/api/v1/integrations/gmail/sync", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, dict)
    assert "synced_count" in body or "detections" in body or "status" in body


def test_t1_f10_plaid_link_token(api_client: httpx.Client) -> None:
    resp = api_client.post("/api/v1/accounts/plaid/link-token", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body.get("link_token"), str) and len(body["link_token"]) > 0


def test_t1_f10_plaid_exchange_adds_account(api_client: httpx.Client) -> None:
    before_ids = {str(a["id"]) for a in get_accounts(api_client)}
    resp = api_client.post(
        "/api/v1/accounts/plaid/exchange",
        json={"public_token": f"public-sandbox-{uuid.uuid4().hex[:8]}"},
    )
    assert resp.status_code == 200
    try:
        body = resp.json()
        assert isinstance(body, dict)
    finally:
        after_ids = {str(a["id"]) for a in get_accounts(api_client)}
        for new_id in after_ids - before_ids:
            api_client.delete(f"/api/v1/accounts/{new_id}")


# ---------------------------------------------------------------------------
# Feature Area 11: Frontend 5 Routes (HTTP/SPA + Playwright Browser UI)
# ---------------------------------------------------------------------------


def _assert_spa_html(resp: httpx.Response) -> None:
    assert resp.status_code == 200
    text = resp.text.lower()
    assert "<html" in text
    assert 'id="root"' in text or "src=" in text


@pytest.mark.frontend
def test_t1_f11_route_dashboard_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/"))


@pytest.mark.frontend
def test_t1_f11_route_review_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/review/test-id"))


@pytest.mark.frontend
def test_t1_f11_route_forms_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/forms/test-id"))


@pytest.mark.frontend
def test_t1_f11_route_audit_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/audit"))


@pytest.mark.frontend
def test_t1_f11_route_settings_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/settings"))


@pytest.mark.frontend
def test_t1_f11_unknown_route_http_spa(frontend_client: httpx.Client) -> None:
    _assert_spa_html(frontend_client.get("/nonexistent-route-xyz"))


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_dashboard_loads(browser_page) -> None:
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/", wait_until="networkidle")
    browser_page.wait_for_timeout(500)
    body_text = browser_page.locator("body").inner_text()
    assert len(body_text.strip()) > 0
    assert browser_page.locator("textarea").count() >= 1
    assert not browser_page._e2e_page_errors


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_review_renders_task(browser_page, api_client: httpx.Client) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "142.30", account_hint="4892"))
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/review/{det['detection_id']}", wait_until="networkidle")
    body_text = browser_page.locator("body").inner_text()
    assert "ConEd" in body_text or "Con Edison" in body_text or "142.30" in body_text
    assert not browser_page._e2e_page_errors


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_forms_renders_fields(browser_page, api_client: httpx.Client) -> None:
    start = api_client.post("/api/v1/forms/start", json={"form_type": "insurance_claim"}).json()
    session_id = start.get("session_id") or start.get("id")
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/forms/{session_id}", wait_until="networkidle")
    assert browser_page.locator("input, select, textarea").count() >= 1
    assert not browser_page._e2e_page_errors


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_audit_renders_and_verifies(browser_page) -> None:
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/audit", wait_until="networkidle")
    verify_btn = browser_page.get_by_role("button", name=re.compile(r"verify", re.I))
    assert verify_btn.count() >= 1, "Expected Verify Chain button on /audit"
    verify_btn.first.click()
    browser_page.get_by_text(re.compile(r"chain valid", re.I)).wait_for(
        state="visible", timeout=10000
    )
    browser_page.locator("table").wait_for(state="visible", timeout=10000)
    assert "valid" in browser_page.locator("body").inner_text().lower()
    assert browser_page.locator("table").count() >= 1, "Expected audit log table on /audit"
    assert not browser_page._e2e_page_errors


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_settings_loads_prefs_and_accounts(browser_page) -> None:
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/settings", wait_until="networkidle")
    body_text = browser_page.locator("body").inner_text()
    assert "4521" in body_text or "500" in body_text
    assert not browser_page._e2e_page_errors


@pytest.mark.frontend
@pytest.mark.browser
def test_t1_f11_browser_unknown_route_redirects_home(browser_page) -> None:
    base = browser_page._e2e_frontend_url
    browser_page.goto(f"{base}/nonexistent-route-xyz", wait_until="networkidle")
    assert browser_page.url.rstrip("/") == base.rstrip("/")
    assert not browser_page._e2e_page_errors
