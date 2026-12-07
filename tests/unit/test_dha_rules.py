from datetime import datetime, timedelta

import pytest

from hmis.engine import dha_rules as R

NOW = datetime(2026, 12, 7, 10, 0)


def iv(**kw):
	return R.Intervention(**dict({"code": "SHA-19-119"}, **kw))


def test_fit_access_level_scheme_age_gender_dx():
	appx = iv(access_point="IP", levels={4, 5, 6}, schemes={"UHC"}, diagnosis_prefixes=["DB10"])
	codes = {f.code for f in R.check_intervention_fit(appx, R.OP, 3, "PMF", 30, "male", ["CA40"])}
	assert codes == {"ACCESS_POINT", "FACILITY_LEVEL", "SCHEME", "DIAGNOSIS_LIST"}
	assert not R.check_intervention_fit(appx, R.IP, 5, "UHC", 30, "male", ["DB10.0"])
	deliv = iv(code="SHA-08-005", gender="Female", min_age=10)
	assert {f.code for f in R.check_intervention_fit(deliv, R.IP, 5, None, 8, "Male")} == {"AGE", "GENDER"}
	cap = iv(code="SHA-12-001", payment="Capitation")
	assert R.check_intervention_fit(cap, R.OP)[0].severity == "info"


def test_preauth_routes():
	elective = iv(needs_preauth=True, needs_manual_preauth_approval=True, requires_surgical_preauth=True, needs_doctor_authorization=True, required_doc_types={"PREAUTH_FORM"})
	r = R.preauth_route(elective, service_type=R.IP)
	assert r.route == R.ROUTE_ELECTIVE and r.surgical_form and r.doctor_consent and r.required_docs == {"PREAUTH_FORM"}
	with pytest.raises(R.RuleStop):
		R.preauth_route(elective, admitted_now=True)
	assert R.preauth_route(elective, emergency=True).route == R.ROUTE_EMERGENCY
	assert R.preauth_route(iv(needs_preauth=True)).route == R.ROUTE_NORMAL
	assert R.preauth_route(iv()).route == R.ROUTE_NONE


def test_switch_add_stop():
	ward = R.ActiveIntervention("SHA-07-001", R.PER_DIEM, NOW - timedelta(days=2))
	icu = iv(code="SHA-03-001", kind=R.PER_DIEM)
	d = R.decide_change([ward], icu, NOW)
	assert d.action == "SWITCH" and d.replaces == "SHA-07-001"
	assert R.decide_change([], icu, NOW).action == "ADD"
	surgery = R.ActiveIntervention("SHA-19-200", R.CASE, NOW - timedelta(days=1), global_until=NOW + timedelta(days=2))
	assert R.decide_change([surgery], icu, NOW).action == "STOP"  # no per diem inside global period
	assert R.decide_change([surgery], icu, NOW + timedelta(days=3)).action == "ADD"
	aki = iv(code="SHA-16-007", kind=R.ADDON)
	pairs = {frozenset({"SHA-07", "SHA-16"})}
	assert R.decide_change([ward], aki, NOW, pairs).action == "ADD"
	hd = iv(code="SHA-16-001", kind=R.ADDON)
	assert R.decide_change([ward], hd, NOW, pairs, blocked_in_admission={"SHA-16-001"}).action == "STOP"
	deliv = iv(code="SHA-08-005", kind=R.CASE)
	assert R.decide_change([ward], deliv, NOW, pairs).action == "STOP"  # not an allowed pair
	planned = iv(code="SHA-19-119", kind=R.CASE, needs_preauth=True, needs_manual_preauth_approval=True)
	assert R.decide_change([ward], planned, NOW, {frozenset({"SHA-07", "SHA-19"})}).action == "STOP"
	assert R.decide_change([R.ActiveIntervention("SHA-16-007", R.ADDON, NOW)], aki, NOW).action == "STOP"


def test_delivery_window():
	t = datetime(2026, 12, 1, 8)
	assert R.delivery_window_end(t, False) == t + timedelta(hours=48)
	assert R.delivery_window_end(t, True) == t + timedelta(hours=72)


@pytest.mark.parametrize("days,pre,scheme,state", [
	(5, False, "UHC", "OK"), (10, False, "UHC", "WARN_PREAUTH"), (13, False, "UHC", "PREAUTH_REQUIRED"),
	(13, True, "UHC", "OK"), (31, True, "UHC", "OVER_MAX"), (12, False, "PMF", "SWITCH_TO_WARD"),
])
def test_critical_care(days, pre, scheme, state):
	assert R.critical_care_status(days, pre, scheme).state == state


def test_deadlines():
	end = datetime(2026, 12, 1, 12)
	assert R.claim_deadline(end) == end + timedelta(days=7)
	assert R.claim_deadline(end, emergency_presented=end) == end + timedelta(hours=24)
	assert R.shr_deadline(end) == end + timedelta(hours=24)
	assert R.shr_deadline(end, offline=True) == end + timedelta(days=7)
	assert R.time_left(end + timedelta(hours=30), end) == "1d 6h"
	assert R.time_left(end, end + timedelta(minutes=1)) == "overdue"


def test_resubmission():
	orig = [R.ClaimLineSnapshot("A", 100), R.ClaimLineSnapshot("B", 50)]
	ok = R.resubmission_violations(orig, [R.ClaimLineSnapshot("A", 80)], ["X"], ["X", "Y"])
	assert not ok
	bad = {f.code for f in R.resubmission_violations(orig, [R.ClaimLineSnapshot("A", 120), R.ClaimLineSnapshot("C", 10)], ["X", "Y"], ["X"])}
	assert bad == {"RESUB_AMOUNT_UP", "RESUB_NEW_LINE", "RESUB_DX_REMOVED"}


def test_discharge_and_deceased():
	adm = datetime(2026, 12, 1, 8)
	codes = {f.code for f in R.discharge_findings(adm, adm - timedelta(hours=1), "NORMAL", set(), False, False, True)}
	assert codes == {"DISCHARGE_BEFORE_ADMISSION", "NO_CLAIM_DOCTOR", "NO_PREVIEW"}
	same = R.discharge_findings(adm, adm + timedelta(hours=5), "NORMAL", set(), True, True, True)
	assert [f.code for f in same] == ["SAME_DAY_PER_DIEM"]
	dec = R.discharge_findings(adm, adm + timedelta(days=2), "DECEASED", set(), True, True, True)
	assert [f.code for f in dec] == ["DEATH_DOCS"]
	assert not R.discharge_findings(adm, adm + timedelta(days=2), "DECEASED", set(), True, True, True, partial=True)
	assert R.deceased_block(False, "NEW_VISIT").code == "DECEASED"
	assert R.deceased_block(False, "COMPLETE_ADMISSION") is None


def test_emergency_rules():
	assert not R.emergency_charge_findings(False, deposit_requested=True)
	assert {f.code for f in R.emergency_charge_findings(True, unconscious=True, deposit_requested=True)} == {"ECCIF_DEPOSIT", "ECCIF_NO_CHARGE"}


@pytest.mark.parametrize("raw,out", [
	("0712345678", "+254712345678"), ("+254 712 345 678", "+254712345678"), ("254110123456", "+254110123456"),
	("987877665", None), ("712345", None), ("", None),
])
def test_phone(raw, out):
	assert R.normalise_kenyan_phone(raw) == out


def test_ids_regulators_frequencies():
	assert R.valid_national_id("12345678") and not R.valid_national_id("12AB")
	assert R.regulator_for("Clinical Officer") == ("COC", "Clinical Officers Council")
	assert R.regulator_for("Unknown")[0] == "KMPDC"
	assert R.dispense_quantity("TID", 5) == 15
	assert R.dispense_quantity("Weekly", 30) == 5
	assert R.dispense_quantity("Alternative Days", 30) == 15
	assert R.dispense_quantity("STAT", 10) == 1
	assert R.dispense_quantity("BD", 7, dose_units=2) == 28
	with pytest.raises(ValueError):
		R.dispense_quantity("PRN", 5)
	t = R.FREQUENCIES["ALTERNATE DAYS"].fhir_timing()
	assert t["repeat"] == {"frequency": 1, "period": 2, "periodUnit": "d"} and t["code"]["coding"][0]["code"] == "QOD"
	assert R.FREQUENCIES["NOCTE"].fhir_timing()["repeat"]["when"] == ["HS"]
	assert R.FREQUENCIES["STAT"].fhir_timing() == {"repeat": {"count": 1}}
