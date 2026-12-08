from datetime import datetime as dt
from decimal import Decimal

import pytest

from hmis.engine import inpatient as I


def statuses():
	return {n: I.BedStatus(n, occ, book, set(nxt)) for n, _c, occ, book, nxt in I.DEFAULT_BED_STATUSES}


def test_bed_transitions():
	s = statuses()
	I.check_bed_transition(s, "Vacant Clean", "Reserved")
	I.check_bed_transition(s, "Discharge Pending", "Occupied")  # reversal
	with pytest.raises(I.RuleStop):
		I.check_bed_transition(s, "Vacated Dirty", "Occupied")  # must be cleaned first
	with pytest.raises(I.RuleStop):
		I.check_bed_transition(s, "Occupied", "Nope")


def test_charge_days_midnight_with_transfer_and_half_day():
	stays = [I.Stay("General Ward", dt(2026, 12, 1, 19, 0), dt(2026, 12, 3, 10, 0)), I.Stay("ICU", dt(2026, 12, 3, 10, 0), None)]
	days = I.charge_days(stays, dt(2026, 12, 5, 9, 0), "Midnight", half_day_after=18)
	# Dec 1 half (after 18:00) ward; Dec 2 ward; Dec 3,4,5 ICU (room at end of day / discharge)
	assert days == {"General Ward": 1.5, "ICU": 3}
	days = I.charge_days(stays, dt(2026, 12, 5, 9, 0), "Midnight", half_day_after=None, discharge_half_day_before=12)
	assert days == {"General Ward": 2, "ICU": 2.5}


def test_charge_days_24h():
	stays = [I.Stay("Private", dt(2026, 12, 1, 10, 0), None)]
	assert I.charge_days(stays, dt(2026, 12, 2, 11, 0), "24h") == {"Private": 2}
	assert I.charge_days(stays, dt(2026, 12, 1, 12, 0), "24h") == {"Private": 1}


def test_auto_charges_once_and_daily_skip_sha():
	pol = {"ICU": [I.AutoCharge("OXYGEN", "Every day", 1), I.AutoCharge("ADMISSION-KIT", "Once per admission", 1)],
		"Ward": [I.AutoCharge("ADMISSION-KIT", "Once per admission", 1), I.AutoCharge("NURSING", "Every day", 1, skip_payer_kinds={"SHA"})]}
	todo = I.auto_charge_lines(pol, {"Ward": 2, "ICU": 1}, "CASH", {})
	assert ("ICU", "OXYGEN", 1, None) in todo and ("Ward", "NURSING", 2, None) in todo
	assert sum(1 for t in todo if t[1] == "ADMISSION-KIT") == 2  # computed for both; caller posts in order
	todo = I.auto_charge_lines(pol, {"Ward": 2, "ICU": 1}, "SHA", {("Ward", "ADMISSION-KIT"): 1, ("ICU", "OXYGEN"): 1})
	assert all(t[1] != "NURSING" for t in todo)  # covered by SHA per diem
	assert all(t[1] != "ADMISSION-KIT" for t in todo)  # once only
	assert todo == []


def test_money_gate():
	p = I.Purse(deposits=Decimal(10000), credit_limit=Decimal(0), cash_billed=Decimal(7000))
	assert I.money_gate(2000, 0, p).released
	r = I.money_gate(4000, 0, p)
	assert not r.released and r.state == "Waiting for Money"
	assert I.money_gate(4000, 3000, p).released  # insurer covers most
	assert I.money_gate(50000, 0, p, emergency=True).state == "Emergency Released"
	assert I.money_gate(1000, 1000, p, preauth_needed=True, preauth_ok=False).state == "Waiting for Preauth"
	assert not I.money_gate(1000, 1000, p, payer_within_limit=False).released
	assert "%" in (I.money_gate(1500, 0, p).warn or "")


def test_advance_rules_most_specific():
	rules = [{"visit_type": "IP", "amount": 20000, "credit_limit": 0},
		{"visit_type": "IP", "room_type": "Private", "amount": 50000},
		{"visit_type": "IP", "room_type": "Private", "payer_kind": "INSURER", "amount": 5000, "credit_limit": 100000},
		{"visit_type": "Daycare", "amount": 8000}]
	assert I.advance_due(rules, "IP", "Ward", "CASH")[0] == 20000
	assert I.advance_due(rules, "IP", "Private", "CASH")[0] == 50000
	assert I.advance_due(rules, "IP", "Private", "INSURER") == (Decimal("5000.00"), Decimal("100000.00"))
	assert I.advance_due(rules, "OP", None, "CASH")[0] == 0


def test_approvers_bands_and_maker_checker():
	rules = [I.ApproverRule("Credit Limit", 0, 50000, ["sup@x", "fin@x"]), I.ApproverRule("Credit Limit", 50000.01, 0, ["gm@x"])]
	assert I.pick_approvers(rules, "Credit Limit", 20000, "sup@x") == ["fin@x"]
	assert I.pick_approvers(rules, "Credit Limit", 900000, "billing@x") == ["gm@x"]
	with pytest.raises(I.RuleStop):
		I.pick_approvers(rules, "Credit Limit", 900000, "gm@x")
	with pytest.raises(I.RuleStop):
		I.pick_approvers(rules, "Discount", 10, "x")
	assert I.refund_needs_approval(10, 0) and not I.refund_needs_approval(10, 100) and I.refund_needs_approval(101, 100)


def test_mar_slots():
	s = I.mar_slots("BD", dt(2026, 12, 1, 10, 0), dt(2026, 12, 3, 9, 0))
	assert s == [dt(2026, 12, 1, 20), dt(2026, 12, 2, 8), dt(2026, 12, 2, 20), dt(2026, 12, 3, 8)]
	assert I.mar_slots("PRN", dt(2026, 12, 1), dt(2026, 12, 2)) == []
	assert I.mar_slots("STAT", dt(2026, 12, 1, 9), dt(2026, 12, 2)) == [dt(2026, 12, 1, 9)]
	assert len(I.mar_slots("ALTERNATE DAYS", dt(2026, 12, 1, 8), dt(2026, 12, 7, 8))) == 4
	assert I.mar_slots("OD", dt(2026, 12, 1, 7), dt(2026, 12, 1, 23), {"OD": ["09:30"]}) == [dt(2026, 12, 1, 9, 30)]
	with pytest.raises(I.RuleStop):
		I.mar_slots("Q2H?", dt(2026, 12, 1), dt(2026, 12, 2))


def test_return_balance_and_witness():
	assert I.return_balance(10, 6, 1) == 3
	assert I.return_balance(5, 6, 0) == 0
	assert I.needs_witness(True, False) and not I.needs_witness(False, False)


def test_note_amendment_rights():
	now = dt(2026, 12, 2, 12)
	assert I.can_edit_note("a", "a", dt(2026, 12, 2, 8), False, now, 24)[0]
	assert not I.can_edit_note("a", "b", dt(2026, 12, 2, 8), False, now, 24)[0]
	assert not I.can_edit_note("a", "a", dt(2026, 12, 2, 8), True, now, 24)[0]
	assert not I.can_edit_note("a", "a", dt(2026, 11, 30, 8), False, now, 24)[0]


def test_summary_rights_configurable():
	assert I.summary_rights({"Assistant Doctor"}, {"Assistant Doctor"}, {"Primary Consultant"}) == (True, False)
	assert I.summary_rights({"Ward Doctor"}, set(), {"Ward Doctor"}) == (True, True)
	assert I.summary_rights({"Referred Specialist"}, {"Assistant Doctor"}, {"Primary Consultant"}) == (False, False)


def test_discharge_ready_and_gate_pass():
	cl = [I.Clearance("Pharmacy", "Cleared"), I.Clearance("Lab", "Pending"), I.Clearance("Physio", "Pending", mandatory=False)]
	assert I.discharge_ready(cl, False) == ["Lab", "Discharge summary not signed"]
	f = I.GatePassFacts(balance_due=Decimal(0), bill_locked=True, fit_or_ama=True, summary_signed=True, wristband_removed=True)
	assert all(ok for _k, _l, ok in I.gate_pass_checklist(f))
	f.balance_due = Decimal(100)
	assert not dict((k, ok) for k, _l, ok in I.gate_pass_checklist(f))["payment"]
	d = I.GatePassFacts(bill_locked=True, summary_signed=True, wristband_removed=True, deceased=True)
	items = dict((k, ok) for k, _l, ok in I.gate_pass_checklist(d))
	assert items["fit"] and items["meds"] and not items["death"]
	assert [k for k, _l, _ok in I.gate_pass_checklist(f, enabled=["payment"])] == ["payment"]


def test_reversal_window():
	now = dt(2026, 12, 2, 12)
	assert I.can_reverse_discharge(None, now, 6, False)[0]
	assert not I.can_reverse_discharge(dt(2026, 12, 2, 10), now, 6, False)[0]
	assert I.can_reverse_discharge(dt(2026, 12, 2, 10), now, 6, True)[0]
	assert not I.can_reverse_discharge(dt(2026, 12, 1, 10), now, 6, True)[0]


def test_unknown_name():
	assert I.unknown_patient_name("Male", 30, 7) == ("Unknown", "Male ~30y 0007")
	assert I.unknown_patient_name(None, None, 12) == ("Unknown", "Unknown 0012")


def test_sharing_group_visit_type_visibility():
	from hmis.engine.access import Policy, RecordContext, SharingGroup, UserContext, decide

	g = SharingGroup("Medicine", {"Cardiology", "Internal Medicine"}, visit_types={"IP", "ER"})
	pol = Policy(sharing_groups=[g], allow_same_department=False)
	user = UserContext("dr@x", {"Physician"}, {"H"}, departments={"Cardiology"})
	now = dt(2026, 12, 8, 10)
	ip = RecordContext("HMIS Clinical Note", "P1", "H", department="Internal Medicine", visit_type="IP")
	op = RecordContext("Patient Encounter", "P1", "H", department="Internal Medicine", visit_type="OP")
	assert decide(user, ip, pol, now).allowed
	assert not decide(user, op, pol, now).allowed  # group not allowed to see OP
	user.care_patients.add("P1")
	assert decide(user, op, pol, now).allowed  # assigned / care team always sees
