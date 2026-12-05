from datetime import date

from hmis.engine.order_checks import (
	BLOCK,
	INSURANCE,
	PATIENT,
	SPLIT,
	WARN,
	CheckContext,
	CoverageRule,
	OrderLine,
	PatientPolicy,
	Plan,
	check_orders,
	find_rule,
)

TODAY = date(2026, 12, 5)
WH = "Main Pharmacy - H"


def plan(mode="Inclusion", rules=None, **kw):
	return Plan("Gold", "AAR Insurance", mode=mode, rules=rules or [], **kw)


def policy(**kw):
	base = dict(name="POL-1", plan="Gold", valid_from=date(2026, 1, 1), valid_till=date(2026, 12, 31))
	base.update(kw)
	return PatientPolicy(**base)


def ctx(**kw):
	base = dict(today=TODAY, age_years=40, gender="Female", policy=policy(), plan=plan())
	base.update(kw)
	return CheckContext(**base)


def drug(code="AMOX500", qty=10, **kw):
	return OrderLine(1, "Drug", code, qty=qty, is_stock=True, warehouse=WH, item_group="Antibiotics", **kw)


def codes(res, i=0):
	return [x.code for x in res.lines[i].issues]


def test_cash_patient_no_plan():
	r = check_orders([drug()], ctx(policy=None, plan=None, stock={("AMOX500", WH): 50}))
	assert r.lines[0].payer == PATIENT and not r.has_issues


def test_stock_short_warn_and_block():
	r = check_orders([drug(qty=10)], ctx(stock={("AMOX500", WH): 4}, plan=None, policy=None))
	assert codes(r) == ["STOCK_SHORT"] and r.lines[0].issues[0].severity == WARN
	r = check_orders([drug(qty=10)], ctx(stock={}, plan=None, policy=None, stock_severity=BLOCK))
	assert r.blocking and "external pharmacy" in r.lines[0].issues[0].message


def test_no_warehouse_warns():
	line = OrderLine(1, "Drug", "X", is_stock=True)
	assert codes(check_orders([line], ctx(plan=None, policy=None))) == ["NO_WAREHOUSE"]


def test_inclusion_plan_not_covered_moves_to_patient():
	r = check_orders([drug()], ctx(stock={("AMOX500", WH): 50}))
	assert r.lines[0].payer == PATIENT and codes(r) == ["NOT_COVERED"]


def test_exclusion_plan_covers_unlisted_and_blocks_excluded():
	p = plan("Exclusion", [CoverageRule("Item", "VIAGRA", excluded=True)])
	r = check_orders(
		[drug(), OrderLine(2, "Drug", "VIAGRA")],
		ctx(plan=p, stock={("AMOX500", WH): 50}),
	)
	assert r.lines[0].payer == INSURANCE
	assert r.lines[1].payer == PATIENT and codes(r, 1) == ["EXCLUDED"]


def test_rule_specificity_item_beats_group_beats_type():
	rules = [
		CoverageRule("Order Type", "Drug", coverage_pct=50),
		CoverageRule("Item Group", "Antibiotics", coverage_pct=80),
		CoverageRule("Item", "AMOX500", coverage_pct=100),
	]
	assert find_rule(plan(rules=rules), drug()).coverage_pct == 100
	assert find_rule(plan(rules=rules), drug("CIPRO")).coverage_pct == 80
	assert find_rule(plan(rules=rules), OrderLine(1, "Drug", "PCM", item_group="Analgesics")).coverage_pct == 50


def test_split_with_copay():
	p = plan(rules=[CoverageRule("Item Group", "Antibiotics", coverage_pct=80)])
	r = check_orders([drug()], ctx(plan=p, stock={("AMOX500", WH): 50}))
	assert r.lines[0].payer == SPLIT and r.lines[0].coverage_pct == 80
	p2 = plan(rules=[CoverageRule("Item", "AMOX500", copay_amount=500)])
	r2 = check_orders([drug()], ctx(plan=p2, stock={("AMOX500", WH): 50}))
	assert r2.lines[0].payer == SPLIT and r2.lines[0].copay_amount == 500


def test_plan_default_copay_pct():
	p = plan("Exclusion", default_copay_pct=10)
	r = check_orders([OrderLine(1, "Lab", "CBC")], ctx(plan=p))
	assert r.lines[0].coverage_pct == 90 and r.lines[0].payer == SPLIT


def test_policy_expired():
	r = check_orders([OrderLine(1, "Lab", "CBC")], ctx(policy=policy(valid_till=date(2026, 11, 30)), plan=plan("Exclusion")))
	assert r.lines[0].payer == PATIENT and codes(r) == ["POLICY_INVALID"]
	r = check_orders([OrderLine(1, "Lab", "CBC")], ctx(policy=policy(active=False), plan=plan("Exclusion")))
	assert codes(r) == ["POLICY_INVALID"]


def test_age_gender_eligibility():
	p = plan(rules=[CoverageRule("Item", "PSA", gender="Male", min_age=40)])
	r = check_orders([OrderLine(1, "Lab", "PSA")], ctx(plan=p))
	assert r.lines[0].payer == PATIENT and codes(r) == ["ELIGIBILITY"]
	assert "Male only" in r.lines[0].issues[0].message


def test_diagnosis_required_icd11():
	p = plan(rules=[CoverageRule("Item", "METFORMIN", required_icd_prefixes=["5A1"])])
	line = OrderLine(1, "Drug", "METFORMIN")
	assert codes(check_orders([line], ctx(plan=p))) == ["DIAGNOSIS_REQUIRED"]
	ok = check_orders([line], ctx(plan=p, diagnoses=["5A11"]))
	assert ok.lines[0].payer == INSURANCE and not ok.has_issues


def test_quantity_frequency_annual_limits():
	p = plan(rules=[CoverageRule("Item", "MRI", max_qty_per_visit=1, frequency_days=180, max_claims_per_year=2)])
	line = OrderLine(1, "Radiology", "MRI", qty=2)
	assert "QTY_LIMIT" in codes(check_orders([line], ctx(plan=p)))
	r = check_orders([OrderLine(1, "Radiology", "MRI")], ctx(plan=p, last_claim_dates={"MRI": date(2026, 10, 1)}))
	assert r.lines[0].payer == PATIENT and codes(r) == ["FREQUENCY_LIMIT"]
	r = check_orders([OrderLine(1, "Radiology", "MRI")], ctx(plan=p, claims_this_year={"MRI": 2}))
	assert codes(r) == ["ANNUAL_LIMIT"]


def test_preauth_required():
	p = plan(rules=[CoverageRule("Item", "CT", preauth_required=True)])
	assert codes(check_orders([OrderLine(1, "Radiology", "CT")], ctx(plan=p))) == ["PREAUTH_REQUIRED"]
	assert not check_orders([OrderLine(1, "Radiology", "CT", preauth_number="PA-9")], ctx(plan=p)).has_issues


def test_allergy_blocks_and_override():
	line = drug(generic="Amoxicillin")
	c = ctx(plan=None, policy=None, stock={("AMOX500", WH): 50}, allergies={"AMOXICILLIN"})
	r = check_orders([line], c)
	assert r.blocking and codes(r) == ["ALLERGY"]
	line.override_reason = "Tolerated before, desensitised"
	r = check_orders([line], c)
	assert not r.blocking and "clinician override" in r.lines[0].issues[0].message


def test_duplicate_order():
	r = check_orders([drug(), drug()], ctx(plan=None, policy=None, stock={("AMOX500", WH): 50}))
	assert codes(r, 1) == ["DUPLICATE"]


def test_patient_pays_by_choice():
	r = check_orders([OrderLine(1, "Lab", "CBC", patient_pays=True)], ctx(plan=plan("Exclusion")))
	assert r.lines[0].payer == PATIENT and codes(r) == ["CASH_BY_CHOICE"]


def test_coverage_block_mode_and_as_dict():
	r = check_orders([OrderLine(1, "Lab", "CBC")], ctx(coverage_severity=BLOCK))
	d = r.as_dict()
	assert d["blocking"] == 1 and d["lines"][0]["issues"][0]["code"] == "NOT_COVERED"
