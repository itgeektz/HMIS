"""Kenya DHA end-to-end against the local Mock HIE (no credentials needed).

Mock conventions: OTP 123456; National ID 99999999 is deceased; 7-digit
practitioner numbers belong to COC, others to KMPDC; EXP* licences are inactive.
"""

import json

import frappe
from frappe.utils import add_days, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()
OTP = "123456"

FEATURES = [
	"feature_client_registry", "feature_eligibility", "feature_claim_consent", "feature_preauth", "feature_eclaims",
	"feature_emergency_eccif", "feature_icu_switch", "feature_shr", "feature_referrals", "feature_practitioner_check",
	"feature_terminology_enforcement", "feature_preferred_drugs", "feature_multipayer", "feature_credit_limits",
	"feature_bed_eligibility", "feature_claim_scrubber", "feature_fraud_signals", "feature_maker_checker", "feature_offline_queue",
]


def dha_set(**values):
	s = frappe.get_single("DHA Settings")
	s.update(values)
	s.flags.ignore_permissions = True
	s.save()
	frappe.clear_document_cache("DHA Settings", "DHA Settings") if hasattr(frappe, "clear_document_cache") else None
	frappe.local.hmis_dha = None
	return s


class TestKenyaDHA(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.setup.install import seed_sha_starter

		seed_sha_starter()
		fx.company()
		cls.dept = fx.department("HMIS DHA Dept")
		cls.u_doc = fx.user(roles=("Physician",))
		cls.u_rev = fx.user(roles=("HMIS Claims Reviewer", "HMIS Billing", "HMIS Administrator", "System Manager"))
		cls.prac = fx.practitioner(cls.u_doc, cls.dept)
		frappe.db.set_value("Healthcare Practitioner", cls.prac, {"hmis_cadre": "Doctor", "hmis_registration_number": "A12345", "hmis_licence_active": 1})

	def setUp(self):
		from hmis.dha import mock
		from hmis.dha.client import reset_breaker

		frappe.set_user("Administrator")
		dha_set(enabled=1, environment="Mock", facility_code="FID-TEST-001", facility_level="4", mock_outage=0,
			scrubber_blocks_submission=1, fraud_review_level="High", **{f: 1 for f in FEATURES})
		mock.reset()
		reset_breaker()

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------ helpers
	def _patient(self, id_number="12345678", sex="Female", dob="1990-05-14"):
		pat = fx.patient(sex=sex, dob=dob)
		frappe.db.set_value("Patient", pat, {"hmis_id_type": "National ID", "hmis_id_number": id_number})
		return pat

	def _visit(self, pat, service_type="OUTPATIENT"):
		name = fx.visit(pat, self.prac, self.dept)
		frappe.db.set_value("Patient Visit", name, "service_type", service_type)
		return name

	def _verified_visit(self, service_type="OUTPATIENT", id_number="12345678", **kw):
		from hmis.dha import service as S

		pat = self._patient(id_number, **kw)
		v = self._visit(pat, service_type)
		S.verify_client(pat, "National ID", id_number, visit=v)
		return pat, v

	def _encounter(self, pat, v, code="BA00.Z", title="Essential hypertension"):
		enc = fx.encounter(pat, self.prac, self.dept)
		enc.append("hmis_icd11_diagnoses", {"icd11_code": code, "diagnosis_title": title, "is_primary": 1})
		enc.flags.hmis_skip_checks = True
		enc.save(ignore_permissions=True)
		frappe.db.set_value("Patient Visit", v, "encounter", enc.name)
		return enc

	def _open_claim(self, v, code="SHA-12-001"):
		from hmis.dha import service as S

		ref = S.request_claim_otp(v)["otp_ref"]
		return S.start_claim(v, code, otp=OTP, otp_ref=ref)["claim"]

	# ------------------------------------------------------------------ switches
	def test_master_and_feature_switches(self):
		from hmis.dha import service as S
		from hmis.dha.journey import visit_journey

		pat, v = self._verified_visit()
		self.assertTrue(visit_journey(v)["enabled"])
		dha_set(feature_eligibility=0)
		self.assertRaises(frappe.ValidationError, S.check_eligibility, v)
		lanes = visit_journey(v)
		self.assertNotIn("elig", [s["key"] for s in lanes["sha"]])  # a switched-off feature leaves the journey
		self.assertIn("cr", [s["key"] for s in lanes["sha"]])
		dha_set(enabled=0)
		self.assertFalse(visit_journey(v)["enabled"])
		self.assertRaises(frappe.ValidationError, S.verify_client, pat)

	# ------------------------------------------------------------------ registries
	def test_client_registry_eligibility_and_deceased(self):
		from hmis.dha import service as S

		pat, v = self._verified_visit()
		vd = frappe.db.get_value("Patient Visit", v, ["cr_id", "cr_verified"], as_dict=True)
		self.assertTrue(vd.cr_id.startswith("CR"))
		self.assertEqual(vd.cr_verified, 1)
		self.assertEqual(S.check_eligibility(v)["eligibility"], "Eligible")

		dead, dv = self._verified_visit(id_number="99999999")
		self.assertEqual(frappe.db.get_value("Patient", dead, "hmis_deceased"), 1)
		self.assertRaises(frappe.ValidationError, self._open_claim, dv)

	def test_practitioner_regulator_mismatch_is_explained(self):
		from hmis.dha import service as S

		u = fx.user()
		p = fx.practitioner(u, self.dept)
		frappe.db.set_value("Healthcare Practitioner", p, {"hmis_cadre": "Doctor", "hmis_registration_number": "1234567"})
		with self.assertRaises(frappe.ValidationError) as ctx:
			S.verify_practitioner(p)
		self.assertIn("COC", str(ctx.exception))
		frappe.db.set_value("Healthcare Practitioner", p, "hmis_cadre", "Clinical Officer")
		self.assertTrue(S.verify_practitioner(p)["active"])
		frappe.db.set_value("Healthcare Practitioner", p, {"hmis_cadre": "Doctor", "hmis_registration_number": "EXP999"})
		self.assertFalse(S.verify_practitioner(p)["active"])

	# ------------------------------------------------------------------ outpatient claim, scrubber, maker-checker
	def test_outpatient_claim_scrub_review_submit(self):
		from hmis.dha import service as S

		pat, v = self._verified_visit()
		S.check_eligibility(v)
		self._encounter(pat, v)
		claim = self._open_claim(v)
		c = frappe.get_doc("SHA Claim", claim)
		self.assertEqual(c.status, "Open")
		self.assertTrue(compat.get_password("SHA Claim", claim, "consent_token"))
		self.assertRaises(frappe.ValidationError, self._open_claim, v)  # one live claim per visit

		# lapsed licence -> blocking finding, preview refused, nothing sent to SHA
		frappe.db.set_value("Healthcare Practitioner", self.prac, "hmis_licence_active", 0)
		frappe.clear_document_cache("Healthcare Practitioner", self.prac)
		res = S.preview(claim)
		self.assertFalse(res["previewed"])
		found = {f["code"]: f["severity"] for f in json.loads(frappe.db.get_value("SHA Claim", claim, "scrub_result"))["findings"]}
		self.assertEqual(found.get("DOCTOR_LICENCE"), "block")
		self.assertEqual(found.get("SHR_PENDING"), "warn")
		self.assertFalse(frappe.db.exists("DHA Transaction Log", {"reference_name": claim, "operation": "claims.preview"}))
		S.verify_practitioner(self.prac)  # registry says active again
		frappe.clear_document_cache("Healthcare Practitioner", self.prac)

		# overrides: the requester cannot approve their own
		o = frappe.get_doc({"doctype": "DHA Override", "reference_doctype": "SHA Claim", "reference_name": claim, "rule_code": "SHR_PENDING", "reason": "SHR mediator down; bundle queued"}).insert(ignore_permissions=True)
		o.status = "Approved"
		self.assertRaises(frappe.ValidationError, o.save, ignore_permissions=True)
		frappe.set_user(self.u_rev)
		o.reload()
		o.status = "Approved"
		o.save(ignore_permissions=True)
		frappe.set_user("Administrator")
		self.assertEqual(o.approved_by, self.u_rev)

		# fraud review gate (maker-checker): lower the review threshold so this claim needs review
		dha_set(fraud_review_level="Low")
		res = S.preview(claim)
		self.assertFalse(res["previewed"])
		self.assertEqual(frappe.db.get_value("SHA Claim", claim, "review_status"), "Pending Review")
		self.assertRaises(frappe.ValidationError, S.review_claim, claim, 1, "self review")
		frappe.set_user(self.u_rev)
		self.assertEqual(S.review_claim(claim, 1, "checked against the encounter"), "Approved")
		frappe.set_user("Administrator")

		res = S.preview(claim)
		self.assertTrue(res["previewed"], res)
		ref = S.request_claim_otp(v, "discharge")["otp_ref"]
		self.assertRaises(Exception, S.submit_claim, claim, "000000", ref)
		out = S.submit_claim(claim, OTP, ref)
		self.assertEqual(out["status"], "Submitted")
		c.reload()
		self.assertTrue(c.original_snapshot)
		self.assertEqual(frappe.db.count("DHA Transaction Log", {"reference_name": claim, "ok": 1}) > 0, True)

	# ------------------------------------------------------------------ preauth lifecycle
	def test_preauth_clarification_correct_and_resend(self):
		from hmis.dha import service as S

		pat, v = self._verified_visit()
		self._open_claim(v)
		pa = frappe.get_doc({
			"doctype": "SHA Preauth", "visit": v, "patient": pat, "company": fx.COMPANY, "intervention": "SHA-09-055",
			"service_type": "OUTPATIENT", "expected_service_date": nowdate(), "doctor": self.prac,
			"chief_complaint": "Headache", "clinical_indications": "Headache",
			"diagnoses": [{"icd11_code": "8A80.Z", "diagnosis_title": "Migraine"}],
			"items": [{"description": "MRI brain", "qty": 1, "unit_price": 12000}],
		}).insert(ignore_permissions=True)
		need = {a.doc_type for a in pa.attachments}
		self.assertTrue({"PREAUTH_FORM", "IMAGING_RESULT"} <= need)
		self.assertRaises(frappe.ValidationError, S.submit_preauth, pa.name)  # forms not attached
		for a in pa.attachments:
			a.file = "/files/form.pdf"
		pa.save(ignore_permissions=True)

		self.assertEqual(S.submit_preauth(pa.name)["status"], "CLARIFICATION_REQUESTED")
		pa.reload()
		self.assertIn("clinical_indications", pa.sha_notes)

		new = S.correct_and_resend(pa.name)
		self.assertEqual(frappe.db.get_value("SHA Preauth", pa.name, "status"), "CANCELLED")
		npa = frappe.get_doc("SHA Preauth", new)
		self.assertEqual(npa.previous_preauth, pa.name)
		self.assertEqual(npa.status, "Draft")
		npa.clinical_indications = "Recurrent headache with focal signs"
		npa.save(ignore_permissions=True)
		self.assertEqual(S.submit_preauth(new)["status"], "ACTIVE")
		self.assertEqual(S.refresh_preauth(new)["status"], "FINALISED")
		npa.reload()
		self.assertEqual(npa.approved_amount, 12000)
		self.assertTrue(npa.valid_until)

	def test_elective_preauth_needs_pre_visit_otp(self):
		from hmis.dha import service as S

		pat, v = self._verified_visit()
		pa = frappe.get_doc({
			"doctype": "SHA Preauth", "patient": pat, "company": fx.COMPANY, "intervention": "SHA-19-119",
			"service_type": "INPATIENT", "expected_service_date": add_days(nowdate(), 3), "doctor": self.prac,
			"clinical_indications": "Recurrent RIF pain", "diagnoses": [{"icd11_code": "DB10.Z", "diagnosis_title": "Appendicitis"}],
			"items": [{"description": "Appendicectomy", "qty": 1, "unit_price": 40000}],
		}).insert(ignore_permissions=True)
		for a in pa.attachments:
			a.file = "/files/form.pdf"
		pa.save(ignore_permissions=True)
		self.assertRaises(frappe.ValidationError, S.submit_preauth, pa.name)  # no OTP
		self.assertEqual(S.submit_preauth(pa.name, otp=OTP)["status"], "PENDING_DOCTOR_APPROVAL")
		self.assertEqual(frappe.db.get_value("SHA Preauth", pa.name, "route"), "ELECTIVE_PREVISIT")

	# ------------------------------------------------------------------ inpatient: switch vs add, ICU
	def test_inpatient_switch_add_and_stop(self):
		from hmis.dha import service as S

		pat, v = self._verified_visit("INPATIENT")
		claim = self._open_claim(v, "SHA-07-001")
		r = S.change_intervention(claim, "SHA-03-001")  # ward -> ICU: one per diem at a time
		self.assertEqual(r["action"], "SWITCH")
		self.assertEqual(r["replaced"], "SHA-07-001")
		r = S.change_intervention(claim, "SHA-16-007")  # dialysis add-on on top of ICU
		self.assertEqual(r["action"], "ADD")
		c = frappe.get_doc("SHA Claim", claim)
		self.assertEqual(sorted(x.sha_code for x in c.interventions if x.active), ["SHA-03-001", "SHA-16-007"])
		self.assertGreaterEqual(c.icu_days, 1)
		self.assertRaises(frappe.ValidationError, S.change_intervention, claim, "SHA-19-119")  # elective inside admission

	# ------------------------------------------------------------------ emergency + offline fallback
	def test_emergency_claim_queues_when_dha_is_down(self):
		from hmis.dha import outbox
		from hmis.dha import service as S
		from hmis.dha.client import breaker_state, reset_breaker

		pat = self._patient()
		v = self._visit(pat)
		dha_set(mock_outage=1, breaker_threshold=2)
		off = S.verify_client(pat, "National ID", "12345678", visit=v)
		self.assertTrue(off["offline"])  # patient still seen
		res = S.open_emergency_claim(v, "SHA-01-005", mode_of_arrival="Ambulance")
		self.assertTrue(res["queued"])
		self.assertEqual(frappe.db.get_value("Patient Visit", v, "emergency"), 1)
		ob = frappe.get_doc("DHA Outbox", res["outbox"])
		self.assertEqual(ob.kind, "emergency_claim")
		self.assertTrue(ob.deadline)
		self.assertEqual(breaker_state()["state"], "open")

		dha_set(mock_outage=0)
		reset_breaker()
		frappe.db.set_value("DHA Outbox", ob.name, "next_attempt_at", frappe.utils.add_to_date(None, minutes=-1))
		outbox.process()
		self.assertEqual(frappe.db.get_value("DHA Outbox", ob.name, "status"), "Sent")
		claim = frappe.db.get_value("Patient Visit", v, "sha_claim")
		self.assertTrue(claim)
		self.assertEqual(frappe.db.get_value("SHA Claim", claim, "claim_type"), "EMERGENCY")

	# ------------------------------------------------------------------ SHR
	def test_shr_consent_bundle_close(self):
		from hmis.dha import outbox
		from hmis.dha import service as S

		pat, v = self._verified_visit()
		self.assertRaises(frappe.ValidationError, S.close_shr_visit, v, OTP)  # bundle must go first
		res = S.start_shr_consent(v)
		self.assertEqual(res["status"], "OTP_SENT")
		self.assertRaises(Exception, S.verify_shr_consent, v, res["consent_id"], "000000")
		S.verify_shr_consent(v, res["consent_id"], OTP)
		self.assertTrue(frappe.db.get_value("Patient Visit", v, "shr_visit_id"))
		self._encounter(pat, v)
		out = S.send_shr_bundle(v)
		self.assertEqual(out["status"], "Sent")
		self.assertTrue(frappe.db.get_value("Patient Visit", v, "shr_deadline"))
		outbox.confirm_shr()
		self.assertEqual(frappe.db.get_value("Patient Visit", v, "shr_status"), "Confirmed")
		S.close_shr_visit(v, OTP)
		self.assertEqual(frappe.db.get_value("Patient Visit", v, "shr_status"), "Closed")

	# ------------------------------------------------------------------ governance: mappings, drug lists, payers
	def test_mapping_maker_checker_and_no_others_bucket(self):
		item = fx.stock_item()
		m = frappe.get_doc({"doctype": "Terminology Mapping", "reference_doctype": "Item", "local_item": item, "code_system": "SHA",
			"code": "SHA-09-110", "setting": "Both", "scheme": "Any", "status": "Draft"}).insert(ignore_permissions=True)
		m.status = "Approved"
		self.assertRaises(frappe.ValidationError, m.save, ignore_permissions=True)  # author cannot approve
		frappe.set_user(self.u_rev)
		m.reload()
		m.status = "Approved"
		m.save(ignore_permissions=True)
		frappe.set_user("Administrator")
		self.assertEqual(m.reviewed_by, self.u_rev)
		bad = frappe.get_doc({"doctype": "Terminology Mapping", "reference_doctype": "Item", "local_item": fx.stock_item(), "code_system": "SHA",
			"code": "SHA-12-021", "status": "Draft"})
		self.assertRaises(frappe.ValidationError, bad.insert, ignore_permissions=True)

	def test_preferred_drug_list_needs_pt_signoff(self):
		from hmis.dha import api

		item = fx.stock_item()
		pl = frappe.get_doc({"doctype": "Preferred Drug List", "list_name": fx.uid("HTN"), "condition_name": "Hypertension", "icd11_codes": "BA00",
			"source_guideline": "Kenya Hypertension Guidelines", "status": "Draft",
			"lines": [{"line_of_therapy": "First-line", "patient_group": "Adult", "item_code": item, "dose_rule": "5 mg", "frequency": "OD"}]})
		pl.insert(ignore_permissions=True)
		frappe.db.set_value("Preferred Drug List", pl.name, "owner", self.u_doc)
		mine = lambda: [x for x in api.preferred_drugs(json.dumps(["BA00.Z"])) if x["list"] == pl.name]  # noqa: E731
		self.assertEqual(mine(), [])  # draft lists never shown
		frappe.set_user(self.u_doc)
		self.assertRaises((frappe.ValidationError, frappe.PermissionError), api.approve_drug_list, pl.name)
		frappe.set_user(self.u_rev)
		self.assertEqual(api.approve_drug_list(pl.name), "Approved")
		frappe.set_user("Administrator")
		self.assertEqual(mine()[0]["lines"][0]["item_code"], item)

	def test_payer_order_rules(self):
		pat = self._patient()
		v = frappe.get_doc("Patient Visit", self._visit(pat))
		v.append("payers", {"payer_type": "Cash", "active": 1})
		v.append("payers", {"payer_type": "SHA", "active": 1})
		self.assertRaises(frappe.ValidationError, v.save, ignore_permissions=True)  # cash must be last, SHA first
		v.reload()
		v.append("payers", {"payer_type": "SHA", "active": 1})
		v.append("payers", {"payer_type": "Cash", "active": 1})
		v.save(ignore_permissions=True)
		dha_set(feature_multipayer=0)
		v.reload()
		v.payers = []
		v.append("payers", {"payer_type": "Cash", "active": 1})
		v.append("payers", {"payer_type": "SHA", "active": 1})
		v.save(ignore_permissions=True)  # switched off: no DHA payer rules

	def test_no_sha_billing_without_consent_or_for_capitation(self):
		"""Biometric/OTP failure must not leave an SHA bill (patient is still seen)."""
		from hmis.dha import payers as PY
		from hmis.engine import multipayer as MP

		pat, v = self._verified_visit()
		vd = frappe.get_doc("Patient Visit", v)
		vd.append("payers", {"payer_type": "SHA", "active": 1})
		vd.append("payers", {"payer_type": "Cash", "active": 1})
		vd.save(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError) as ctx:
			PY.make_invoices(v)
		self.assertIn("consent", str(ctx.exception).lower())

		consult, xray = fx.stock_item(), fx.stock_item()
		for item, code in ((consult, "SHA-12-001"), (xray, "SHA-09-110")):
			m = frappe.get_doc({"doctype": "Terminology Mapping", "reference_doctype": "Item", "local_item": item, "code_system": "SHA", "code": code, "status": "Draft"}).insert(ignore_permissions=True)
			frappe.db.set_value("Terminology Mapping", m.name, "status", "Approved")
		frappe.db.set_value("SHA Intervention", "SHA-09-110", "tariff", 1500)
		lines = [MP.BillLine("l1", consult, 1, 500), MP.BillLine("l2", xray, 1, 2000)]
		sha = PY.build_payers(frappe.get_doc("Patient Visit", v), lines)[0]
		self.assertFalse(sha.terms["l1"].covered)  # no consent yet
		self._open_claim(v)
		sha = PY.build_payers(frappe.get_doc("Patient Visit", v), lines)[0]
		self.assertFalse(sha.terms["l1"].covered)
		self.assertIn("capitation", sha.terms["l1"].excluded_reason)
		self.assertTrue(sha.terms["l2"].covered)
		self.assertEqual(sha.terms["l2"].tariff_unit, 1500)

	def test_unknown_preauth_status_is_not_success(self):
		from hmis.dha import service as S

		pa = frappe.new_doc("SHA Preauth")
		pa.status = "ACTIVE"
		S._apply_preauth_response(pa, {"status": "CLARIFICATION_AFTER_AUTOMATIC_CHECKS", "preauthNotes": [{"note": "Attach CONSULTANT_REPORT"}]})
		self.assertEqual(pa.status, "CLARIFICATION_REQUESTED")
		S._apply_preauth_response(pa, {"status": "UNDER_COMMITTEE_REVIEW"})
		self.assertEqual(pa.status, "CLARIFICATION_REQUESTED")  # unchanged, never FINALISED
		self.assertIn("not recognised", pa.sha_notes)

	def test_control_centre_summary(self):
		from hmis.dha import api

		d = api.control_centre()
		self.assertTrue(d["enabled"])
		for k in ("breaker", "outbox", "claims_due_24h", "review_queue", "features", "amount_at_risk"):
			self.assertIn(k, d)
