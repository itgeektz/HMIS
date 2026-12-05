from datetime import date
from decimal import Decimal

import pytest

from hmis.engine import operations as O

T = date(2026, 12, 5)


def test_fefo_order_skips_expired_and_short_dated():
	batches = [
		O.BatchStock("B-LATE", 100, date(2028, 1, 1)),
		O.BatchStock("B-SOON", 5, date(2026, 12, 20)),
		O.BatchStock("B-EXP", 50, date(2026, 11, 30)),
		O.BatchStock("B-MID", 10, date(2027, 3, 1)),
		O.BatchStock("B-EMPTY", 0, date(2027, 1, 1)),
	]
	p = O.plan_fefo(12, batches, T)
	assert [(a.batch_no, a.qty) for a in p.allocations] == [("B-SOON", 5), ("B-MID", 7)]
	assert p.shortfall == 0 and ("B-EXP", "expired") in p.skipped
	p = O.plan_fefo(12, batches, T, min_shelf_days=30)
	assert [a.batch_no for a in p.allocations] == ["B-MID", "B-LATE"]
	assert any(b == "B-SOON" for b, _ in p.skipped)


def test_fefo_shortfall_and_no_expiry_last():
	p = O.plan_fefo(30, [O.BatchStock("NOEXP", 10, None), O.BatchStock("E", 5, date(2027, 1, 1))], T)
	assert [a.batch_no for a in p.allocations] == ["E", "NOEXP"]
	assert p.shortfall == 15 and p.allocated == 15


def test_non_batch_plan():
	assert O.plan_non_batch(10, 4).shortfall == 6
	assert O.plan_non_batch(3, 10).allocations[0].qty == 3
	assert O.plan_non_batch(3, 0).allocations == []


def test_claim_settlement_and_actions():
	lines = [
		O.ClaimLine("SI-1", 1000, paid=1000),
		O.ClaimLine("SI-2", 1000, paid=600, rejected=400, rejection_reason="Not covered"),
		O.ClaimLine("SI-3", 500, rejected=500, rejection_reason="Missing pre-auth"),
		O.ClaimLine("SI-4", 800),
		O.ClaimLine("SI-5", 800, paid=300),
	]
	actions = {"Not covered": O.BILL_PATIENT, "Missing pre-auth": O.WRITE_OFF}
	s = {x.reference: x for x in O.settle(lines, actions)}
	assert s["SI-1"].status == "Paid" and s["SI-1"].action is None
	assert s["SI-2"].status == "Settled" and s["SI-2"].action == O.BILL_PATIENT
	assert s["SI-3"].status == "Rejected" and s["SI-3"].action == O.WRITE_OFF
	assert s["SI-4"].status == "Pending"
	assert s["SI-5"].status == "Partly Paid" and s["SI-5"].open == Decimal("500.00")
	assert O.batch_status(s.values(), True) == "Partly Settled"
	assert O.batch_status(O.settle(lines[:3], actions), True) == "Closed"
	assert O.batch_status([], False) == "Draft"
	unknown = O.settle([O.ClaimLine("X", 10, rejected=10, rejection_reason="Other")], actions)
	assert unknown[0].action == O.RESUBMIT


def test_claim_overpayment_rejected():
	with pytest.raises(O.ClaimError):
		O.settle([O.ClaimLine("X", 100, paid=80, rejected=30)], {})
	with pytest.raises(O.ClaimError):
		O.settle([O.ClaimLine("X", 100, paid=-1)], {})


def test_lump_sum_distribution():
	lines = [O.ClaimLine("A", 300), O.ClaimLine("B", 500, paid=100), O.ClaimLine("C", 200)]
	assert O.distribute_lump_sum(600, lines) == [Decimal("300.00"), Decimal("300.00"), Decimal("0")]
	with pytest.raises(O.ClaimError):
		O.distribute_lump_sum(10000, lines)


def test_reorder_by_consumption():
	r = O.ReorderInput("PCM", "Pharm", actual_qty=50, consumed_qty=300, lookback_days=30, lead_time_days=7, safety_days=7, cover_days=30)
	s = O.suggest_reorder(r)  # 10/day; point 140; target 440 -> 390
	assert s.qty == 390 and s.daily_use == 10
	r.min_order_qty = 100
	assert O.suggest_reorder(r).qty == 400
	r.actual_qty = 500
	assert O.suggest_reorder(r) is None


def test_reorder_on_order_counts_and_reorder_level():
	assert O.suggest_reorder(O.ReorderInput("A", "W", 20, on_order_qty=200, consumed_qty=300)) is None
	assert O.suggest_reorder(O.ReorderInput("A", "W", 0, consumed_qty=0)) is None
	lvl = O.suggest_reorder(O.ReorderInput("A", "W", 5, reorder_level=20, reorder_qty=50))
	assert lvl.qty == 50 and "reorder level" in lvl.reason


def test_cost_center_resolution():
	m = {"Cardiology": "Cardiology - H"}
	assert O.resolve_cost_center("Cardiology", m, "Ward - H", "Main - H") == "Cardiology - H"
	assert O.resolve_cost_center("Ortho", m, "Ward - H", "Main - H") == "Ward - H"
	assert O.resolve_cost_center(None, m, None, "Main - H") == "Main - H"
