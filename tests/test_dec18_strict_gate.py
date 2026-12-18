"""Strict quality gate (Krishna 18 Dec evening): evening Short 70 views
28% stayed vs morning 1.8k. No bad video — empty slot beats weak."""
from src.retention_score import strict_gate

GOOD = {"hook": 32, "brightness": 10, "payoff": 7, "title": 8, "duration": 10}

def test_good_passes():
    ok, reasons = strict_gate(75, GOOD)
    assert ok and reasons == []

def test_evening_weak_rejected():
    weak = {"hook": 15, "brightness": 4, "payoff": 3, "title": 2, "duration": 7, "cap": "weak_hook"}
    ok, reasons = strict_gate(48, weak)
    assert not ok and len(reasons) >= 4

def test_dark_rejected_even_if_total_high():
    ok, reasons = strict_gate(80, {**GOOD, "brightness": 4})
    assert not ok and "dark footage" in reasons

def test_weak_hook_rejected_even_if_total_high():
    ok, _ = strict_gate(80, {**GOOD, "hook": 20})
    assert not ok

def test_no_payoff_rejected():
    ok, _ = strict_gate(80, {**GOOD, "payoff": 2})
    assert not ok
