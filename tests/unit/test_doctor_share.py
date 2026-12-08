from datetime import date
from decimal import Decimal as D

from hmis.engine import doctor_share as S

KENYA = {"collection_fee_on": "Both", "collection_fee_pct": 3, "tax_type": "WHT", "tax_resident_pct": 5, "tax_nonresident_pct": 20,
	"trigger_cash": S.COLLECTION, "trigger_insurer": S.CLAWBACK, "trigger_sha": S.COLLECTION, "clawback_enabled": 1, "clawback_cap_pct": 30,
	"dispute_days": 30, "clawback_age_months": 12}


def pol(**kw):
	p = dict(S.NEUTRAL)
	p.update(KENYA)
	p.update(kw)
	return p


def doc(p, sub=None, **kw):
	return S.Doctor(p, sub, **kw)


def test_notebook_example_80pct_fee_3_wht_5():
	rules = [S.Rule("proc80", applies_to_type="Order Type", applies_to="Procedure", value=80)]
	line = S.BillLine("l1", "PROC", 1, 10000, kind="Procedure", doctors={S.PERFORMING: [doc("DR-A")]})
	sh = S.compute([line], rules, pol())
	assert sh[0].gross == D("8000.00")
	st = S.payout([S.PayLine("x", "Cash", sh[0].gross)], [], pol(), today=date(2026, 12, 31))
	assert (st.collection_fee, st.tax, st.net) == (D("240.00"), D("400.00"), D("7360.00"))
	assert S.payout([S.PayLine("x", "Cash", D(8000))], [], pol(), today=date(2026, 12, 31), resident=False).tax == D("1600.00")
	assert S.payout([S.PayLine("x", "Cash", D(8000))], [], pol(), today=date(2026, 12, 31), employee=True).tax == 0  # PAYE via payroll


def test_policy_layers_lock_and_effective_date():
	g = S.Layer("Global", {"collection_fee_pct": 0}, name="G")
	ke = S.Layer("Country", {"tax_type": "WHT", "tax_resident_pct": 5}, locked={"tax_resident_pct"}, name="KE")
	fac_old = S.Layer("Facility", {"collection_fee_pct": 2, "tax_resident_pct": 1}, effective_from=date(2026, 1, 1), name="F1")
	fac_new = S.Layer("Facility", {"collection_fee_pct": 4}, effective_from=date(2026, 12, 1), name="F2")
	con = S.Layer("Contract", {"collection_fee_pct": 0}, name="C")
	v, prov = S.resolve_policy([g, ke, fac_old, fac_new], date(2026, 6, 1))
	assert (v["collection_fee_pct"], v["tax_resident_pct"], prov["tax_resident_pct"]) == (2, 5, "KE")  # country lock wins
	v, _p = S.resolve_policy([g, ke, fac_old, fac_new, con], date(2026, 12, 5))
	assert v["collection_fee_pct"] == 0  # contract overrides the newest facility version
	v, _p = S.resolve_policy([g, ke, fac_old, fac_new], date(2026, 12, 5))
	assert v["collection_fee_pct"] == 4


def test_rule_specificity_payer_package_fixed():
	rules = [S.Rule("all", value=30), S.Rule("sha-pkg", applies_to_type="Package", applies_to="SHA-19-119", payer_type="SHA", value_type="Fixed", value=2500),
		S.Rule("consult", applies_to_type="Order Type", applies_to="Consultation", value_type="Fixed", value=800)]
	a = S.BillLine("a", "APP", 1, 40000, payer_type="SHA", package="SHA-19-119", doctors={S.PERFORMING: [doc("DR")]})
	b = S.BillLine("b", "CONS", 2, 3000, kind="Consultation", doctors={S.PERFORMING: [doc("DR")]})
	sh = {x.line_key: x for x in S.compute([a, b], rules, pol())}
	assert sh["a"].gross == D("2500.00") and sh["a"].trigger == S.COLLECTION  # SHA on collection
	assert sh["b"].gross == D("1600.00")  # fixed per consult x qty


def test_surgery_split_and_absent_assistant():
	r = S.Rule("lap-chole", applies_to_type="Item", applies_to="LAPCHOLE", value=100, splits=[
		S.Split("Surgeon", "Percent of fee", 70, lead=True), S.Split("Anaesthetist", "Percent of fee", 20), S.Split("Assistant", "Percent of fee", 10)])
	team = {S.PERFORMING: [doc("DR-S", "Surgeon"), doc("DR-A", "Anaesthetist"), doc("DR-X", "Assistant")]}
	sh = S.compute([S.BillLine("l", "LAPCHOLE", 1, 50000, doctors=team)], [r], pol())
	assert {(x.practitioner, x.gross) for x in sh} == {("DR-S", D("35000.00")), ("DR-A", D("10000.00")), ("DR-X", D("5000.00"))}
	team2 = {S.PERFORMING: [doc("DR-S", "Surgeon"), doc("DR-A", "Anaesthetist")]}
	assert sum(x.gross for x in S.compute([S.BillLine("l", "LAPCHOLE", 1, 50000, doctors=team2)], [r], pol())) == D("45000.00")  # to hospital
	lead = S.compute([S.BillLine("l", "LAPCHOLE", 1, 50000, doctors=team2)], [r], pol(absent_role_goes_to="Lead"))
	assert {x.practitioner: x.gross for x in lead}["DR-S"] == D("40000.00")
	r2 = S.Rule("anae-of-lead", applies_to_type="Item", applies_to="LAPCHOLE", value=80, splits=[S.Split("Surgeon", "Percent of fee", 100, lead=True), S.Split("Anaesthetist", "Percent of lead", 25)])
	sh = {x.practitioner: x.gross for x in S.compute([S.BillLine("l", "LAPCHOLE", 1, 50000, doctors=team2)], [r2], pol())}
	assert sh == {"DR-S": D("40000.00"), "DR-A": D("10000.00")}


def test_eligible_base_discount_and_professional_fee_part():
	r = S.Rule("p", value=50, eligible_pct=60)  # 60% of the line is professional fee
	ln = S.BillLine("l", "X", 1, 9000, discount=1000, doctors={S.PERFORMING: [doc("D")]})
	assert S.compute([ln], [r], pol(discount_reduces_base="All"))[0].gross == D("2700.00")
	assert S.compute([ln], [r], pol(discount_reduces_base="Doctor-approved only"))[0].gross == D("3000.00")  # hospital's discount
	ln.discount_by_doctor = True
	assert S.compute([ln], [r], pol(discount_reduces_base="Doctor-approved only"))[0].gross == D("2700.00")


def test_whole_bill_base_once_per_bill():
	r = S.Rule("wb", value=10, base="Whole Bill")
	lines = [S.BillLine(f"l{i}", "X", 1, 1000, bill="B1", doctors={S.ATTENDING: [doc("D")]}) for i in range(3)]
	r.role = S.ATTENDING
	sh = S.compute(lines, [r], pol())
	assert len(sh) == 1 and sh[0].gross == D("300.00")


def test_referral_and_ordering_switches():
	ln = S.BillLine("l", "CBC", 1, 2000, kind="Lab", doctors={S.ORDERING: [doc("DR-O")], S.REFERRING: [doc("DR-R")]})
	assert S.compute([ln], [], pol()) == []  # both off: recorded, not paid
	sh = S.compute([ln], [], pol(referral_share="Fixed", referral_value=300, ordering_share="Percent", ordering_value=5))
	assert {(x.role, x.gross) for x in sh} == {(S.REFERRING, D("300.00")), (S.ORDERING, D("100.00"))}
	cons = S.BillLine("c", "CONS", 1, 2000, kind="Consultation", doctors={S.ORDERING: [doc("DR-O")]})
	assert S.compute([cons], [], pol(ordering_share="Percent", ordering_value=5)) == []  # own consult is not an ordering share


def test_resident_supervision():
	r = S.Rule("p", value=50)
	ln = S.BillLine("l", "X", 1, 1000, doctors={S.PERFORMING: [doc("RES", engagement="Resident", supervisor="CONS")]})
	assert S.compute([ln], [r], pol())[0].practitioner == "CONS"
	assert S.compute([ln], [r], pol(supervised_share_to="Hospital")) == []


def test_realisation_and_states():
	assert S.realised(S.COLLECTION, D(800), D(1000), D(500)) == D("400.00")
	assert S.realised(S.CLAWBACK, D(800), D(1000), D(0)) == D("800.00")
	assert S.state_for(S.COLLECTION, D(0), D(800), True, False) == S.ACCRUED
	assert S.state_for(S.COLLECTION, D(400), D(800), True, False) == S.PAYABLE
	assert S.state_for(S.BILLING, D(800), D(800), False, False) == S.ACCRUED  # no signature, no share
	assert S.state_for(S.BILLING, D(800), D(800), True, True) == S.HELD
	assert S.state_for(S.BILLING, D(800), D(800), True, False, D(800)) == S.PAID


def test_short_payment_and_rejection_decisions():
	assert S.short_payment_delta(D(8000), D(10000), D(7000)) == D("-2400.00")
	assert S.rejection_action(S.ReasonCode("LATE", "Hospital")) == "Absorb"
	assert S.rejection_action(S.ReasonCode("NO-NOTES", "Doctor")) == "Adjust"
	assert not S.decision_effective("Notified", date(2026, 12, 1), date(2026, 12, 20), 30)
	assert S.decision_effective("Notified", date(2026, 10, 1), date(2026, 12, 20), 30)
	assert S.decision_effective("Accepted", None, date(2026, 12, 20), 30)
	assert not S.decision_effective("Disputed", date(2026, 10, 1), date(2026, 12, 20), 30)


def test_clawback_cap_carry_age_and_dispute():
	p = pol(collection_fee_pct=0, tax_type="None")
	lines = [S.PayLine("a", "Cash", D(10000))]
	recs = [S.Recovery("r1", D(2000), date(2026, 11, 1)), S.Recovery("r2", D(5000), date(2026, 11, 15)),
		S.Recovery("old", D(900), date(2025, 1, 1)), S.Recovery("disp", D(700), date(2026, 12, 1), effective=False)]
	st = S.payout(lines, recs, p, today=date(2026, 12, 31))
	assert st.recoveries_applied == [("r1", D("2000.00")), ("r2", D("1000.00"))]  # cap 30% of 10,000
	assert ("r2", D("4000.00")) in st.recoveries_carried and ("disp", D("700.00")) in st.recoveries_carried
	assert st.expired_recoveries == ["old"]
	assert st.net == D("7000.00")
	ex = S.payout(lines, recs, p, today=date(2026, 12, 31), exited=True)
	assert ex.net == D("3000.00")  # exit statement: no cap


def test_tax_on_net_after_recovery_threshold_and_retention():
	p = pol(collection_fee_pct=0, tax_threshold=24000, retention_pct=0, notice_retention_pct=5, retention_months=3)
	st = S.payout([S.PayLine("a", "Insurer", D(20000))], [], p, today=date(2026, 12, 31))
	assert st.tax == 0  # below threshold
	st = S.payout([S.PayLine("a", "Insurer", D(30000), unrealised=True)], [S.Recovery("r", D(5000), date(2026, 12, 1))], p, today=date(2026, 12, 31))
	assert st.taxable == D("25000.00") and st.tax == D("1250.00") and st.unrealised == D("30000.00")
	st = S.payout([S.PayLine("a", "Cash", D(10000))], [], p, today=date(2026, 12, 31), on_notice=True,
		retention_held=[S.RetentionHeld("h1", D(400), date(2026, 8, 1)), S.RetentionHeld("h2", D(300), date(2026, 12, 1))])
	assert st.retention == D("500.00") and st.retention_released == [("h1", D("400.00"))]


KE_WHT = S.TaxRule("KE WHT", resident_pct=5, nonresident_pct=20, threshold=24000, threshold_period="Monthly", fy_start_month=7, remittance_day=20)
IN_TDS = S.TaxRule("IN 194J", resident_pct=10, nonresident_pct=20, no_pin_pct=20, threshold=50000, threshold_period="Financial year", fy_start_month=4,
	remittance_day=7)


def test_period_bounds_and_due_dates():
	assert S.period_bounds(date(2026, 12, 8), "Monthly") == (date(2026, 12, 1), date(2026, 12, 31))
	assert S.period_bounds(date(2027, 2, 10), "Financial year", 4) == (date(2026, 4, 1), date(2027, 3, 31))
	assert S.period_bounds(date(2026, 12, 8), "Quarterly", 4) == (date(2026, 10, 1), date(2026, 12, 31))
	assert S.period_bounds(date(2026, 12, 8), "Financial year", 7) == (date(2026, 7, 1), date(2027, 6, 30))
	assert S.remittance_due(date(2026, 12, 8), KE_WHT) == date(2027, 1, 20)
	assert S.remittance_due(date(2026, 11, 3), S.TaxRule("q", remittance_period="Quarterly", fy_start_month=4, remittance_day=7)) == date(2027, 1, 7)


def test_kenya_monthly_threshold_whole_amount():
	assert S.compute_tax(KE_WHT, 20000, date(2026, 12, 8)).tax == 0  # 24,000 and below in the month: exempt
	r = S.compute_tax(KE_WHT, 10000, date(2026, 12, 20), period_taxable_before=20000, period_tax_before=0)
	assert r.tax == D("1500.00")  # month now 30,000: 5% on the whole month
	assert S.compute_tax(KE_WHT, 10000, date(2026, 12, 25), period_taxable_before=30000, period_tax_before=1500).tax == D("500.00")
	assert S.compute_tax(KE_WHT, 10000, date(2026, 12, 8), resident=False).tax == D("2000.00")  # no threshold for non-residents
	assert S.compute_tax(KE_WHT, 30000, date(2026, 12, 8), employee=True).tax == 0


def test_india_fy_threshold_catch_up_no_pan_and_lower_certificate():
	assert S.compute_tax(IN_TDS, 40000, date(2026, 6, 1)).tax == 0
	assert S.compute_tax(IN_TDS, 20000, date(2026, 9, 1), period_taxable_before=40000).tax == D("6000.00")  # 10% on 60,000
	assert S.compute_tax(IN_TDS, 60000, date(2026, 9, 1), has_pin=False).tax == D("12000.00")
	assert S.compute_tax(IN_TDS, 60000, date(2026, 9, 1), lower_rate=2).tax == D("1200.00")
	ex = S.TaxRule("excess", resident_pct=10, threshold=50000, threshold_period="Financial year", threshold_basis="Excess over threshold", fy_start_month=4)
	assert S.compute_tax(ex, 60000, date(2026, 9, 1)).tax == D("1000.00")
	assert S.compute_tax(S.TaxRule("off", enabled=False, resident_pct=10), 60000, date(2026, 9, 1)).tax == 0


def test_payout_uses_tax_rule_and_marked_discount():
	st = S.payout([S.PayLine("a", "Cash", D(8000))], [], pol(collection_fee_pct=3), today=date(2026, 12, 8), tax_rule=KE_WHT)
	assert (st.tax, st.net) == (D("0.00"), D("7760.00"))  # below the monthly threshold
	ln = S.BillLine("l", "X", 1, 9000, discount=1000, doctors={S.PERFORMING: [doc("D")]})
	r = S.Rule("p", value=50)
	assert S.compute([ln], [r], pol(discount_reduces_base="Marked at billing"))[0].gross == D("5000.00")
	ln.discount_by_doctor = True
	assert S.compute([ln], [r], pol(discount_reduces_base="Marked at billing"))[0].gross == D("4500.00")
