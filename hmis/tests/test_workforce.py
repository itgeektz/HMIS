"""HRMS integration: employee sync, leave/shift availability, credentials, shift-bound access, fee share payout."""

import frappe
from frappe.utils import add_days, add_months, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestWorkforce(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		fx.holiday_list()
		fx.protect("Patient Encounter", "Vital Signs", "Patient Visit")
		cls.dept = fx.department("HMIS HR Medicine")
		fx.settings_set(require_icd11_on_submit=0, credential_check=1, block_appointments_on_leave=1, require_shift_for_appointments=0, shift_bound_department_access=0)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.hmis_ctx = {}

	def _doctor(self, credentials=()):
		u = fx.user()
		prac = fx.practitioner(u, self.dept)
		emp = fx.employee(u, "Doctor", self.dept, credentials=credentials)
		fx.link_practitioner(prac, emp.name)
		return u, prac, emp

	@staticmethod
	def _licence(valid_till):
		return {"credential_type": "Medical Practising Licence", "number": "MCT-1", "valid_till": valid_till, "verified": 1}

	def test_employee_sync_creates_and_disables_staff(self):
		u, prac, emp = self._doctor([self._licence(add_months(nowdate(), 12))])
		staff = frappe.get_doc("HMIS Clinical Staff", u)
		self.assertTrue(staff.enabled)
		self.assertEqual(staff.practitioner, prac)
		self.assertIn(fx.COMPANY, [r.company for r in staff.companies])
		self.assertIn(self.dept, [r.medical_department for r in staff.departments])
		self.assertEqual(frappe.db.get_value("Employee", emp.name, "hmis_practitioner"), prac)
		emp.reload()
		emp.status = "Left"
		emp.relieving_date = nowdate()
		emp.save(ignore_permissions=True)
		self.assertFalse(frappe.db.get_value("HMIS Clinical Staff", u, "enabled"))
		self.assertEqual(frappe.db.get_value("Healthcare Practitioner", prac, "status"), "Inactive")

	def _book(self, prac, date, time="10:00:00"):
		appt = frappe.get_doc(
			{
				"doctype": "Patient Appointment",
				"patient": fx.patient(),
				"practitioner": prac,
				"department": self.dept,
				"appointment_date": date,
				"appointment_time": time,
				"appointment_type": fx.appointment_type(),
				"company": fx.COMPANY,
				"duration": 15,
			}
		)
		if appt.meta.has_field("appointment_for"):
			appt.appointment_for = "Practitioner"
		appt.insert(ignore_permissions=True)
		return appt

	def test_appointment_blocked_on_approved_leave(self):
		_u, prac, emp = self._doctor([self._licence(add_months(nowdate(), 12))])
		day = add_days(nowdate(), 3)
		fx.approved_leave(emp.name, day, day)
		with self.assertRaises(frappe.ValidationError):
			self._book(prac, day)
		self._book(prac, add_days(nowdate(), 4))  # next day is fine

	def test_leave_approval_flags_booked_appointments(self):
		_u, prac, emp = self._doctor([self._licence(add_months(nowdate(), 12))])
		day = add_days(nowdate(), 6)
		appt = self._book(prac, day)
		fx.approved_leave(emp.name, day, day)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appt.name, "hmis_needs_reschedule"), 1)

	def test_require_shift_for_appointments(self):
		_u, prac, emp = self._doctor([self._licence(add_months(nowdate(), 12))])
		day = add_days(nowdate(), 2)
		fx.settings_set(require_shift_for_appointments=1)
		try:
			with self.assertRaises(frappe.ValidationError):
				self._book(prac, day, "09:00:00")
			fx.shift(emp.name, "08:00:00", "16:00:00", start_date=nowdate())
			self._book(prac, day, "09:00:00")
			with self.assertRaises(frappe.ValidationError):
				self._book(prac, day, "18:00:00")  # outside the shift
		finally:
			fx.settings_set(require_shift_for_appointments=0)

	def test_expired_licence_blocks_prescribing(self):
		_u, prac, _emp = self._doctor([self._licence(add_days(nowdate(), -10))])
		item = fx.stock_item()
		enc = fx.encounter(fx.patient(), prac, self.dept)
		enc.append("drug_prescription", fx.drug_row(item, qty=1))
		enc.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			enc.submit()

	def test_valid_licence_allows_prescribing(self):
		_u, prac, _emp = self._doctor([self._licence(add_months(nowdate(), 6))])
		enc = fx.encounter(fx.patient(), prac, self.dept)
		enc.append("drug_prescription", fx.drug_row(fx.stock_item(), qty=1))
		enc.save(ignore_permissions=True)
		enc.submit()
		self.assertEqual(enc.docstatus, 1)

	def test_expired_licence_removes_record_access(self):
		author_u, author_p, _ = self._doctor([self._licence(add_months(nowdate(), 6))])
		u, prac, emp = self._doctor([self._licence(add_months(nowdate(), 6))])
		pat = fx.patient()
		enc = fx.encounter(pat, author_p, self.dept)
		self.assertTrue(frappe.has_permission("Patient Encounter", "read", enc, user=u))  # same department
		emp.reload()
		emp.hmis_credentials[0].valid_till = add_days(nowdate(), -30)
		emp.save(ignore_permissions=True)
		frappe.local.hmis_ctx = {}
		self.assertFalse(frappe.has_permission("Patient Encounter", "read", enc, user=u))

	def test_shift_bound_nurse_access(self):
		_a, author_p, _ = self._doctor([self._licence(add_months(nowdate(), 6))])
		nurse = fx.user(roles=("HMIS Nurse", "Physician"))
		emp = fx.employee(nurse, "Nurse", self.dept, credentials=[{"credential_type": "Nursing Licence", "valid_till": add_months(nowdate(), 6), "verified": 1}])
		pat = fx.patient()
		enc = fx.encounter(pat, author_p, self.dept)
		fx.settings_set(shift_bound_department_access=1)
		try:
			frappe.local.hmis_ctx = {}
			self.assertFalse(frappe.has_permission("Patient Encounter", "read", enc, user=nurse))
			fx.shift(emp.name, "00:00:00", "23:59:00", start_date=add_days(nowdate(), -1))
			frappe.local.hmis_ctx = {}
			self.assertTrue(frappe.has_permission("Patient Encounter", "read", enc, user=nurse))
		finally:
			fx.settings_set(shift_bound_department_access=0)

	def test_fee_share_accrual_reversal_and_supplier_payout(self):
		from hmis.hr.fees import run_payout

		u, prac, _emp = self._doctor([self._licence(add_months(nowdate(), 6))])
		# visiting doctor paid by purchase invoice: no employee link, supplier set
		frappe.db.set_value("Healthcare Practitioner", prac, {"employee": None})
		sup = frappe.db.get_value("Supplier", {}) or frappe.get_doc({"doctype": "Supplier", "supplier_name": fx.uid("Dr Sup"), "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0})}).insert(ignore_permissions=True).name
		frappe.db.set_value("Healthcare Practitioner", prac, "supplier", sup)
		frappe.get_doc({"doctype": "HMIS Fee Share Rule", "rule_name": fx.uid("FS"), "company": fx.COMPANY, "practitioner": prac, "share_pct": 30}).insert(ignore_permissions=True)
		pat = fx.patient()
		v = fx.visit(pat, prac, self.dept)
		item = fx.stock_item()
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": frappe.db.get_value("Patient", pat, "customer"), "company": fx.COMPANY, "hmis_visit": v, "hmis_patient": pat, "hmis_payer_role": "Patient", "update_stock": 0})
		si.append("items", {"item_code": item, "qty": 1, "rate": 10000})
		si.set_missing_values()
		si.insert(ignore_permissions=True)
		si.submit()
		entry = frappe.get_all("HMIS Fee Share Entry", filters={"sales_invoice": si.name}, fields=["share_amount", "status", "supplier"])
		self.assertEqual(len(entry), 1)
		self.assertAlmostEqual(entry[0].share_amount, 3000)
		self.assertEqual(entry[0].status, "Accrued")
		payout_item = fx.uid("FEE")
		frappe.get_doc({"doctype": "Item", "item_code": payout_item, "item_name": payout_item, "item_group": frappe.db.get_value("Item Group", {"is_group": 0}), "stock_uom": "Nos", "is_stock_item": 0}).insert(ignore_permissions=True)
		fx.settings_set(fee_payout_item=payout_item)
		try:
			res = run_payout(fx.COMPANY)
		except frappe.ValidationError as e:
			self.skipTest(f"purchase invoice accounts not configured: {e}")
		self.assertTrue(res["purchase_invoice"])
		pi = frappe.get_doc("Purchase Invoice", res["purchase_invoice"][0])
		self.assertEqual(pi.supplier, sup)
		self.assertGreaterEqual(pi.items[0].rate, 3000)
		self.assertEqual(frappe.db.get_value("HMIS Fee Share Entry", {"sales_invoice": si.name}, "status"), "Paid")
		# cancelling a paid invoice creates a negative entry for the next run
		si.reload()
		si.cancel()
		neg = frappe.get_all("HMIS Fee Share Entry", filters={"sales_invoice": si.name, "status": "Accrued"}, pluck="share_amount")
		self.assertEqual(neg, [-3000.0])
