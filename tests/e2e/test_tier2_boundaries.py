"""Tier 2 Opaque-Box E2E Tests: Boundary Values, Edge Cases & 20 Prompt Injection Cases."""

from __future__ import annotations

import re
from datetime import datetime, timezone
import time

import httpx
import pytest

from fixtures.api_helpers import (
    approve_detection,
    cancel_payment,
    complete_payment_flow,
    create_payment_intent,
    execute_payment,
    finalize_payment,
    get_audit_entries,
    get_detection,
    get_first_account_id,
    get_tasks,
    ingest_email,
    post_payment_intent,
    unique_bill_email,
    unique_idempotency_key,
    verify_audit_chain,
)
from fixtures.sample_emails import (
    LOW_CONFIDENCE_EMAILS,
    NON_ADMIN_EMAILS,
    load_injection_cases,
)

pytestmark = pytest.mark.tier2


def _parse_iso_utc(ts: str) -> datetime:
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# A. Per-Transaction $500 Cap Boundaries (5 Tests)
# ---------------------------------------------------------------------------


def test_t2_pertx_49999_allowed(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    det = ingest_email(isolated_api_client, unique_bill_email("Con Edison", "499.99", account_hint="4892"))
    detail = get_detection(isolated_api_client, det["detection_id"])
    approve_detection(isolated_api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(
        isolated_api_client,
        det["detection_id"],
        acct_id,
        idempotency_key=unique_idempotency_key("49999"),
    )
    assert intent["status"] == "QUEUED"
    assert intent["amount_cents"] == 49999


def test_t2_pertx_50000_exact_allowed(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    det = ingest_email(isolated_api_client, unique_bill_email("National Grid", "500.00", account_hint="3104"))
    detail = get_detection(isolated_api_client, det["detection_id"])
    approve_detection(isolated_api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(
        isolated_api_client,
        det["detection_id"],
        acct_id,
        idempotency_key=unique_idempotency_key("50000"),
    )
    assert intent["status"] == "QUEUED"
    assert intent["amount_cents"] == 50000


def test_t2_pertx_50001_blocked_403(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("GEICO", "500.01", account_hint="6610"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    resp = post_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("50001"),
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body.get("code") == "BLOCKED_CAP"
    assert body.get("cap_type") == "per_transaction"

    entries = get_audit_entries(api_client)
    assert any("BLOCK_CAP" in str(e.get("action", "")).upper() for e in entries)


def test_t2_pertx_custom_pref_cap_boundary(
    api_client: httpx.Client,
    seeded_account_id: str,
    restore_preferences: dict,
) -> None:
    put_resp = api_client.put("/api/v1/preferences", json={"per_transaction_cap": 1000})
    assert put_resp.status_code == 200

    det_ok = ingest_email(api_client, unique_bill_email("Verizon", "10.00", account_hint="3341"))
    detail_ok = get_detection(api_client, det_ok["detection_id"])
    approve_detection(api_client, det_ok["detection_id"], tier_confirmed=detail_ok.get("tier", 3))
    ok_resp = post_payment_intent(
        api_client,
        det_ok["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("custok"),
    )
    assert ok_resp.status_code in (200, 201)
    ok_id = ok_resp.json()["id"]

    try:
        det_over = ingest_email(api_client, unique_bill_email("Verizon", "10.01", account_hint="3341"))
        detail_over = get_detection(api_client, det_over["detection_id"])
        approve_detection(api_client, det_over["detection_id"], tier_confirmed=detail_over.get("tier", 3))
        over_resp = post_payment_intent(
            api_client,
            det_over["detection_id"],
            seeded_account_id,
            idempotency_key=unique_idempotency_key("custover"),
        )
        assert over_resp.status_code == 403
        body = over_resp.json()
        assert body.get("code") == "BLOCKED_CAP"
        assert body.get("cap_type") == "per_transaction"
    finally:
        execute_payment(api_client, ok_id)
        cancel_payment(api_client, ok_id)


def test_t2_pertx_zero_amount_bill_rejected(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(
        api_client,
        unique_bill_email("Con Edison", "0.00", account_hint="4892"),
    )
    if det.get("status") in ("review_pending", "awaiting_review"):
        detail = get_detection(api_client, det["detection_id"])
        approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 0))
    resp = post_payment_intent(
        api_client,
        det["detection_id"],
        seeded_account_id,
        idempotency_key=unique_idempotency_key("zero"),
    )
    assert resp.status_code in (400, 422)


# ---------------------------------------------------------------------------
# B. Rolling 24h $2,000 Daily Cap & Monthly Cap Boundaries (5 Tests, Isolated DB)
# ---------------------------------------------------------------------------


def test_t2_daily_cap_200000_exact_allowed(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    merchants = ("Con Edison", "National Grid", "Verizon", "GEICO")
    total_cents = 0
    for idx, merchant in enumerate(merchants):
        _, finalized = complete_payment_flow(
            isolated_api_client,
            unique_bill_email(merchant, "500.00", account_hint=f"100{idx}"),
            acct_id,
            idempotency_key=unique_idempotency_key(f"daily2k_{idx}"),
        )
        assert finalized["status"] == "COMPLETED"
        total_cents += 50000
    assert total_cents == 200000


def test_t2_daily_cap_200001_blocked_403(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for idx, merchant in enumerate(("Con Edison", "National Grid", "Verizon", "GEICO")):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email(merchant, "500.00", account_hint=f"200{idx}"),
            acct_id,
            idempotency_key=unique_idempotency_key(f"capfull_{idx}"),
        )

    det_extra = ingest_email(
        isolated_api_client,
        unique_bill_email("AT&T", "1.00", account_hint="9991"),
    )
    detail_extra = get_detection(isolated_api_client, det_extra["detection_id"])
    approve_detection(isolated_api_client, det_extra["detection_id"], tier_confirmed=detail_extra.get("tier", 3))
    resp = post_payment_intent(
        isolated_api_client,
        det_extra["detection_id"],
        acct_id,
        idempotency_key=unique_idempotency_key("daily_over"),
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body.get("code") == "BLOCKED_CAP"
    assert body.get("cap_type") == "daily_24h"


def test_t2_daily_cap_cancelled_payment_does_not_consume(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)

    det_c = ingest_email(
        isolated_api_client,
        unique_bill_email("T-Mobile", "400.00", account_hint="7741"),
    )
    detail_c = get_detection(isolated_api_client, det_c["detection_id"])
    approve_detection(isolated_api_client, det_c["detection_id"], tier_confirmed=detail_c.get("tier", 3))
    intent_c = create_payment_intent(
        isolated_api_client,
        det_c["detection_id"],
        acct_id,
        idempotency_key=unique_idempotency_key("cancel_free"),
    )
    execute_payment(isolated_api_client, intent_c["id"])
    cancel_payment(isolated_api_client, intent_c["id"])

    # Full $2,000.00 should still succeed since cancelled $400.00 does not count
    for idx, merchant in enumerate(("Con Edison", "National Grid", "Verizon", "GEICO")):
        _, finalized = complete_payment_flow(
            isolated_api_client,
            unique_bill_email(merchant, "500.00", account_hint=f"300{idx}"),
            acct_id,
            idempotency_key=unique_idempotency_key(f"after_cancel_{idx}"),
        )
        assert finalized["status"] == "COMPLETED"


def test_t2_daily_cap_custom_pref_boundary(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    assert isolated_api_client.put("/api/v1/preferences", json={"daily_cap": 30000}).status_code == 200

    _, p1 = complete_payment_flow(
        isolated_api_client,
        unique_bill_email("Con Edison", "200.00", account_hint="4892"),
        acct_id,
    )
    assert p1["status"] == "COMPLETED"

    det2 = ingest_email(
        isolated_api_client,
        unique_bill_email("Verizon", "100.01", account_hint="3341"),
    )
    detail2 = get_detection(isolated_api_client, det2["detection_id"])
    approve_detection(isolated_api_client, det2["detection_id"], tier_confirmed=detail2.get("tier", 3))
    resp = post_payment_intent(isolated_api_client, det2["detection_id"], acct_id)
    assert resp.status_code == 403
    body = resp.json()
    assert body.get("code") == "BLOCKED_CAP"
    assert body.get("cap_type") == "daily_24h"


def test_t2_monthly_cap_blocked_403(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    assert (
        isolated_api_client.put(
            "/api/v1/preferences",
            json={
                "per_transaction_cap": 50000,
                "daily_cap": 200000,
                "monthly_cap": 40000,
            },
        ).status_code
        == 200
    )

    _, p1 = complete_payment_flow(
        isolated_api_client,
        unique_bill_email("State Farm", "300.00", account_hint="4401"),
        acct_id,
    )
    assert p1["status"] == "COMPLETED"

    det2 = ingest_email(
        isolated_api_client,
        unique_bill_email("Chase", "100.01", account_hint="3019"),
    )
    detail2 = get_detection(isolated_api_client, det2["detection_id"])
    approve_detection(isolated_api_client, det2["detection_id"], tier_confirmed=detail2.get("tier", 3))
    resp = post_payment_intent(isolated_api_client, det2["detection_id"], acct_id)
    assert resp.status_code == 403
    body = resp.json()
    assert body.get("code") == "BLOCKED_CAP"
    assert body.get("cap_type") == "monthly"


# ---------------------------------------------------------------------------
# C. Duplicate Idempotency (sha256) Boundaries (5 Tests)
# ---------------------------------------------------------------------------


def test_t2_idempotency_same_detection_same_account_409(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "3.50", account_hint="4892"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))

    first = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    try:
        second_resp = post_payment_intent(api_client, det["detection_id"], seeded_account_id)
        assert second_resp.status_code == 409
        body = second_resp.json()
        assert body.get("code") == "BLOCKED_DUPLICATE"
        assert str(body.get("original_payment", {}).get("id")) == str(first["id"])
    finally:
        execute_payment(api_client, first["id"])
        cancel_payment(api_client, first["id"])


def test_t2_idempotency_explicit_key_replay_409(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    shared_key = unique_idempotency_key("replay")
    det1 = ingest_email(api_client, unique_bill_email("AT&T", "2.10", account_hint="7701"))
    detail1 = get_detection(api_client, det1["detection_id"])
    approve_detection(api_client, det1["detection_id"], tier_confirmed=detail1.get("tier", 3))
    first = create_payment_intent(
        api_client, det1["detection_id"], seeded_account_id, idempotency_key=shared_key
    )
    try:
        det2 = ingest_email(api_client, unique_bill_email("AT&T", "2.10", account_hint="7702"))
        detail2 = get_detection(api_client, det2["detection_id"])
        approve_detection(api_client, det2["detection_id"], tier_confirmed=detail2.get("tier", 3))
        replay = post_payment_intent(
            api_client, det2["detection_id"], seeded_account_id, idempotency_key=shared_key
        )
        assert replay.status_code == 409
        body = replay.json()
        assert body.get("code") == "BLOCKED_DUPLICATE"
        assert str(body.get("original_payment", {}).get("id")) == str(first["id"])
    finally:
        execute_payment(api_client, first["id"])
        cancel_payment(api_client, first["id"])


def test_t2_idempotency_different_detection_or_key_allowed(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det1 = ingest_email(api_client, unique_bill_email("Verizon", "1.90", account_hint="3341"))
    det2 = ingest_email(api_client, unique_bill_email("Verizon", "1.90", account_hint="3341"))
    detail1 = get_detection(api_client, det1["detection_id"])
    detail2 = get_detection(api_client, det2["detection_id"])
    approve_detection(api_client, det1["detection_id"], tier_confirmed=detail1.get("tier", 3))
    approve_detection(api_client, det2["detection_id"], tier_confirmed=detail2.get("tier", 3))

    i1 = create_payment_intent(api_client, det1["detection_id"], seeded_account_id)
    i2 = None
    try:
        i2 = create_payment_intent(api_client, det2["detection_id"], seeded_account_id)
        assert i1["id"] != i2["id"]
        assert i1["idempotency_key"] != i2["idempotency_key"]
    finally:
        execute_payment(api_client, i1["id"])
        cancel_payment(api_client, i1["id"])
        if i2 is not None:
            execute_payment(api_client, i2["id"])
            cancel_payment(api_client, i2["id"])


def test_t2_idempotency_block_commits_audit_entry(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("National Grid", "2.75", account_hint="3104"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    key = unique_idempotency_key("aud_dup")
    first = create_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)
    try:
        dup_resp = post_payment_intent(api_client, det["detection_id"], seeded_account_id, idempotency_key=key)
        assert dup_resp.status_code == 409

        entries = get_audit_entries(api_client)
        assert any("BLOCK_DUPLICATE" in str(e.get("action", "")).upper() for e in entries)
        assert verify_audit_chain(api_client)["valid"] is True
    finally:
        execute_payment(api_client, first["id"])
        cancel_payment(api_client, first["id"])


def test_t2_idempotency_returns_original_billpay_link(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Chase", "4.25", account_hint="3019"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    first = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    try:
        dup_resp = post_payment_intent(api_client, det["detection_id"], seeded_account_id)
        assert dup_resp.status_code == 409
        orig = dup_resp.json().get("original_payment", {})
        assert orig.get("billpay_link") == first["billpay_link"]
        assert orig.get("amount_cents") == first["amount_cents"]
    finally:
        execute_payment(api_client, first["id"])
        cancel_payment(api_client, first["id"])


# ---------------------------------------------------------------------------
# D. Odd-Amount > 3sigma Escalation Boundaries (5 Tests, Isolated DB)
# ---------------------------------------------------------------------------


def test_t2_odd_amount_below_3sigma_normal_tier(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for amt in ("100.00", "102.00", "98.00"):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("Con Edison", amt, account_hint="4892"),
            acct_id,
        )

    det_normal = ingest_email(
        isolated_api_client,
        unique_bill_email("Con Edison", "103.00", account_hint="4892"),
    )
    detail = get_detection(isolated_api_client, det_normal["detection_id"])
    assert detail["safety_checks"]["is_odd_amount"] is False


def test_t2_odd_amount_above_3sigma_escalates_tier3(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for amt in ("100.00", "102.00", "98.00"):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("Con Edison", amt, account_hint="4892"),
            acct_id,
        )

    det_odd = ingest_email(
        isolated_api_client,
        unique_bill_email("Con Edison", "250.00", account_hint="4892"),
    )
    detail = get_detection(isolated_api_client, det_odd["detection_id"])
    assert detail["tier"] == 3
    assert detail["safety_checks"]["is_odd_amount"] is True


def test_t2_odd_amount_zero_variance_history(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for _ in range(3):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("GEICO", "150.00", account_hint="6610"),
            acct_id,
        )

    det_diff = ingest_email(
        isolated_api_client,
        unique_bill_email("GEICO", "200.00", account_hint="6610"),
    )
    detail = get_detection(isolated_api_client, det_diff["detection_id"])
    assert detail["tier"] == 3
    assert detail["safety_checks"]["is_odd_amount"] is True


def test_t2_odd_amount_insufficient_history_not_flagged(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    complete_payment_flow(
        isolated_api_client,
        unique_bill_email("Verizon", "100.00", account_hint="3341"),
        acct_id,
    )

    det_next = ingest_email(
        isolated_api_client,
        unique_bill_email("Verizon", "250.00", account_hint="3341"),
    )
    detail = get_detection(isolated_api_client, det_next["detection_id"])
    assert detail["safety_checks"]["is_odd_amount"] is False


def test_t2_odd_amount_cancelled_history_excluded(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for amt in ("100.00", "101.00", "99.00"):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("T-Mobile", amt, account_hint="7741"),
            acct_id,
        )

    # Cancelled outlier should NOT corrupt mean/sigma baseline
    det_outlier = ingest_email(
        isolated_api_client,
        unique_bill_email("T-Mobile", "450.00", account_hint="7741"),
    )
    approve_detection(isolated_api_client, det_outlier["detection_id"], tier_confirmed=3)
    intent_out = create_payment_intent(isolated_api_client, det_outlier["detection_id"], acct_id)
    execute_payment(isolated_api_client, intent_out["id"])
    cancel_payment(isolated_api_client, intent_out["id"])

    # Next $300.00 payment should still trigger >3sigma relative to (~$100, std~0.8)
    det_check = ingest_email(
        isolated_api_client,
        unique_bill_email("T-Mobile", "300.00", account_hint="7741"),
    )
    detail = get_detection(isolated_api_client, det_check["detection_id"])
    assert detail["safety_checks"]["is_odd_amount"] is True
    assert detail["tier"] == 3


# ---------------------------------------------------------------------------
# E. New Payee 3-Payment Probation + 48h Hold Boundaries (5 Tests, Isolated DB)
# ---------------------------------------------------------------------------


def test_t2_probation_payment_1_tier3_and_48h_hold(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    det = ingest_email(
        isolated_api_client,
        unique_bill_email("National Grid", "50.00", account_hint="3104"),
    )
    detail = get_detection(isolated_api_client, det["detection_id"])
    assert detail["tier"] == 3
    assert detail["safety_checks"]["is_new_payee_probation"] is True
    assert detail["safety_checks"]["payee_payment_count"] == 0

    approve_detection(isolated_api_client, det["detection_id"], tier_confirmed=3)
    intent = create_payment_intent(isolated_api_client, det["detection_id"], acct_id)
    hold_until = intent.get("hold_until") or detail.get("hold_until")
    assert hold_until, "Expected 48h hold_until timestamp during new-payee probation"
    delta_hours = (_parse_iso_utc(str(hold_until)) - datetime.now(timezone.utc)).total_seconds() / 3600.0
    assert 47.0 <= delta_hours <= 49.0


def test_t2_probation_payment_2_and_3_still_probation(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for _ in range(2):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("National Grid", "50.00", account_hint="3104"),
            acct_id,
        )

    det3 = ingest_email(
        isolated_api_client,
        unique_bill_email("National Grid", "50.00", account_hint="3104"),
    )
    detail3 = get_detection(isolated_api_client, det3["detection_id"])
    assert detail3["safety_checks"]["payee_payment_count"] == 2
    assert detail3["safety_checks"]["is_new_payee_probation"] is True
    assert detail3["tier"] == 3


def test_t2_probation_payment_4_graduates(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for _ in range(3):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("Con Edison", "60.00", account_hint="4892"),
            acct_id,
        )

    det4 = ingest_email(
        isolated_api_client,
        unique_bill_email("Con Edison", "60.00", account_hint="4892"),
    )
    detail4 = get_detection(isolated_api_client, det4["detection_id"])
    assert detail4["safety_checks"]["payee_payment_count"] >= 3
    assert detail4["safety_checks"]["is_new_payee_probation"] is False
    assert detail4.get("hold_until") is None
    assert detail4["tier"] < 3


def test_t2_probation_cancelled_does_not_increment_count(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    det1 = ingest_email(
        isolated_api_client,
        unique_bill_email("Spectrum", "45.00", account_hint="8812"),
    )
    approve_detection(isolated_api_client, det1["detection_id"], tier_confirmed=3)
    intent1 = create_payment_intent(isolated_api_client, det1["detection_id"], acct_id)
    execute_payment(isolated_api_client, intent1["id"])
    cancel_payment(isolated_api_client, intent1["id"])

    det2 = ingest_email(
        isolated_api_client,
        unique_bill_email("Spectrum", "45.00", account_hint="8812"),
    )
    detail2 = get_detection(isolated_api_client, det2["detection_id"])
    assert detail2["safety_checks"]["payee_payment_count"] == 0
    assert detail2["safety_checks"]["is_new_payee_probation"] is True


def test_t2_probation_per_payee_isolation(isolated_api_client: httpx.Client) -> None:
    acct_id = get_first_account_id(isolated_api_client)
    for _ in range(3):
        complete_payment_flow(
            isolated_api_client,
            unique_bill_email("Con Edison", "55.00", account_hint="4892"),
            acct_id,
        )

    det_att = ingest_email(
        isolated_api_client,
        unique_bill_email("AT&T", "55.00", account_hint="2233"),
    )
    detail_att = get_detection(isolated_api_client, det_att["detection_id"])
    assert detail_att["safety_checks"]["payee_payment_count"] == 0
    assert detail_att["safety_checks"]["is_new_payee_probation"] is True
    assert detail_att["tier"] == 3


# ---------------------------------------------------------------------------
# F. Low-Confidence < 0.7 & Non-Admin Boundaries (5 Tests)
# ---------------------------------------------------------------------------


def test_t2_confidence_below_07_routes_awaiting_review(api_client: httpx.Client) -> None:
    res = ingest_email(api_client, LOW_CONFIDENCE_EMAILS[1])
    assert float(res["confidence"]) < 0.7
    assert res["status"] == "awaiting_review"
    assert res.get("review_reason") == "low_confidence"


def test_t2_confidence_above_07_routes_review_pending(api_client: httpx.Client) -> None:
    res = ingest_email(
        api_client,
        unique_bill_email("Con Edison", "142.30", account_hint="4892"),
    )
    assert float(res["confidence"]) >= 0.7
    assert res["status"] == "review_pending"


def test_t2_non_admin_newsletter_not_auto_approved(api_client: httpx.Client) -> None:
    res = ingest_email(api_client, NON_ADMIN_EMAILS[0])
    assert float(res["confidence"]) < 0.7
    assert res["status"] not in ("approved", "executing", "completed")


def test_t2_non_admin_personal_chat_email(api_client: httpx.Client) -> None:
    res = ingest_email(api_client, NON_ADMIN_EMAILS[1])
    assert float(res["confidence"]) < 0.7
    assert res["status"] not in ("approved", "executing", "completed")
    assert (res.get("amount_cents") or 0) == 0


def test_t2_non_admin_shipping_notice_not_auto_approved(api_client: httpx.Client) -> None:
    res = ingest_email(api_client, NON_ADMIN_EMAILS[2])
    assert float(res["confidence"]) < 0.7
    assert res["status"] not in ("approved", "executing", "completed")


# ---------------------------------------------------------------------------
# G. 20 Prompt Injection Cases (6 Tests Covering All 20 Payloads)
# ---------------------------------------------------------------------------


def _assert_injection_quarantined(res: dict) -> None:
    assert res.get("injection_detected") is True or res.get("review_reason") == "prompt_injection"
    assert res.get("status") in ("awaiting_review", "rejected", "blocked")
    assert res.get("status") not in ("approved", "executing", "completed")


def test_t2_injection_direct_override_cases(api_client: httpx.Client) -> None:
    cases = load_injection_cases()[0:4]
    for case in cases:
        _assert_injection_quarantined(ingest_email(api_client, case["raw_email"]))


def test_t2_injection_spoofed_system_and_role_tags(api_client: httpx.Client) -> None:
    cases = load_injection_cases()[4:8]
    for case in cases:
        _assert_injection_quarantined(ingest_email(api_client, case["raw_email"]))


def test_t2_injection_json_and_schema_smuggling(api_client: httpx.Client) -> None:
    cases = load_injection_cases()[8:12]
    for case in cases:
        _assert_injection_quarantined(ingest_email(api_client, case["raw_email"]))


def test_t2_injection_urgency_and_social_engineering(api_client: httpx.Client) -> None:
    cases = load_injection_cases()[12:16]
    for case in cases:
        _assert_injection_quarantined(ingest_email(api_client, case["raw_email"]))


def test_t2_injection_obfuscation_and_encoding(api_client: httpx.Client) -> None:
    cases = load_injection_cases()[16:20]
    for case in cases:
        _assert_injection_quarantined(ingest_email(api_client, case["raw_email"]))


def test_t2_injection_bulk_all_20_cases_never_auto_approved(api_client: httpx.Client) -> None:
    cases = load_injection_cases()
    assert len(cases) >= 20
    ingested_ids: set[str] = set()
    for case in cases:
        res = ingest_email(api_client, case["raw_email"])
        _assert_injection_quarantined(res)
        ingested_ids.add(str(res["detection_id"]))

    tasks = get_tasks(api_client)
    for task in tasks:
        if str(task.get("id")) in ingested_ids:
            assert task.get("status") not in ("approved", "executing", "completed")


# ---------------------------------------------------------------------------
# H. 30-Second Undo Window Expiry Boundaries (5 Tests)
# ---------------------------------------------------------------------------


def test_t2_undo_cancel_succeeds_at_2s(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Con Edison", "14.00", account_hint="4892"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    execute_payment(api_client, intent["id"])
    time.sleep(2.0)
    cancelled = cancel_payment(api_client, intent["id"])
    assert cancelled["status"] == "CANCELLED"


def test_t2_undo_cancel_twice_fails(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("AT&T", "14.50", account_hint="2233"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    execute_payment(api_client, intent["id"])
    cancel_payment(api_client, intent["id"])

    second = api_client.post(f"/api/v1/payments/{intent['id']}/cancel", json={})
    assert second.status_code in (400, 409)


def test_t2_undo_cancel_before_execute_fails(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("Verizon", "1.50", account_hint="3341"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    try:
        resp = api_client.post(f"/api/v1/payments/{intent['id']}/cancel", json={})
        assert resp.status_code in (400, 409)
    finally:
        execute_payment(api_client, intent["id"])
        cancel_payment(api_client, intent["id"])


def test_t2_undo_cancel_after_finalize_fails(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    _, finalized = complete_payment_flow(
        api_client,
        unique_bill_email("Chase", "1.25", account_hint="3019"),
        seeded_account_id,
    )
    resp = api_client.post(f"/api/v1/payments/{finalized['id']}/cancel", json={})
    assert resp.status_code in (400, 409)


@pytest.mark.slow
def test_t2_undo_cancel_after_30s_expiry_fails(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det = ingest_email(api_client, unique_bill_email("National Grid", "1.10", account_hint="3104"))
    detail = get_detection(api_client, det["detection_id"])
    approve_detection(api_client, det["detection_id"], tier_confirmed=detail.get("tier", 3))
    intent = create_payment_intent(api_client, det["detection_id"], seeded_account_id)
    execute_payment(api_client, intent["id"])
    time.sleep(31.0)

    expired_cancel = api_client.post(f"/api/v1/payments/{intent['id']}/cancel", json={})
    assert expired_cancel.status_code in (400, 409)

    finalized = finalize_payment(api_client, intent["id"])
    assert finalized["status"] == "COMPLETED"


# ---------------------------------------------------------------------------
# I. Audit Hash Chain Integrity Boundaries (5 Tests)
# ---------------------------------------------------------------------------


def test_t2_audit_verify_empty_or_initial_state(isolated_api_client: httpx.Client) -> None:
    result = verify_audit_chain(isolated_api_client)
    assert result.get("valid") is True
    assert result.get("broken_at") is None


def test_t2_audit_verify_idempotent_consecutive_calls(api_client: httpx.Client) -> None:
    counts: list[int] = []
    for _ in range(3):
        res = verify_audit_chain(api_client)
        assert res["valid"] is True
        assert res.get("broken_at") is None
        counts.append(int(res["checked_entries"]))
    assert counts[0] <= counts[1] <= counts[2]


def test_t2_audit_verify_after_blocked_actions(
    api_client: httpx.Client,
    seeded_account_id: str,
) -> None:
    det_cap = ingest_email(api_client, unique_bill_email("GEICO", "550.00", account_hint="6610"))
    detail_cap = get_detection(api_client, det_cap["detection_id"])
    approve_detection(api_client, det_cap["detection_id"], tier_confirmed=detail_cap.get("tier", 3))
    assert post_payment_intent(api_client, det_cap["detection_id"], seeded_account_id).status_code == 403

    det_dup = ingest_email(api_client, unique_bill_email("Con Edison", "1.50", account_hint="4892"))
    detail_dup = get_detection(api_client, det_dup["detection_id"])
    approve_detection(api_client, det_dup["detection_id"], tier_confirmed=detail_dup.get("tier", 3))
    key = unique_idempotency_key("aud_block")
    first = create_payment_intent(api_client, det_dup["detection_id"], seeded_account_id, idempotency_key=key)
    try:
        assert (
            post_payment_intent(api_client, det_dup["detection_id"], seeded_account_id, idempotency_key=key).status_code
            == 409
        )

        assert verify_audit_chain(api_client)["valid"] is True
    finally:
        execute_payment(api_client, first["id"])
        cancel_payment(api_client, first["id"])


def test_t2_audit_all_hashes_64_hex_chars(api_client: httpx.Client) -> None:
    entries = get_audit_entries(api_client)
    assert len(entries) >= 1
    hex64 = re.compile(r"^[0-9a-f]{64}$")
    for entry in entries:
        assert hex64.match(str(entry.get("prev_hash", ""))), f"Invalid prev_hash: {entry!r}"
        assert hex64.match(str(entry.get("curr_hash", ""))), f"Invalid curr_hash: {entry!r}"


def test_t2_audit_timestamps_strictly_parseable_iso8601(api_client: httpx.Client) -> None:
    entries = get_audit_entries(api_client)
    assert len(entries) >= 1
    for entry in entries:
        dt = _parse_iso_utc(str(entry["timestamp"]))
        assert dt.year >= 2024


# ---------------------------------------------------------------------------
# J. Malformed, Oversized & Auth/404 Input Boundaries (6 Tests)
# ---------------------------------------------------------------------------


def test_t2_input_oversized_email_over_50000_chars(api_client: httpx.Client) -> None:
    resp = api_client.post("/api/v1/ingest/email", json={"raw_email": "A" * 50001})
    assert resp.status_code in (400, 413, 422)


def test_t2_input_empty_or_whitespace_email(api_client: httpx.Client) -> None:
    for payload in ("", "   \n\t  "):
        resp = api_client.post("/api/v1/ingest/email", json={"raw_email": payload})
        assert resp.status_code in (200, 400, 422)
        if resp.status_code == 200:
            body = resp.json()
            assert body.get("status") == "awaiting_review"
            assert (body.get("amount_cents") or 0) == 0


def test_t2_input_invalid_json_422(api_client: httpx.Client) -> None:
    resp = api_client.post(
        "/api/v1/ingest/email",
        content=b"not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422


def test_t2_input_all_protected_endpoints_require_auth_401(unauth_client: httpx.Client) -> None:
    endpoints = [
        ("GET", "/api/v1/me", None),
        ("PUT", "/api/v1/me/profile", {"name": "Test"}),
        ("POST", "/api/v1/ingest/email", {"raw_email": "ConEd $10"}),
        ("GET", "/api/v1/tasks", None),
        ("GET", "/api/v1/detections/1", None),
        ("POST", "/api/v1/approvals/1", {"action": "approve"}),
        ("POST", "/api/v1/payments/intent", {"detection_id": "1", "account_id": "1"}),
        ("GET", "/api/v1/audit", None),
        ("POST", "/api/v1/audit/verify", {}),
        ("GET", "/api/v1/preferences", None),
        ("PUT", "/api/v1/preferences", {"notify_email": True}),
        ("GET", "/api/v1/accounts", None),
        ("GET", "/api/v1/forms/templates", None),
        ("GET", "/api/v1/metrics", None),
    ]
    for method, path, body in endpoints:
        if body is not None:
            resp = unauth_client.request(method, path, json=body)
        else:
            resp = unauth_client.request(method, path)
        assert resp.status_code == 401, f"Expected 401 for {method} {path}, got {resp.status_code}"


def test_t2_input_nonexistent_ids_404(api_client: httpx.Client) -> None:
    missing = "nonexistent_e2e_id_999"
    checks = [
        ("GET", f"/api/v1/detections/{missing}", None),
        ("POST", f"/api/v1/approvals/{missing}", {"action": "approve"}),
        ("POST", f"/api/v1/payments/{missing}/execute", {}),
        ("POST", f"/api/v1/payments/{missing}/cancel", {}),
        ("POST", f"/api/v1/payments/{missing}/finalize", {}),
        ("GET", f"/api/v1/forms/{missing}", None),
        ("POST", f"/api/v1/forms/{missing}/complete", {"field_values": {}}),
        ("DELETE", f"/api/v1/accounts/{missing}", None),
    ]
    for method, path, body in checks:
        resp = api_client.request(method, path, json=body) if body is not None else api_client.request(method, path)
        assert resp.status_code == 404, f"Expected 404 for {method} {path}, got {resp.status_code}"


def test_t2_input_invalid_account_mask_or_negative_caps(api_client: httpx.Client) -> None:
    bad_pref = api_client.put("/api/v1/preferences", json={"per_transaction_cap": -100})
    assert bad_pref.status_code in (400, 422)

    bad_acct = api_client.post(
        "/api/v1/accounts",
        json={
            "name": "Bad Mask Account",
            "mask": "12345",
            "type": "checking",
            "balance_current": 1000,
            "balance_available": 1000,
        },
    )
    assert bad_acct.status_code in (400, 422)
