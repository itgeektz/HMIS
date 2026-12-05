from decimal import Decimal

from hmis.engine.billing import BillLine, money, payer_for_invoice_line, split


def test_money_rounding():
	assert money(1.005) == Decimal("1.01")
	assert money(None) == Decimal("0.00")


def test_full_coverage_goes_to_payer():
	r = split([BillLine("CBC", 1, 15000, "Insurance", 100)])
	assert r.payer_total == Decimal("15000.00") and r.patient_total == 0


def test_not_covered_goes_to_patient():
	r = split([BillLine("VIT-C", 2, 500, "Patient")])
	assert r.patient_total == Decimal("1000.00") and r.patient_lines[0].reason == "Not covered"


def test_coinsurance_and_copay():
	r = split([BillLine("AMOX", 10, 300, "Split", 80, copay_amount=200)])
	# 3000 * 80% = 2400 - 200 copay = 2200 payer; patient 800
	assert r.payer_total == Decimal("2200.00")
	assert r.patient_total == Decimal("800.00")
	assert "Co-insurance 20%" in r.patient_lines[0].reason and "Co-pay" in r.patient_lines[0].reason


def test_quantity_above_plan_limit():
	r = split([BillLine("MRI", 2, 100000, "Insurance", 100, max_qty=1)])
	assert r.payer_total == Decimal("100000.00")
	assert r.patient_lines[0].reason == "Above plan quantity" and r.patient_total == Decimal("100000.00")


def test_benefit_limit_overflow():
	lines = [BillLine("A", 1, 6000, "Insurance", 100), BillLine("B", 1, 6000, "Insurance", 100)]
	r = split(lines, remaining_limit=10000)
	assert r.payer_total == Decimal("10000.00") and r.patient_total == Decimal("2000.00")
	assert "Benefit limit exceeded" in r.patient_lines[0].reason


def test_preauth_missing_moves_when_configured():
	line = BillLine("CT", 1, 50000, "Insurance", 100, preauth_required=True)
	assert split([line]).payer_total == Decimal("50000.00")
	r = split([line], preauth_moves_to_patient=True)
	assert r.payer_total == 0 and r.patient_lines[0].reason == "No pre-authorisation"


def test_totals_always_conserved():
	lines = [
		BillLine("A", 3, 333.33, "Split", 70, copay_amount=50),
		BillLine("B", 1, 999.99, "Insurance", 100, max_qty=0),
		BillLine("C", 7, 12.5, "Patient"),
	]
	r = split(lines, remaining_limit=500)
	gross = sum(money(Decimal(str(line.qty)) * Decimal(str(line.rate))) for line in lines)
	assert r.payer_total + r.patient_total == gross
	assert r.payer_total == Decimal("500.00")


def test_payer_for_invoice_line():
	assert payer_for_invoice_line("Insurance") == "payer"
	assert payer_for_invoice_line("Split") == "both"
	assert payer_for_invoice_line("Patient") == "patient"
