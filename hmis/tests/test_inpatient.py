"""Inpatient (IPD) end to end: admission and beds, emergency registration,
money gate and approvals, nursing forms and notes, medication chart, indent and
returns, discharge clearances, summary rights, bill lock, gate pass, reversal."""

import json
import re

import frappe
from frappe.utils import add_to_date, now_datetime

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


def ip_set(**values):
	s = frappe.get_single("HMIS IP Settings")
	s.update(values)
	s.flags.ignore_permissions = True
	s.save()
	frappe.local.hmis_ip = None


def _root_unit():
	return frappe.db.get_value("Healthcare Service Unit", {"is_group": 1, "parent_healthcare_service_unit": ["in", ["", None]]}, "name")


def unit_type(name, inpatient=1):
	if not frappe.db.exists("Healthcare Service Unit Type", name):
		frappe.get_doc({"doctype": "Healthcare Service Unit Type", "service_unit_type": name, "inpatient_occupancy": inpatient, "is_billable": 0}).insert(ignore_permissions=True)
	return name


def ward(name, room_type, beds=2, company=fx.COMPANY):
	if not frappe.db.exists("Healthcare Service Unit", {"healthcare_service_unit_name": name}):
		frappe.get_doc({"doctype": "Healthcare Service Unit", "healthcare_service_unit_name": name, "is_group": 1, "company": company,
			"parent_healthcare_service_unit": _root_unit()}).insert(ignore_permissions=True)
	parent = frappe.db.get_value("Healthcare Service Unit", {"healthcare_service_unit_name": name})
	out = []
	for i in range(beds):
		bn = f"{name} Bed {i + 1}"
		if not frappe.db.exists("Healthcare Service Unit", {"healthcare_service_unit_name": bn}):
			frappe.get_doc({"doctype": "Healthcare Service Unit", "healthcare_service_unit_name": bn, "is_group": 0, "company": company,
				"parent_healthcare_service_unit": parent, "service_unit_type": room_type, "inpatient_occupancy": 1}).insert(ignore_permissions=True)
		b = frappe.db.get_value("Healthcare Service Unit", {"healthcare_service_unit_name": bn})
		frappe.db.set_value("Healthcare Service Unit", b, {"hmis_bed_status": "Vacant Clean", "hmis_admission": None})
		out.append(b)
	return out


def child_warehouse(label, company=fx.COMPANY):
	abbr = frappe.db.get_value("Company", company, "abbr")
	name = f"{label} - {abbr}"
	if not frappe.db.exists("Warehouse", name):
		parent = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1})
		frappe.get_doc({"doctype": "Warehouse", "warehouse_name": label, "company": company, "parent_warehouse": parent}).insert(ignore_permissions=True)
	return name


def station(name, beds, ward_wh=None, pharm_wh=None):
	if frappe.db.exists("HMIS Nursing Station", name):
		frappe.delete_doc("HMIS Nursing Station", name, force=1, ignore_permissions=True)
	return frappe.get_doc({"doctype": "HMIS Nursing Station", "station_name": name, "company": fx.COMPANY, "warehouse": ward_wh,
		"pharmacy_warehouse": pharm_wh, "beds": [{"service_unit": b} for b in beds]}).insert(ignore_permissions=True).name


def last_code(ref_name):
	msg = frappe.get_all("HMIS Communication Log", filters={"reference_name": ref_name, "channel": ["in", ["SMS", "Email"]]}, pluck="message", order_by="creation desc", limit=1)
	return re.search(r"code: (\d{6})", msg[0]).group(1)


class TestInpatient(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.ip.seed import seed_all

		fx.company()
		seed_all()
		cls.dept = fx.department("HMIS IP Medicine")
		cls.u_doc = fx.user(roles=("Physician",))
		cls.u_asst = fx.user(roles=("Physician",))
		cls.u_nurse = fx.user(roles=("HMIS Nurse",))
		cls.u_nurse2 = fx.user(roles=("HMIS Nurse",))
		cls.u_bill = fx.user(roles=("HMIS Billing",))
		cls.u_fin = fx.user(roles=("HMIS Billing",))
		cls.u_pharm = fx.user(roles=("HMIS Pharmacist",))
		cls.doc = fx.practitioner(cls.u_doc, cls.dept)
		cls.asst = fx.practitioner(cls.u_asst, cls.dept)
		cls.rt_ward = unit_type("HMIS General Ward")
		cls.rt_icu = unit_type("HMIS ICU")
		cls.beds = ward("HMIS Ward A", cls.rt_ward, 3)
		cls.icu = ward("HMIS ICU A", cls.rt_icu, 1)
		cls.ward_wh = child_warehouse("HMIS Ward A Stock")
		cls.pharm_wh = child_warehouse("HMIS IP Pharmacy")
		cls.st = station("HMIS Station A", cls.beds, cls.ward_wh, cls.pharm_wh)
		cls.st_icu = station("HMIS Station ICU", cls.icu, cls.ward_wh, cls.pharm_wh)
		cls.room_item = fx.stock_item(fx.uid("ROOM"))
		cls.icu_item = fx.stock_item(fx.uid("ICUDAY"))
		cls.oxygen = fx.stock_item(fx.uid("OXY"))
		cls.kit = fx.stock_item(fx.uid("KIT"))
		for rt, item, rate in ((cls.rt_ward, cls.room_item, 3000), (cls.rt_icu, cls.icu_item, 20000)):
			if frappe.db.exists("HMIS Room Charge Policy", rt):
				frappe.delete_doc("HMIS Room Charge Policy", rt, force=1, ignore_permissions=True)
		frappe.get_doc({"doctype": "HMIS Room Charge Policy", "room_type": cls.rt_ward, "room_item": cls.room_item, "room_rate": 3000,
			"auto_charges": [{"item_code": cls.kit, "charge_mode": "Once per admission", "qty": 1, "rate": 500}]}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "HMIS Room Charge Policy", "room_type": cls.rt_icu, "room_item": cls.icu_item, "room_rate": 20000,
			"auto_charges": [{"item_code": cls.oxygen, "charge_mode": "Every day", "qty": 1, "rate": 1000, "skip_for_payers": "SHA"},
				{"item_code": cls.kit, "charge_mode": "Once per admission", "qty": 1, "rate": 500}]}).insert(ignore_permissions=True)
		frappe.db.delete("HMIS Advance Rule")
		frappe.get_doc({"doctype": "HMIS Advance Rule", "visit_type": "IP", "amount": 20000, "credit_limit": 0, "company": fx.COMPANY}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "HMIS Advance Rule", "visit_type": "IP", "room_type": cls.rt_icu, "amount": 100000, "company": fx.COMPANY}).insert(ignore_permissions=True)
		frappe.db.delete("HMIS Approver Rule")
		for t in ("Credit Limit", "Discount", "Refund", "Split", "Reversal"):
			frappe.get_doc({"doctype": "HMIS Approver Rule", "request_type": t, "min_amount": 0, "max_amount": 0, "company": fx.COMPANY,
				"approvers": [{"user": cls.u_fin}]}).insert(ignore_permissions=True)
		frappe.db.set_value("User", cls.u_fin, "mobile_no", "+254700000001")

	def setUp(self):
		frappe.set_user("Administrator")
		ip_set(money_gate_enabled=1, communication_dry_run=1, approval_by_otp=1, approval_by_sms=1, approval_by_email=1,
			refund_approval_above=0, split_approval_above=0, bill_on="Dispense", charge_day_boundary="Midnight", half_day_after_hour=18,
			summary_draft_roles="Primary Consultant\nAssistant Doctor", summary_sign_roles="Primary Consultant", emergency_release_hours=24,
			reversal_window_hours=6)
		for b in self.beds + self.icu:
			frappe.db.set_value("Healthcare Service Unit", b, {"hmis_bed_status": "Vacant Clean", "hmis_admission": None})

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------ helpers
	def _admit(self, bed=None, emergency=False, visit_payer=None):
		from hmis.ip import admission as A

		pat = fx.patient()
		v = fx.visit(pat, self.doc, self.dept)
		if emergency:
			frappe.db.set_value("Patient Visit", v, {"emergency": 1, "presentation_time": now_datetime()})
		adm = A.request_admission(pat, "Pneumonia", visit=v, admitting_practitioner=self.doc, consultant=self.doc, medical_department=self.dept)
		A.reserve_bed(adm, bed or self.beds[0])
		A.receive_at_ward(adm, scan=adm)
		return frappe.get_doc("HMIS Admission", adm)

	# ------------------------------------------------------------------ phase 1
	def test_admission_bed_flow_transfer_housekeeping(self):
		from hmis.ip import admission as A
		from hmis.ip import beds as B

		pat = fx.patient()
		adm = A.request_admission(pat, "Fever", admitting_practitioner=self.doc, company=fx.COMPANY)
		self.assertRaises(frappe.ValidationError, A.request_admission, pat, "again", company=fx.COMPANY)  # one open admission
		out = A.reserve_bed(adm, self.beds[0])
		self.assertEqual(out["advance_required"], 20000)
		self.assertEqual(B.status_of(self.beds[0]), "Reserved")
		self.assertRaises(frappe.ValidationError, A.reserve_bed, A.request_admission(fx.patient(), "x", company=fx.COMPANY), self.beds[0])
		self.assertRaises(frappe.ValidationError, A.receive_at_ward, adm, "WRONG-BAND")
		A.receive_at_ward(adm, scan=pat)
		d = frappe.get_doc("HMIS Admission", adm)
		self.assertEqual((d.status, B.status_of(self.beds[0]), d.nursing_station), ("Admitted", "Occupied", self.st))

		t = frappe.get_doc({"doctype": "HMIS Transfer Request", "admission": adm, "to_bed": self.icu[0], "reason": "Desaturating"}).insert(ignore_permissions=True)
		A.accept_transfer(t.name)
		d.reload()
		self.assertEqual((d.bed, d.room_type, d.nursing_station), (self.icu[0], self.rt_icu, self.st_icu))
		self.assertEqual(B.status_of(self.beds[0]), "Vacated Dirty")
		self.assertTrue(all(h.end for h in d.bed_history[:-1]) and not d.bed_history[-1].end)
		hk = frappe.get_value("HMIS Housekeeping Task", {"bed": self.beds[0], "status": "Open"})
		self.assertRaises(frappe.ValidationError, A.reserve_bed, A.request_admission(fx.patient(), "y", company=fx.COMPANY), self.beds[0])
		B.housekeeping(hk, "start")
		B.housekeeping(hk, "done")
		self.assertEqual(B.status_of(self.beds[0]), "Vacant Clean")
		board = B.bed_board(station=self.st_icu)
		self.assertEqual(board["beds"][0]["patient_name"], d.patient_name)

	def test_care_team_single_roles(self):
		from hmis.ip import admission as A

		d = self._admit()
		self.assertRaises(frappe.ValidationError, A.set_care_team, d.name, "Primary Consultant", self.asst)  # needs a reason
		A.set_care_team(d.name, "Primary Consultant", self.asst, reason="Handover to Dr B")
		A.set_care_team(d.name, "Assistant Doctor", self.doc)
		d.reload()
		active = {(m.role, m.practitioner) for m in d.care_team if m.active}
		self.assertIn(("Primary Consultant", self.asst), active)
		self.assertNotIn(("Primary Consultant", self.doc), active)

	def test_emergency_unknown_patient_and_identify(self):
		from hmis.ip import admission as A

		er = frappe.get_doc({"doctype": "HMIS Emergency Registration", "unknown_patient": 1, "sex": fx.gender("Male"), "approx_age": 30,
			"company": fx.COMPANY, "arrival_mode": "Police", "medico_legal": 1, "triage_level": "Red - Immediate"}).insert(ignore_permissions=True)
		p = frappe.get_doc("Patient", er.patient)
		self.assertTrue(p.first_name == "Unknown" and p.hmis_unknown)
		self.assertEqual(frappe.db.get_value("Patient Visit", er.visit, "emergency"), 1)
		A.identify_patient(er.name, "Juma", "Otieno", mobile="+254711000000")
		p.reload()
		self.assertEqual((p.first_name, p.hmis_unknown), ("Juma", 0))

	# ------------------------------------------------------------------ phase 2
	def test_money_gate_deposit_credit_approval_with_otp(self):
		from hmis.ip import billing as BL

		d = self._admit()
		item = fx.stock_item()
		self.assertRaises(BL.GateBlocked, BL.post_charge, d, item, 1, 5000, "Order")  # no advance
		BL.collect_deposit(d.name, 6000)
		BL.post_charge(d, item, 1, 5000, "Order")
		self.assertRaises(BL.GateBlocked, BL.post_charge, d, item, 1, 5000, "Order")  # 1000 left

		req = BL.request_approval("Credit Limit", 10000, "Awaiting insurer approval", d.name)
		log = frappe.get_all("HMIS Communication Log", filters={"reference_name": req}, fields=["channel", "status"])
		self.assertTrue(log and all(x.status == "Dry Run" for x in log))  # sandbox: nothing sent
		self.assertIn("SMS", {x.channel for x in log})
		self.assertRaises(frappe.PermissionError, BL.decide, req, 1, "000000")  # admin is not designated
		frappe.set_user(self.u_fin)
		self.assertRaises(frappe.ValidationError, BL.decide, req, 1, "000000")  # wrong code
		BL.decide(req, 1, last_code(req), "ok")
		frappe.set_user("Administrator")
		d.reload()
		self.assertEqual(d.credit_limit, 10000)
		BL.post_charge(d, item, 1, 5000, "Order")
		bill = BL.interim_bill(d.name)
		self.assertEqual((bill["patient_share"] >= 10000, bill["deposits"]), (True, 6000))

	def test_emergency_orders_skip_money_check(self):
		from hmis.ip import billing as BL

		d = self._admit(emergency=True)
		self.assertTrue(d.emergency)
		c = BL.post_charge(d, fx.stock_item(), 1, 90000, "Order")
		self.assertEqual(frappe.db.get_value("HMIS IP Charge", c, "gate_state"), "Emergency Released")

	def test_room_and_auto_charges_idempotent(self):
		from hmis.ip import billing as BL

		d = self._admit()
		start = add_to_date(now_datetime(), days=-2, as_datetime=True).replace(hour=10, minute=0)
		d.bed_history[0].start = start
		d.admitted_on = start
		d.save(ignore_permissions=True)
		BL.post_room_charges(d)
		BL.post_room_charges(d)  # twice: no duplicates
		rooms = frappe.get_all("HMIS IP Charge", filters={"admission": d.name, "source": "Room", "status": "Active"}, pluck="qty")
		self.assertEqual(sum(rooms), 3)  # day -2, day -1, today
		kits = frappe.get_all("HMIS IP Charge", filters={"admission": d.name, "item_code": self.kit, "status": "Active"}, pluck="qty")
		self.assertEqual(sum(kits), 1)

	def test_discount_and_payer_split_need_approval(self):
		from hmis.ip import billing as BL

		d = self._admit()
		BL.collect_deposit(d.name, 10000)
		c = BL.post_charge(d, fx.stock_item(), 1, 4000, "Order")
		req = BL.request_approval("Discount", 500, "Staff relative", d.name, charge=c)
		frappe.set_user(self.u_fin)
		BL.decide(req, 1, last_code(req))
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS IP Charge", c, "cash_share"), 3500)
		out = BL.change_line_payer(c, "Corporate:ACME", reason="Employer agreed")
		self.assertIn("approval", out)  # lowers the patient's share: needs approval
		frappe.set_user(self.u_fin)
		BL.decide(out["approval"], 1, last_code(out["approval"]))
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS IP Charge", c, "payer_key"), "Corporate:ACME")
		self.assertEqual(frappe.db.get_value("HMIS IP Charge", c, "cash_share"), 0)

	# ------------------------------------------------------------------ phase 3
	def test_forms_score_and_notes_amendment(self):
		from hmis.ip import clinical as C

		d = self._admit()
		forms = {f["template"] for f in C.forms_for("Nursing Station", d.patient, d.name)}
		self.assertTrue({"Morse Fall Scale", "Braden Scale"} <= forms)
		r = C.save_form("Morse Fall Scale", {"history": "Yes", "secondary": "Yes", "aid": "Furniture", "iv": "Yes", "gait": "Impaired", "mental": "Oriented to own ability"},
			admission=d.name)
		self.assertEqual((r["score"], r["band"]), (110, "High risk"))
		self.assertTrue(frappe.db.exists("HMIS Communication Log", {"channel": "Event", "subject": "form_alert", "reference_name": d.name}))

		frappe.set_user(self.u_doc)
		n = frappe.get_doc({"doctype": "HMIS Clinical Note", "note_type": "Ward Round", "admission": d.name, "subjective": "Better", "plan": "Continue"}).insert()
		n.plan = "Continue, step down"
		n.save()  # author, unsigned, in window
		C.sign_note(n.name)
		n.reload()
		n.plan = "changed after signing"
		self.assertRaises(frappe.ValidationError, n.save)
		a = C.add_addendum(n.name, "Chest X-ray reviewed", "Result came later")
		frappe.set_user(self.u_asst)
		n2 = frappe.get_doc("HMIS Clinical Note", a)
		n2.body = "not mine"
		self.assertRaises(frappe.ValidationError, n2.save)
		frappe.set_user("Administrator")
		hist = C.history(d.patient, doc_types=json.dumps(["Note", "Form"]))
		self.assertTrue({"Note", "Form"} <= {h["type"] for h in hist})
		frappe.set_user(self.u_doc)
		mine = C.history(d.patient, doc_types=json.dumps(["Note"]), author="mine")
		frappe.set_user("Administrator")
		self.assertTrue(mine and all(h["mine"] for h in mine))

	def test_referral_adds_specialist(self):
		from hmis.ip import clinical as C

		d = self._admit()
		r = frappe.get_doc({"doctype": "HMIS IP Referral", "admission": d.name, "to_practitioner": self.asst, "question": "Cardiology opinion"}).insert(ignore_permissions=True)
		frappe.set_user(self.u_asst)
		C.respond_referral(r.name, "Start beta blocker", co_manage=1)
		frappe.set_user("Administrator")
		d.reload()
		self.assertIn(("Referred Specialist", self.asst), {(m.role, m.practitioner) for m in d.care_team if m.active})

	# ------------------------------------------------------------------ phase 4
	def test_medication_chart_indent_returns(self):
		from hmis.ip import billing as BL
		from hmis.ip import medication as M

		d = self._admit()
		BL.collect_deposit(d.name, 50000)
		drug = fx.stock_item()
		frappe.db.set_value("Item", drug, "hmis_high_alert", 1)
		frappe.get_doc({"doctype": "Item Price", "item_code": drug, "price_list": frappe.db.get_single_value("Selling Settings", "selling_price_list"), "price_list_rate": 100}).insert(ignore_permissions=True)
		fx.receive(drug, 50, self.pharm_wh)
		start = now_datetime().replace(hour=7, minute=0, second=0, microsecond=0)
		frappe.set_user(self.u_doc)
		o = frappe.get_doc({"doctype": "HMIS IP Medication Order", "admission": d.name, "item_code": drug, "dose": 1, "frequency": "BD", "start": start, "duration_days": 2}).insert()
		frappe.set_user("Administrator")
		slots = frappe.get_all("HMIS MAR Entry", filters={"order": o.name}, fields=["name", "scheduled"], order_by="scheduled")
		self.assertEqual(len(slots), 4)

		ind = frappe.get_doc({"doctype": "HMIS IP Indent", "indent_type": "Patient", "admission": d.name, "nursing_station": d.nursing_station,
			"items": [{"item_code": drug, "order": o.name, "qty_requested": 4}]}).insert(ignore_permissions=True)
		self.assertEqual(ind.status, "Requested")
		frappe.set_user(self.u_pharm)
		M.verify_indent(ind.name)
		M.issue_indent(ind.name)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS IP Indent", ind.name, "status"), "Issued")
		self.assertEqual(sum(frappe.get_all("HMIS IP Charge", filters={"admission": d.name, "source": "Pharmacy"}, pluck="amount")), 400)

		frappe.set_user(self.u_nurse)
		self.assertRaises(frappe.ValidationError, M.administer, slots[0].name, "Given", scan="WRONG")
		self.assertRaises(frappe.ValidationError, M.administer, slots[0].name, "Given", scan=d.name)  # high-alert: witness
		M.administer(slots[0].name, "Given", scan=d.name, witness=self.u_nurse2)
		M.administer(slots[1].name, "Refused", reason="Vomiting")
		frappe.set_user("Administrator")
		win = M.return_window(d.name)
		self.assertEqual(win[0]["balance"], 3)
		ret = frappe.get_doc({"doctype": "HMIS IP Return", "admission": d.name, "items": [{"item_code": drug, "qty": 4}]})
		self.assertRaises(frappe.ValidationError, ret.insert, ignore_permissions=True)
		ret = frappe.get_doc({"doctype": "HMIS IP Return", "admission": d.name, "items": [{"item_code": drug, "qty": 3}]}).insert(ignore_permissions=True)
		frappe.set_user(self.u_pharm)
		M.accept_return(ret.name)
		frappe.set_user("Administrator")
		self.assertEqual(sum(frappe.get_all("HMIS IP Charge", filters={"admission": d.name, "item_code": drug, "status": "Active"}, pluck="amount")), 100)
		ts = M.t_sheet(d.name, start.date())
		self.assertEqual(ts[0]["given"], 1)

	# ------------------------------------------------------------------ phase 5
	def test_discharge_clearances_summary_lock_gatepass_reversal(self):
		from hmis.ip import admission as A
		from hmis.ip import beds as B
		from hmis.ip import billing as BL
		from hmis.ip import discharge as D

		d = self._admit()
		A.set_care_team(d.name, "Assistant Doctor", self.asst)
		BL.collect_deposit(d.name, 30000)
		BL.post_charge(d, fx.stock_item(), 1, 5000, "Order")
		st = D.initiate(d.name)
		self.assertEqual(B.status_of(d.bed), "Discharge Pending")
		self.assertTrue(st["clearances"] and "Discharge summary not signed" in st["missing"])
		self.assertRaises(frappe.ValidationError, D.lock_bill, d.name)
		ds = frappe.get_doc("HMIS Discharge Summary", st["summary"])
		for s in ds.sections:
			s.content = s.content or f"<p>{s.title} text</p>"
		frappe.set_user(self.u_asst)
		ds.save()  # assistant may draft
		self.assertRaises(frappe.PermissionError, D.sign_summary, ds.name)  # but not sign
		frappe.set_user(self.u_doc)
		D.sign_summary(ds.name)
		frappe.set_user("Administrator")
		for c in st["clearances"]:
			if frappe.db.get_value("HMIS Discharge Clearance", c.name, "status") == "Pending":
				D.clear(c.name, "ok") if c.mandatory else D.clear(c.name, "n/a", waive=1)
		self.assertEqual(D.status(d.name)["status"], "Ready for Billing")
		D.lock_bill(d.name)
		self.assertRaises(frappe.ValidationError, BL.post_charge, frappe.get_doc("HMIS Admission", d.name), fx.stock_item(), 1, 10, "Manual", gated=False)
		self.assertRaises(frappe.ValidationError, D.issue_gate_pass, d.name, 1)  # refund pending (advance > bill)
		frappe.get_single("HMIS Finance Settings").db_set("refund_approval_above", 0)  # every refund needs approval
		frappe.clear_document_cache("HMIS Finance Settings", "HMIS Finance Settings")
		out = BL.raise_refund(d.name)
		self.assertEqual(out["status"], "Awaiting Approval")
		self.assertEqual(BL.raise_refund(d.name)["refund"], out["refund"])  # asking again shows the same refund
		frappe.set_user(self.u_fin)
		BL.decide(out["approval"], 1, last_code(out["approval"]))
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS Refund", out["refund"], "status"), "Paid")  # approval pays it out
		self.assertRaises(frappe.ValidationError, D.issue_gate_pass, d.name, 0)  # wristband not removed
		gp = D.issue_gate_pass(d.name, 1)
		D.scan_gate_pass(gp)
		d.reload()
		self.assertEqual((d.status, B.status_of(d.bed)), ("Discharged", "Vacated Dirty"))

		self.assertRaises(frappe.ValidationError, D.reverse, d.name, "Collapsed at the gate")  # after gate pass: needs approval
		req = BL.request_approval("Reversal", 0, "Collapsed at the gate", d.name)
		frappe.set_user(self.u_fin)
		BL.decide(req, 1, last_code(req))
		frappe.set_user("Administrator")
		D.reverse(d.name, "Collapsed at the gate", approval=req)
		d.reload()
		self.assertEqual((d.status, d.bill_locked, B.status_of(d.bed), d.reversals), ("Admitted", 0, "Occupied", 1))

	def test_print_formats_and_worklists_render(self):
		from hmis.ip import api, billing as BL, beds as B
		from hmis.ip import discharge as D

		d = self._admit()
		BL.collect_deposit(d.name, 1000)
		BL.post_charge(d, fx.stock_item(), 1, 500, "Order")
		render = lambda pf, dt, n: frappe.render_template(frappe.db.get_value("Print Format", pf, "html"), {"doc": frappe.get_doc(dt, n)})  # noqa: E731
		html = render("HMIS Wristband", "HMIS Admission", d.name)
		self.assertIn(d.name, html)
		self.assertIn(frappe.db.get_value("Patient", d.patient, "patient_name"), html)
		bill = render("HMIS Interim Bill", "HMIS Admission", d.name)
		self.assertIn("Interim Bill", bill)
		wl = api.station_worklist(self.st)
		self.assertIn(d.name, [p.name for p in wl["patients"]])
		self.assertTrue(B.bed_board()["beds"])
		D.initiate(d.name)
		self.assertIn(d.name, [p.name for p in api.station_worklist(self.st)["discharges"]])
		from hmis.ip.seed import seed_all

		seed_all()  # idempotent

	def test_ipd_lab_order_reaches_ward_view_and_reversal_cancels(self):
		from hmis.ip.billing import post_charge, reverse_charge
		from hmis.lab.collection import worklist
		from hmis.lab.seed import seed
		from hmis.tests.test_laboratory import _template

		seed()
		was = frappe.db.get_single_value("HMIS Lab Settings", "enabled")
		frappe.db.set_single_value("HMIS Lab Settings", "enabled", 1)
		try:
			tpl = _template("T-IPD-CBC", "Whole Blood", "EDTA", dept=self.dept)
			item = frappe.db.get_value("Lab Test Template", tpl, "item")
			adm = self._admit()
			station = adm.nursing_station or frappe.db.get_value("HMIS Admission", adm.name, "nursing_station")
			cp = "IPD Lab " + (station or "ward")
			if not frappe.db.exists("HMIS Collection Point", cp):
				frappe.get_doc({"doctype": "HMIS Collection Point", "collection_point": cp, "company": adm.company, "kind": "IPD Ward",
					"nursing_station": station}).insert(ignore_permissions=True)
			charge = post_charge(adm, item, source="Order", gated=False)
			req = frappe.get_all("HMIS Lab Request", filters={"ip_charge": charge}, fields=["name", "admission", "collection_point", "status"])
			self.assertEqual(len(req), 1)
			self.assertEqual((req[0].admission, req[0].status), (adm.name, "Awaiting Sample"))
			if station:
				self.assertEqual(req[0].collection_point, cp)
				self.assertIn(req[0].name, [r.name for r in worklist(cp, "IPD Ward")["requests"]])
			reverse_charge(charge, "ordered by mistake")
			self.assertEqual(frappe.db.get_value("HMIS Lab Request", req[0].name, "status"), "Cancelled")
		finally:
			frappe.db.set_single_value("HMIS Lab Settings", "enabled", was or 0)
