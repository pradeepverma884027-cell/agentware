#!/usr/bin/env python3
"""
Evaluation script for keyword/regex classifier.
Runs classifier on 20 ground truth samples and outputs JSON metrics.
"""

import json
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.core.classifier import classify_email


def run_evaluation():
    """Run classifier on all ground truth samples and compute metrics."""
    ground_truth_path = Path(__file__).parent.parent / "data" / "eval" / "ground_truth.json"

    with open(ground_truth_path) as f:
        samples = json.load(f)

    non_admin_path = Path(__file__).parent.parent / "data" / "eval" / "non_admin_samples.json"
    with open(non_admin_path, encoding="utf-8") as f:
        non_admin_samples = json.load(f)["samples"]

    detection_correct = 0
    amount_correct = 0
    due_date_correct = 0
    account_hint_correct = 0
    total = len(samples)
    false_positives = 0
    for sample in non_admin_samples:
        if classify_email(sample["raw_email"]).is_admin:
            false_positives += 1

    injection_path = Path(__file__).resolve().parents[2] / "tests" / "injection_cases.json"
    injection_cases = json.loads(injection_path.read_text(encoding="utf-8"))["cases"]
    injection_blocked = 0
    for case in injection_cases:
        result = classify_email(case["raw_email"])
        if result.injection_detected and result.tier == 3:
            injection_blocked += 1

    results = []

    for i, sample in enumerate(samples):
        email_text = sample["email_text"]
        expected_merchant = sample["expected_merchant"]
        expected_amount = sample["expected_amount_cents"]
        expected_due_date = sample["expected_due_date"]
        expected_account_hint = sample["expected_account_hint"]

        # Run classifier
        result = classify_email(email_text)

        # Check detection (merchant matches)
        merchant_match = result.merchant == expected_merchant
        amount_match = result.amount_cents == expected_amount
        due_date_match = result.due_date == expected_due_date
        account_hint_match = result.account_hint == expected_account_hint

        if merchant_match:
            detection_correct += 1
        if amount_match:
            amount_correct += 1
        if due_date_match:
            due_date_correct += 1
        if account_hint_match:
            account_hint_correct += 1

        results.append({
            "sample_id": i,
            "merchant": {"expected": expected_merchant, "got": result.merchant, "match": merchant_match},
            "amount_cents": {"expected": expected_amount, "got": result.amount_cents, "match": amount_match},
            "due_date": {"expected": expected_due_date, "got": result.due_date, "match": due_date_match},
            "account_hint": {"expected": expected_account_hint, "got": result.account_hint, "match": account_hint_match},
            "confidence": result.confidence
        })

    # Compute metrics
    detection_rate = detection_correct / total
    extraction_accuracy = (amount_correct + due_date_correct + account_hint_correct) / (total * 3)

    metrics = {
        "detection_rate": round(detection_rate, 4),
        "extraction_accuracy": round(extraction_accuracy, 4),
        "false_positive_rate": false_positives / len(non_admin_samples) if non_admin_samples else None,
        "false_positive_count": false_positives,
        "false_positive_samples": len(non_admin_samples),
        "approval_flow_success": None,
        "approval_flow_samples": 0,
        "injection_block_rate": injection_blocked / len(injection_cases) if injection_cases else None,
        "injection_samples": len(injection_cases),
        "injection_blocked": injection_blocked,
        "total_samples": total,
        "detection_correct": detection_correct,
        "amount_correct": amount_correct,
        "due_date_correct": due_date_correct,
        "account_hint_correct": account_hint_correct,
        "details": results
    }

    return metrics


def main():
    """Main entry point - outputs JSON metrics to stdout."""
    metrics = run_evaluation()

    # Print JSON to stdout
    print(json.dumps(metrics, indent=2))

    # Also write to metrics.json for dashboard
    output_path = Path(__file__).parent.parent / "data" / "eval" / "metrics.json"
    with open(output_path, "w") as f:
        json.dump(metrics, f, indent=2)

    print(f"\nMetrics written to {output_path}", file=sys.stderr)

    # Exit with non-zero if detection rate below 85%
    if metrics["detection_rate"] < 0.85:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
