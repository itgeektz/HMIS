from decimal import Decimal

import pytest

from hmis.engine.multipayer import (CASH, CORPORATE, INSURER, SHA, BillLine, CreditRequest, LineTerms, Payer,
	PayerSetupError, apply_credit_decision, split)


def total(out, key):
	return float(out.total_for(key))


def test_sha_tariff_then_insurer_then_cash():
	lines = [BillLine("L1", "MRI", 1, 30000)]
	sha = Payer("sha", SHA, "SHA", default_terms=LineTerms(tariff_unit=10000))
	ins = Payer("aar", INSURER, "AAR", default_terms=LineTerms(coverage_pct=80))
	out = split(lines, [sha, ins])
	assert total(out, "sha") == 10000 and total(out, "aar") == 16000 and total(out, "cash") == 4000
	assert sum(a.amount for a in out.allocations) == Decimal("30000.00")


def test_unlimited_payers_in_order():
	lines = [BillLine("L1", "X", 1, 1000)]
	payers = [Payer(f"p{i}", INSURER, f"Ins{i}", default_terms=LineTerms(coverage_pct=50)) for i in range(6)]
	out = split(lines, payers)
	assert [total(out, f"p{i}") for i in range(6)] == [500, 250, 125, 62.5, 31.25, 15.63]
	assert total(out, "cash") == 15.62


def test_sha_copay_not_paid_by_next_unless_configured():
	lines = [BillLine("L1", "X", 1, 1000)]
	sha = Payer("sha", SHA, "SHA", default_terms=LineTerms(tariff_unit=800, sha_copay=100))
	ins = Payer("ins", INSURER, "Ins", default_terms=LineTerms(coverage_pct=100))
	out = split(lines, [sha, ins])
	assert (total(out, "sha"), total(out, "ins"), total(out, "cash")) == (700, 200, 100)
	ins.covers_prior_copay = True
	out = split(lines, [sha, ins])
	assert (total(out, "sha"), total(out, "ins"), total(out, "cash")) == (700, 300, 0)


def test_not_covered_and_preauth_pass_through():
	lines = [BillLine("L1", "A", 1, 100), BillLine("L2", "B", 1, 100)]
	ins1 = Payer("i1", INSURER, "I1", terms={"L1": LineTerms(covered=False), "L2": LineTerms(preauth_ok=False)})
	ins2 = Payer("i2", CORPORATE, "Corp", default_terms=LineTerms(coverage_pct=100))
	out = split(lines, [ins1, ins2])
	assert total(out, "i1") == 0 and total(out, "i2") == 200
	assert any("needs preauth" in a for a in out.alerts)


def test_credit_limit_overflow_and_alert():
	lines = [BillLine("L1", "A", 1, 6000), BillLine("L2", "B", 1, 6000)]
	ins = Payer("ins", INSURER, "Ins", credit_limit=10000, credit_used=1000, alert_threshold_pct=80, default_terms=LineTerms())
	out = split(lines, [ins])
	assert total(out, "ins") == 9000 and total(out, "cash") == 3000
	assert any("credit limit reached" in a for a in out.alerts)
	assert any("% of credit limit used" in a for a in out.alerts)


def test_insurer_copay():
	out = split([BillLine("L1", "A", 2, 500)], [Payer("i", INSURER, "I", default_terms=LineTerms(coverage_pct=100, copay_amount=150, copay_pct=10))])
	assert (total(out, "i"), total(out, "cash")) == (750, 250)


@pytest.mark.parametrize("order", [
	["ins", "sha"], ["sha", "sha2"], ["cash", "ins"], ["ins", "ins"],
])
def test_payer_order_validation(order):
	kinds = {"sha": SHA, "sha2": SHA, "ins": INSURER, "cash": CASH}
	payers = [Payer(k if order.count(k) == 1 else k, kinds[k], k) for k in order]
	with pytest.raises(PayerSetupError):
		split([BillLine("L", "X", 1, 1)], payers)


def test_credit_decisions():
	assert apply_credit_decision(10000, CreditRequest("i", 5000, 3000, "Approved")) == 13000
	assert apply_credit_decision(10000, CreditRequest("i", 5000, status="Rejected", fallback="Cash Advance", remarks="Insurer declined")) == 10000
	with pytest.raises(PayerSetupError):
		apply_credit_decision(10000, CreditRequest("i", 5000, status="Rejected"))
	with pytest.raises(PayerSetupError):
		apply_credit_decision(10000, CreditRequest("i", 5000, 0, "Approved"))
