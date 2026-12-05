import frappe
from frappe.utils import nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestEMRQueueBilling(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		fx.protect("Patient Encounter", "Vital Signs", "Patient Visit")
		cls.dept = fx.department("HMIS EMR Dept")
		cls.other = fx.department("HMIS EMR Other")
		cls.u_doc = fx.user()
		cls.u_other = fx.user()
		cls.prac = fx.practitioner(cls.u_doc, cls.dept)
		fx.practitioner(cls.u_other, cls.other)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_emr_single_view_and_hidden_count(self):
		from hmis.api.emr import get_patient_emr

		pat = fx.patient()
		enc = fx.encounter(pat, self.prac, self.dept)
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "BA00.Z", "diagnosis_title": "Essential hypertension"})
		enc.save(ignore_permissions=True)
		frappe.local.hmis_ctx = {}
		frappe.set_user(self.u_doc)
		mine = get_patient_emr(pat)
		frappe.set_user("Administrator")
		self.assertEqual([e["name"] for e in mine["encounters"]], [enc.name])
		self.assertEqual(mine["problems"][0]["icd11_code"], "BA00.Z")
		self.assertFalse(mine["hidden"])
		frappe.local.hmis_ctx = {}
		frappe.set_user(self.u_other)
		theirs = get_patient_emr(pat)
		frappe.set_user("Administrator")
		self.assertEqual(theirs["encounters"], [])
		self.assertEqual(theirs["hidden"].get("Patient Encounter"), 1)
		self.assertTrue(theirs["can_break_glass"])
		self.assertTrue(frappe.db.exists("Medical Record Access Log", {"user": self.u_doc, "action": "EMR View", "patient": pat}))

	def test_live_order_check_endpoint(self):
		from hmis.api.orders import check_encounter

		item = fx.stock_item()
		pat = fx.patient()
		enc = frappe.new_doc("Patient Encounter")
		enc.update({"patient": pat, "practitioner": self.prac, "company": fx.COMPANY, "encounter_date": nowdate()})
		enc.append("drug_prescription", fx.drug_row(item, qty=3))
		res = check_encounter(enc.as_dict())
		self.assertEqual(res["lines"][0]["item_code"], item)
		self.assertEqual(res["lines"][0]["payer"], "Patient")

	def test_call_next_respects_queue(self):
		from hmis.api.token import call_next, desk_check_in, issue_token, register_patient

		s = frappe.get_single("HMIS Settings")
		s.require_vitals_before_consultation = 0
		s.save(ignore_permissions=True)
		sp = fx.service_point()
		first = issue_token(sp, provisional_name="First")
		second = issue_token(sp, provisional_name="Second")
		desk_check_in(first["name"])
		desk_check_in(second["name"])
		register_patient(second["name"], patient=fx.patient())
		register_patient(first["name"], patient=fx.patient())
		called = call_next(sp)
		self.assertEqual(called["name"], first["name"])  # arrived first
		visit = frappe.db.get_value("HMIS Queue Token", first["name"], "visit")
		self.assertEqual(frappe.db.get_value("Patient Visit", visit, "status"), "In Consultation")
		s.require_vitals_before_consultation = 1
		s.save(ignore_permissions=True)

	def test_split_invoices_for_insured_visit(self):
		from hmis.api.billing import make_split_invoices, preview_split

		covered, uncovered = fx.stock_item(), fx.stock_item()
		pl = frappe.db.get_value("Price List", {"selling": 1, "enabled": 1})
		for code, rate in ((covered, 1000), (uncovered, 400)):
			frappe.get_doc({"doctype": "Item Price", "item_code": code, "price_list": pl, "price_list_rate": rate}).insert(ignore_permissions=True)
		plan = fx.plan(rules=[{"applies_to_type": "Item", "applies_to": covered, "override_coverage": 1, "coverage_pct": 80}], mode="Inclusion", price_list=pl)
		pat = fx.patient()
		pol = fx.policy(pat, plan)
		visit = fx.visit(pat, self.prac, self.dept, payer_type="Insurance", policy_name=pol)
		enc = fx.encounter(pat, self.prac, self.dept, hmis_visit=visit)
		enc.append("drug_prescription", fx.drug_row(covered, qty=2))
		enc.append("drug_prescription", fx.drug_row(uncovered, qty=1))
		enc.save(ignore_permissions=True)
		frappe.db.set_value("Patient Visit", visit, "encounter", enc.name)
		prev = preview_split(visit)
		self.assertEqual(prev["payer_total"], 1600.0)  # 2 x 1000 x 80%
		self.assertEqual(prev["patient_total"], 400.0 + 400.0)  # co-insurance + uncovered
		try:
			out = make_split_invoices(visit)
		except frappe.ValidationError as e:  # accounting setup differs by version/company
			self.skipTest(f"invoice creation needs accounts on this site: {e}")
		payer_inv = frappe.get_doc("Sales Invoice", out["payer_invoice"])
		patient_inv = frappe.get_doc("Sales Invoice", out["patient_invoice"])
		self.assertEqual(payer_inv.hmis_payer_role, "Payer")
		self.assertAlmostEqual(payer_inv.total, 1600.0)
		self.assertAlmostEqual(patient_inv.total, 800.0)
		self.assertEqual(frappe.db.get_value("Patient Visit", visit, "payer_invoice"), payer_inv.name)
