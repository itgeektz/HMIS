"""Tanzania pack (hms_tz / NHIF) and the regency workflow are off unless switched on, and the pack
only acts for companies in Tanzania."""

import frappe

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestTanzaniaPack(Base):
	def tearDown(self):
		frappe.db.set_single_value("HMIS Settings", {"tanzania_pack": 0, "regency_workflow": 0})

	def test_handlers_are_registered_through_the_gate(self):
		from hmis.tz import pack
		from hmis.tz.gate import name_for

		hooks = frappe.get_hooks("doc_events")["Patient Encounter"]["validate"]
		self.assertIn("hmis.tz.gate." + name_for(pack.DOC_EVENTS["Patient Encounter"]["validate"]), hooks)
		self.assertTrue(callable(frappe.get_attr("hmis.tz.gate." + name_for(pack.DOC_EVENTS["Patient Encounter"]["validate"]))))
		self.assertTrue(frappe.db.exists("DocType", "NHIF Patient Claim"))

	def test_gate_respects_switch_and_country(self):
		from hmis.tz.gate import applies

		fx.company()
		doc = frappe._dict(company=fx.COMPANY)
		self.assertFalse(applies(doc))
		frappe.db.set_single_value("HMIS Settings", "tanzania_pack", 1)
		self.assertFalse(applies(doc))  # company is not in Tanzania
		country = frappe.db.get_value("Company", fx.COMPANY, "country")
		frappe.db.set_value("Company", fx.COMPANY, "country", "Tanzania")
		frappe.clear_cache(doctype="Company")
		try:
			self.assertTrue(applies(doc))
		finally:
			frappe.db.set_value("Company", fx.COMPANY, "country", country)
			frappe.clear_cache(doctype="Company")

	def test_skipped_handler_does_nothing(self):
		from hmis.tz import pack
		from hmis.tz.gate import name_for

		wrapper = frappe.get_attr("hmis.tz.gate." + name_for(pack.DOC_EVENTS["Patient"]["validate"]))
		self.assertIsNone(wrapper(frappe._dict(doctype="Patient"), "validate"))  # pack off: TZ patient rules not run

	def test_regency_warehouse_comes_from_company_settings(self):
		from hmis.regency.api.patient_encounter import encounter_warehouse

		fx.company()
		wh = frappe.db.get_value("Warehouse", {"company": fx.COMPANY, "is_group": 0})
		if not frappe.db.exists("HMIS Company Settings", fx.COMPANY):
			frappe.get_doc({"doctype": "HMIS Company Settings", "company": fx.COMPANY}).insert(ignore_permissions=True)
		frappe.db.set_value("HMIS Company Settings", fx.COMPANY, {"opd_cash_warehouse": wh, "opd_insurance_warehouse": None, "ipd_warehouse": None})
		self.assertEqual(encounter_warehouse(frappe._dict(company=fx.COMPANY)), wh)
		self.assertEqual(encounter_warehouse(frappe._dict(company=fx.COMPANY, insurance_subscription="X")), wh)  # falls back to cash

	def test_every_pack_handler_and_helper_resolves(self):
		from hmis.tz import gate, pack

		for path in list(gate.handler_paths()) + list(pack.JINJA) + ["hmis.tz.appointment.get_availability_data", "hmis.tz.appointment.get_appointment_item",
			"hmis.tz.appointment.check_payment_fields_reqd", "hmis.tz.patient.create_customer", "hmis.tz.patient.get_patient_detail"]:
			self.assertTrue(callable(frappe.get_attr(path)), path)
