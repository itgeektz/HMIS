import frappe

from hmis import compat
from hmis.constants import ROLES
from hmis.engine.billing import BillLine, split
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestInstall(Base):
	def test_roles_created(self):
		for role in ROLES:
			self.assertTrue(frappe.db.exists("Role", role), role)

	def test_custom_fields_present(self):
		for dt, field in (
			("Patient", "hmis_restricted"),
			("Patient Encounter", "hmis_icd11_diagnoses"),
			("Vital Signs", "hmis_news2_score"),
			("Sales Invoice", "hmis_payer_role"),
			("Drug Prescription", "hmis_payer"),
		):
			self.assertTrue(frappe.get_meta(dt).has_field(field), f"{dt}.{field}")

	def test_settings_seeded(self):
		s = frappe.get_single("HMIS Settings")
		protected = {r.document_type for r in s.protected_doctypes}
		self.assertIn("Patient Encounter", protected)
		self.assertTrue(s.vital_ranges)

	def test_icd11_standard(self):
		if compat.doctype_exists("Medical Code Standard") and frappe.db.table_exists("Medical Code Standard"):
			self.assertTrue(frappe.db.exists("Medical Code Standard", "ICD-11"))
		elif compat.doctype_exists("Code System"):
			self.assertTrue(frappe.db.exists("Code System", "ICD-11"))

	def test_icd11_local_lookup(self):
		from hmis.api.icd11 import ensure_standard, lookup_title, search, store

		ensure_standard()
		st = store()
		if not st:
			self.skipTest("no code table")
		if not frappe.db.exists(st.doctype, {st.code: "5A11", st.system_field: "ICD-11"}):
			frappe.get_doc({"doctype": st.doctype, st.system_field: "ICD-11", st.code: "5A11", st.title: "Type 2 diabetes mellitus"}).insert(ignore_permissions=True)
		self.assertEqual(lookup_title("5A11"), "Type 2 diabetes mellitus")
		self.assertEqual(search("diabetes")[0]["code"], "5A11")

	def test_compat_detects_version(self):
		self.assertIn(compat.FRAPPE_MAJOR, (14, 15, 16, 17))


class TestPayerRules(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()

	def test_plan_validation(self):
		with self.assertRaises(frappe.ValidationError):
			fx.plan(rules=[{"applies_to_type": "Order Type", "applies_to": "Massage"}])
		with self.assertRaises(frappe.ValidationError):
			fx.plan(default_coverage_pct=150)

	def test_policy_must_match_visit_patient(self):
		a, b = fx.patient(), fx.patient()
		pol = fx.policy(a, fx.plan(mode="Exclusion"))
		with self.assertRaises(frappe.ValidationError):
			fx.visit(b, payer_type="Insurance", policy_name=pol)

	def test_payer_invoice_flags_uncovered_lines(self):
		from hmis.events.sales_invoice import _payer_issues

		item_cov, item_unc = fx.stock_item(), fx.stock_item()
		pat = fx.patient()
		plan = fx.plan(rules=[{"applies_to_type": "Item", "applies_to": item_cov}], mode="Inclusion")
		pol = fx.policy(pat, plan)
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": frappe.db.get_value("HMIS Payer Plan", plan, "payer"), "company": fx.COMPANY, "hmis_payer_role": "Payer", "hmis_patient": pat, "hmis_patient_policy": pol})
		si.append("items", {"item_code": item_cov, "qty": 1, "rate": 100})
		si.append("items", {"item_code": item_unc, "qty": 1, "rate": 50})
		for i, row in enumerate(si.items, 1):
			row.idx = i
		issues = _payer_issues(si)
		self.assertEqual([row.item_code for row, _r in issues], [item_unc])

	def test_split_conserves_totals(self):
		res = split([BillLine("A", 2, 1000, "Split", 80, copay_amount=100), BillLine("B", 1, 500, "Patient")], remaining_limit=1000)
		self.assertEqual(float(res.payer_total + res.patient_total), 2500.0)
		self.assertEqual(float(res.payer_total), 1000.0)
