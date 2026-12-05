"""Appointment ⇄ visit, vitals → NEWS2 → doctor, ICD-11 rules and order checks on a live site."""

import json

import frappe
from frappe.utils import nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestClinicalFlow(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		cls.dept = fx.department("HMIS General OPD")
		cls.doc_user = fx.user()
		cls.prac = fx.practitioner(cls.doc_user, cls.dept)

	def test_vitals_submit_scores_news2_and_advances_visit(self):
		p = fx.patient(dob="1960-05-05")
		v = fx.visit(p, self.prac, self.dept, status="Awaiting Vitals")
		vs = frappe.get_doc(
			{
				"doctype": "Vital Signs",
				"patient": p,
				"company": fx.COMPANY,
				"signs_date": nowdate(),
				"signs_time": "09:00:00",
				"temperature": "39.4",
				"pulse": "118",
				"respiratory_rate": "23",
				"bp_systolic": "98",
				"bp_diastolic": "60",
				"hmis_spo2": 93,
				"hmis_visit": v,
			}
		)
		vs.insert(ignore_permissions=True)
		vs.submit()
		self.assertEqual(vs.hmis_news2_score, 2 + 2 + 2 + 2 + 2)  # RR, SpO2, SBP, pulse, temp
		self.assertEqual(vs.hmis_news2_risk, "High")
		self.assertTrue(json.loads(vs.hmis_vital_flags))
		visit = frappe.get_doc("Patient Visit", v)
		self.assertEqual(visit.status, "Ready for Consultation")
		self.assertEqual(visit.vital_signs, vs.name)
		self.assertEqual(visit.news2_score, 10)

	def test_bmi_and_bp_derived(self):
		p = fx.patient()
		vs = frappe.get_doc({"doctype": "Vital Signs", "patient": p, "company": fx.COMPANY, "signs_date": nowdate(), "signs_time": "10:00:00", "height": 1.7, "weight": 72, "bp_systolic": "120", "bp_diastolic": "80"})
		vs.insert(ignore_permissions=True)
		self.assertAlmostEqual(float(vs.bmi), 24.9, places=1)
		self.assertIn("120/80", vs.bp or "")

	def test_invalid_icd11_rejected(self):
		p = fx.patient()
		enc = fx.encounter(p, self.prac, self.dept)
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "E11.9"})  # ICD-10, not ICD-11
		with self.assertRaises(frappe.ValidationError):
			enc.save(ignore_permissions=True)

	def test_icd11_primary_and_chapter(self):
		enc = fx.encounter(fx.patient(), self.prac, self.dept)
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "5a11"})
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "BA00.Z"})
		enc.save(ignore_permissions=True)
		self.assertEqual(enc.hmis_icd11_diagnoses[0].icd11_code, "5A11")
		self.assertTrue(enc.hmis_icd11_diagnoses[0].is_primary)
		self.assertTrue(enc.hmis_icd11_diagnoses[0].chapter.startswith("05"))

	def test_sensitive_diagnosis_restricts_encounter(self):
		enc = fx.encounter(fx.patient(), self.prac, self.dept)
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "1C62.1"})  # HIV
		enc.save(ignore_permissions=True)
		self.assertEqual(enc.hmis_restricted, 1)

	def test_submit_requires_icd11_when_configured(self):
		s = frappe.get_single("HMIS Settings")
		s.require_icd11_on_submit = 1
		s.save(ignore_permissions=True)
		enc = fx.encounter(fx.patient(), self.prac, self.dept)
		with self.assertRaises(frappe.ValidationError):
			enc.submit()
		enc.reload()
		enc.append("hmis_icd11_diagnoses", {"icd11_code": "CA40.0"})
		enc.save(ignore_permissions=True)
		enc.submit()
		self.assertEqual(enc.docstatus, 1)

	def test_order_checks_mark_payer_and_stock(self):
		item = fx.stock_item()
		pat = fx.patient()
		plan = fx.plan(mode="Exclusion")
		pol = fx.policy(pat, plan)
		v = fx.visit(pat, self.prac, self.dept, payer_type="Insurance", policy_name=pol)
		if not frappe.db.exists("HMIS Company Settings", fx.COMPANY):
			frappe.get_doc({"doctype": "HMIS Company Settings", "company": fx.COMPANY}).insert(ignore_permissions=True)
		wh = frappe.db.get_value("Warehouse", {"company": fx.COMPANY, "is_group": 0})
		frappe.db.set_value("HMIS Company Settings", fx.COMPANY, "opd_insurance_warehouse", wh)
		enc = fx.encounter(pat, self.prac, self.dept, hmis_visit=v)
		enc.append("drug_prescription", {"drug_code": item, "drug_name": item, "dosage": frappe.db.get_value("Prescription Dosage", {}), "period": frappe.db.get_value("Prescription Duration", {}), "quantity": 5})
		enc.flags.hmis_skip_checks = False
		enc.save(ignore_permissions=True)
		row = enc.drug_prescription[0]
		self.assertEqual(row.hmis_payer, "Insurance")
		data = json.loads(enc.hmis_order_checks)
		codes = [i["code"] for line in data["lines"] for i in line["issues"]]
		if wh:
			self.assertIn("STOCK_SHORT", codes)

	def test_inclusion_plan_moves_uncovered_to_patient(self):
		item = fx.stock_item()
		pat = fx.patient()
		pol = fx.policy(pat, fx.plan(mode="Inclusion"))
		v = fx.visit(pat, self.prac, self.dept, payer_type="Insurance", policy_name=pol)
		enc = fx.encounter(pat, self.prac, self.dept, hmis_visit=v)
		enc.append("drug_prescription", {"drug_code": item, "drug_name": item, "dosage": frappe.db.get_value("Prescription Dosage", {}), "period": frappe.db.get_value("Prescription Duration", {})})
		enc.flags.hmis_skip_checks = False
		enc.save(ignore_permissions=True)
		self.assertEqual(enc.drug_prescription[0].hmis_payer, "Patient")

	def test_allergy_blocks_submit_until_override(self):
		item = fx.stock_item()
		pat = frappe.get_doc("Patient", fx.patient())
		pat.append("hmis_allergies", {"allergen_type": "Drug", "allergen": item, "severity": "Severe"})
		pat.save(ignore_permissions=True)
		s = frappe.get_single("HMIS Settings")
		s.allergy_severity = "block"
		s.require_icd11_on_submit = 0
		s.save(ignore_permissions=True)
		enc = fx.encounter(pat.name, self.prac, self.dept)
		enc.append("drug_prescription", {"drug_code": item, "drug_name": item, "dosage": frappe.db.get_value("Prescription Dosage", {}), "period": frappe.db.get_value("Prescription Duration", {})})
		enc.flags.hmis_skip_checks = False
		enc.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			enc.submit()
		enc.reload()
		enc.drug_prescription[0].hmis_override_reason = "Desensitised under supervision"
		enc.save(ignore_permissions=True)
		enc.submit()
		self.assertEqual(enc.docstatus, 1)

	def test_appointment_creates_and_cancels_visit(self):
		from hmis.api.visit import book_appointment_with_registration

		pat = fx.patient()
		try:
			res = book_appointment_with_registration(pat, self.prac, nowdate(), "11:00:00", fx.COMPANY, department=self.dept)
		except frappe.ValidationError as e:  # practitioner schedule rules differ between healthcare versions
			self.skipTest(f"appointment rules on this version: {e}")
		visit = frappe.get_doc("Patient Visit", res["visit"])
		self.assertEqual(visit.appointment, res["appointment"])
		self.assertEqual(visit.status, "Booked")
		appt = frappe.get_doc("Patient Appointment", res["appointment"])
		appt.status = "Cancelled"
		appt.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Patient Visit", visit.name, "status"), "Cancelled")
