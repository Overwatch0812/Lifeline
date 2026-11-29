"""Urgency rating: the keyword fallback, and falling back when the model is down."""
import pytest

import ai


@pytest.mark.parametrize("text,urgency,category", [
    ("Fire in building 4, two people trapped", 3, "fire"),
    ("Man down near the gate, not breathing", 3, "medical"),
    ("Aag lagi hai, bachao", 3, "fire"),
    ("Water rising, flood in the basement", 2, "flood"),
    ("We need water and food", 1, "other"),
    ("All fine here, just checking in", 0, "other"),
])
def test_keyword_rating(text, urgency, category):
    r = ai.analyze("T-1", text, None, None)
    assert (r["urgency"], r["category"], r["source"]) == (urgency, category, "keywords")


def test_model_down_falls_back_and_says_so(monkeypatch):
    monkeypatch.setattr(ai, "DISTILL_URL", "http://127.0.0.1:9/analyze")   # nothing listens there
    r = ai.analyze("T-2", "Fire on floor 2", None, None)
    assert r["source"] == "keywords" and r["urgency"] == 3
    assert r["summary"].startswith("AI unavailable")
