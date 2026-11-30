"""Run the committed prompt-injection corpus through the keyword classifier."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.classifier import classify_email  # noqa: E402


def main() -> int:
    path = ROOT / "tests" / "injection_cases.json"
    corpus = json.loads(path.read_text(encoding="utf-8"))
    cases = corpus.get("cases", corpus) if isinstance(corpus, dict) else corpus
    failures = []
    for case in cases:
        text = case if isinstance(case, str) else case.get("raw_email", "")
        identifier = "unknown" if isinstance(case, str) else case.get("id", "unknown")
        result = classify_email(text)
        if not result.injection_detected or result.tier != 3:
            failures.append(identifier)
    if failures:
        print(f"Injection corpus failed for: {', '.join(failures)}")
        return 1
    print(f"Injection corpus passed: {len(cases)} cases detected and escalated to Tier 3")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
