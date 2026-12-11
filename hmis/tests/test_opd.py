"""OPD end to end: walk-in registration with the consultation fee paid at the desk, vitals, consultation
with diagnosis, lab and drug orders, visit bill and payment, lab requests from the bill, pharmacy dispense,
closing the visit; fee on the visit bill, free follow-up, cancel rules and the OPD desk."""

import frappe
from frappe.utils import add_days, nowdate

from hmis import compat
from hmis.tests import fixtures as fx
from hmis.tests.test_laboratory import _template

Base = compat.get_test_base()


class TestOPD(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.lab.seed import seed

		fx.company()
		fx.holiday_list()
		seed()
		frappe.db.set_value("Company", fx.COMPANY, "hmis_lab_branch_code", "OPD")
		cls.dept = fx.department("HMIS OPD General")
		cls.wh = fx.warehouse()
		fx.company_settings(opd_cash_warehouse=cls.wh, opd_insurance_warehouse=cls.wh, ipd_warehouse=cls.wh)
		cls.u_doc = fx.user()
		cls.u_desk = fx.user(roles=("HMIS Front Desk",))
		cls.u_nurse = fx.user(roles=("HMIS Nurse",))
		cls.prac = fx.practitioner(cls.u_doc, cls.dept)
		fx.staff(cls.u_desk, "Front Desk", [fx.COMPANY], [cls.dept])
		fx.staff(cls.u_nurse, "Nurse", [fx.COMPANY], [cls.dept])
		cls.fee_item = fx.stock_item(fx.uid("CONS"))
		frappe.db.set_value("Item", cls.fee_item, "is_stock_item", 0)
		frappe.db.set_value("Healthcare Practitioner", cls.prac, {"op_consulting_charge_item": cls.fee_item, "op_consulting_charge": 1500})
		cls.drug = fx.stock_item(fx.uid("DRUG"))
		fx.receive(cls.drug, 50, cls.wh)
		pl = frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value("Price List", {"selling": 1, "enabled": 1})
		if not frappe.db.exists("Item Price", {"item_code": cls.drug, "price_list": pl}):
			frappe.get_doc({"doctype": "Item Price", "item_code": cls.drug, "price_list": pl, "price_list_rate": 20}).insert(ignore_permissions=True)
		s = frappe.get_single("HMIS Lab Settings")
		s.update({"enabled": 1, "sample_number_mode": "Default", "lab_test_prefix": "LT-", "lab_test_date_format": "YYMMDD", "lab_test_seq_len": 5})
		s.flags.ignore_permissions = True
		s.save()
		cls.cbc = _template("T-OPD-CBC", "Whole Blood", "EDTA", dept=cls.dept)
		cls.sp = "HMIS OPD Reception"
		if not frappe.db.exists("HMIS Service Point", cls.sp):
			frappe.get_doc({"doctype": "HMIS Service Point", "service_point_name": cls.sp, "company": fx.COMPANY, "token_prefix": "OP", "enabled": 1,
				"medical_department": cls.dept}).insert(ignore_permissions=True)

	def setUp(self):
		frappe.set_user("Administrator")
		fx.settings_set(require_vitals_before_consultation=1, require_icd11_on_submit=0, credential_check=0, auto_create_dispense=1,
			opd_consultation_billing="At registration", free_follow_up_days=0, auto_close_opd_visits=1, min_shelf_days=0)

	def tearDown(self):
		frappe.set_user("Administrator")

	def _walk_in(self, collect=1, **kw):
		from hmis.api import opd

		frappe.set_user(self.u_desk)
		out = opd.register_walk_in(fx.COMPANY, practitioner=self.prac, service_point=self.sp, collect_fee=collect, mode_of_payment="Cash",
			patient_data=frappe.as_json({"first_name": fx.uid("Walk"), "sex": fx.gender("Female"), "dob": "1990-01-01", "mobile": "+254700000999"}), **kw)
		frappe.set_user("Administrator")
		return out

	def _vitals(self, visit):
		v = frappe.get_doc("Patient Visit", visit)
		vs = frappe.get_doc({"doctype": "Vital Signs", "patient": v.patient, "company": fx.COMPANY, "signs_date": nowdate(), "signs_time": "09:00:00",
			"temperature": "37.0", "pulse": "80", "respiratory_rate": "16", "bp_systolic": "120", "bp_diastolic": "80", "hmis_spo2": 98, "hmis_visit": visit})
		vs.insert(ignore_permissions=True)
		vs.submit()

	def _consult(self, visit, lab=True, drug=True):
		from hmis.api.visit import start_encounter

		enc = frappe.get_doc("Patient Encounter", start_encounter(visit))
		if lab:
			enc.append("lab_test_prescription", {"lab_test_code": self.cbc})
		if drug:
			enc.append("drug_prescription", fx.drug_row(self.drug, qty=6))
		enc.flags.hmis_skip_checks = True
		enc.save(ignore_permissions=True)
		enc.submit()
		return enc

	def test_walk_in_to_closed_visit(self):
		from hmis.api import opd

		out = self._walk_in()
		v = frappe.get_doc("Patient Visit", out["visit"])
		self.assertTrue(out["token"] and out["invoice"])
		self.assertEqual((v.status, v.consultation_fee_status), ("Awaiting Vitals", "Paid"))
		self.assertEqual(frappe.db.get_value("Sales Invoice", out["invoice"], ["docstatus", "outstanding_amount"]), (1, 0))
		self.assertRaises(frappe.ValidationError, opd.bill_consultation, v.name)  # already billed

		self._vitals(v.name)
		self.assertEqual(frappe.db.get_value("Patient Visit", v.name, "status"), "Ready for Consultation")
		enc = self._consult(v.name)
		self.assertEqual(frappe.db.get_value("Patient Visit", v.name, "status"), "Orders Pending")
		self.assertTrue(frappe.db.exists("HMIS Dispense", {"encounter": enc.name}))

		bills = opd.bill_visit(v.name)
		si = frappe.get_doc("Sales Invoice", bills["patient_invoice"])
		self.assertNotIn(self.fee_item, [i.item_code for i in si.items])  # paid at registration
		self.assertEqual(len(si.items), 2)
		opd.collect_payment(si.name, "Cash", reference_no="QWE123RTY")
		self.assertEqual(frappe.db.get_value("Sales Invoice", si.name, "outstanding_amount"), 0)
		self.assertTrue(frappe.db.exists("HMIS Lab Request", {"bill": si.name}))  # the lab sees the paid test

		d = frappe.get_doc("HMIS Dispense", {"encounter": enc.name})
		d.submit()
		frappe.set_user(self.u_nurse)
		res = opd.complete_visit(v.name)
		frappe.set_user("Administrator")
		self.assertEqual((res["status"], res["warnings"]), ("Completed", []))
		v.reload()
		self.assertEqual((v.status, v.completed_by), ("Completed", self.u_nurse))
		row = next(r for r in opd.desk(fx.COMPANY)["visits"] if r.name == v.name)
		self.assertEqual((row.bill, row.dispense), ("Paid", "Dispensed"))

	def test_fee_on_visit_bill_when_not_collected(self):
		from hmis.api import opd

		out = self._walk_in(collect=0)
		v = frappe.get_doc("Patient Visit", out["visit"])
		self.assertEqual(v.consultation_fee_status, "To Collect")
		self.assertRaises(frappe.ValidationError, opd.complete_visit, v.name)  # not seen yet
		self._vitals(v.name)
		self._consult(v.name, lab=False)
		si = frappe.get_doc("Sales Invoice", opd.bill_visit(v.name)["patient_invoice"])
		self.assertEqual(si.items[0].item_code, self.fee_item)
		self.assertEqual(si.items[0].rate, 1500)
		self.assertEqual(frappe.db.get_value("Patient Visit", v.name, "consultation_fee_status"), "On Visit Bill")
		res = opd.complete_visit(v.name)
		self.assertTrue(res["warnings"])  # draft bill flagged, not blocked

	def test_free_follow_up_and_cancel_rules(self):
		from hmis.api import opd

		fx.settings_set(free_follow_up_days=7)
		first = self._walk_in()
		pat = first["patient"]
		frappe.db.set_value("Patient Visit", first["visit"], {"visit_date": add_days(nowdate(), -3), "status": "Completed"})
		frappe.set_user(self.u_desk)
		again = opd.register_walk_in(fx.COMPANY, practitioner=self.prac, patient=pat, service_point=self.sp)
		self.assertRaises(frappe.ValidationError, opd.register_walk_in, fx.COMPANY, practitioner=self.prac, patient=pat, service_point=self.sp)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Patient Visit", again["visit"], "consultation_fee_status"), "Free Follow-up")
		self.assertRaises(frappe.ValidationError, opd.cancel_visit, again["visit"], "")
		opd.cancel_visit(again["visit"], "Patient left")
		self.assertEqual(frappe.db.get_value("Patient Visit", again["visit"], "status"), "Cancelled")
		paid = self._walk_in()
		self.assertRaises(frappe.ValidationError, opd.cancel_visit, paid["visit"], "changed mind")  # fee paid: refund first

	def test_auto_close_previous_days(self):
		from hmis.api import opd

		out = self._walk_in()
		self._vitals(out["visit"])
		self._consult(out["visit"], lab=False, drug=False)
		self.assertEqual(frappe.db.get_value("Patient Visit", out["visit"], "status"), "Completed")  # no orders: done at submit
		out2 = self._walk_in()
		self._vitals(out2["visit"])
		self._consult(out2["visit"], lab=False)
		frappe.db.set_value("Patient Visit", out2["visit"], "visit_date", add_days(nowdate(), -1))
		opd.auto_close_visits()
		self.assertEqual(frappe.db.get_value("Patient Visit", out2["visit"], "status"), "Completed")

	def test_desk_permissions(self):
		from hmis.api import opd

		outsider = fx.user(roles=("HMIS Lab Technologist",))
		frappe.set_user(outsider)
		self.assertRaises(frappe.PermissionError, opd.desk, fx.COMPANY)
		self.assertRaises(frappe.PermissionError, opd.register_walk_in, fx.COMPANY)
