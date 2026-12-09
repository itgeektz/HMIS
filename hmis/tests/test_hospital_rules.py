"""Hospital rules from hms_tz: off by default, enforced when switched on in HMIS Settings."""

import frappe
from frappe.utils import add_days, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()
RULES = ("auto_cancel_stale_appointments", "guard_appointment_cancellation", "block_discharge_unbilled", "masters_disable_not_delete")


class _IR(frappe._dict):
	"""Inpatient Record stand-in: status change seen by the validate hook."""

	def get_doc_before_save(self):
		return frappe._dict(status=self.old)


class TestHospitalRules(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		cls.dept = fx.department("Rules Medicine")
		cls.prac = fx.practitioner(fx.user(roles=("Physician",)), cls.dept)

	def tearDown(self):
		fx.settings_set(discharge_pending_orders="Off", **{r: 0 for r in RULES})

	def _appointment(self, time="09:00:00"):
		from hmis.api.visit import book_appointment_with_registration

		try:
			res = book_appointment_with_registration(fx.patient(), self.prac, nowdate(), time, fx.COMPANY, department=self.dept,
				appointment_type=fx.appointment_type())
		except frappe.ValidationError as e:
			self.skipTest(f"appointment rules on this version: {e}")
		return res["appointment"]

	def test_stale_appointments_cancelled_only_when_switched_on(self):
		from hmis.rules.hospital import cancel_stale_appointments, stale_appointments

		a, b = self._appointment("09:00:00"), self._appointment("09:30:00")
		for n in (a, b):
			frappe.db.set_value("Patient Appointment", n, {"appointment_date": add_days(nowdate(), -1), "status": "Open"})
		frappe.db.set_value("Patient Appointment", b, "ref_sales_invoice", "SINV-NOT-REAL")
		self.assertIn(a, stale_appointments())
		self.assertNotIn(b, stale_appointments())  # invoiced: left alone
		cancel_stale_appointments()
		self.assertEqual(frappe.db.get_value("Patient Appointment", a, "status"), "Open")  # switch off
		fx.settings_set(auto_cancel_stale_appointments=1)
		cancel_stale_appointments()
		self.assertEqual(frappe.db.get_value("Patient Appointment", a, "status"), "Cancelled")
		self.assertEqual(frappe.db.get_value("Patient Appointment", b, "status"), "Open")

	def test_cancellation_guard(self):
		from hmis.events.patient_appointment import update_status

		a = self._appointment("10:30:00")
		frappe.db.set_value("Patient Appointment", a, "ref_sales_invoice", "SINV-NOT-REAL")
		fx.settings_set(guard_appointment_cancellation=1)
		self.assertRaises(frappe.ValidationError, update_status, a, "Cancelled")
		fx.settings_set(guard_appointment_cancellation=0)
		update_status(a, "Cancelled")
		self.assertEqual(frappe.db.get_value("Patient Appointment", a, "status"), "Cancelled")

	def test_masters_disable_instead_of_delete_and_need_a_rate(self):
		from hmis.rules.hospital import billable_rate_required, no_delete_disable_instead

		tpl = frappe._dict(doctype="Lab Test Template", is_billable=1, lab_test_rate=0)
		no_delete_disable_instead(tpl)
		billable_rate_required(tpl)
		fx.settings_set(masters_disable_not_delete=1)
		self.assertRaises(frappe.ValidationError, no_delete_disable_instead, tpl)
		self.assertRaises(frappe.ValidationError, billable_rate_required, tpl)
		tpl.lab_test_rate = 500
		billable_rate_required(tpl)

	def test_discharge_rules(self):
		from hmis.rules.hospital import inpatient_record_validate

		ir = _IR(name="IP-NOT-REAL", patient="x", company=fx.COMPANY, status="Discharge Scheduled", old="Admission Scheduled",
			inpatient_occupancies=[frappe._dict(is_confirmed=1, invoiced=0, service_unit="Bed 1", idx=1)])
		self.assertRaises(frappe.ValidationError, inpatient_record_validate, ir)  # never admitted
		ir.update(status="Discharged", old="Discharge Scheduled")
		inpatient_record_validate(ir)  # switch off
		fx.settings_set(block_discharge_unbilled=1)
		self.assertRaises(frappe.ValidationError, inpatient_record_validate, ir)
		ir.insurance_subscription = "INS-1"
		inpatient_record_validate(ir)  # insured stays are billed to the payer
