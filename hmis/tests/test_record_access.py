import frappe

from hmis import compat
from hmis.permissions import build_query_conditions, has_permission
from hmis.tests import fixtures as fx
from hmis.utils.context import clear_policy_cache, clear_user_cache

Base = compat.get_test_base()


class TestRecordAccess(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		fx.company(fx.BRANCH)
		fx.protect("Patient Encounter", "Vital Signs", "Patient Visit")
		cls.cardio = fx.department("HMIS Cardiology")
		cls.nephro = fx.department("HMIS Nephrology")
		cls.ortho = fx.department("HMIS Orthopaedics")
		cls.u_author = fx.user()
		cls.u_nephro = fx.user()
		cls.u_ortho = fx.user()
		cls.u_branch = fx.user()
		cls.p_author = fx.practitioner(cls.u_author, cls.cardio)
		cls.p_nephro = fx.practitioner(cls.u_nephro, cls.nephro)
		cls.p_ortho = fx.practitioner(cls.u_ortho, cls.ortho)
		cls.p_branch = fx.practitioner(cls.u_branch, cls.cardio, companies=(fx.BRANCH,))
		cls.patient = fx.patient()
		cls.enc = fx.encounter(cls.patient, cls.p_author, cls.cardio)

	def setUp(self):
		for name in frappe.get_all("Specialty Sharing Group", pluck="name"):
			frappe.delete_doc("Specialty Sharing Group", name, ignore_permissions=True, force=True)
		frappe.db.delete("Medical Record Access Grant", {"patient": self.patient})
		frappe.db.delete("Patient Visit", {"patient": self.patient})
		clear_policy_cache()
		clear_user_cache()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _can(self, user, doc=None):
		"""Full Frappe permission stack (roles, user permissions, HMIS hook)."""
		frappe.local.hmis_ctx = {}
		doc = doc or self.enc
		return bool(frappe.has_permission(doc.doctype, "read", doc, user=user)) and has_permission(doc, "read", user)

	def test_author_can_read(self):
		self.assertTrue(self._can(self.u_author))

	def test_other_department_denied(self):
		self.assertFalse(self._can(self.u_ortho))

	def test_sharing_group_allows_configured_departments(self):
		frappe.get_doc(
			{
				"doctype": "Specialty Sharing Group",
				"group_name": fx.uid("CardioRenal"),
				"departments": [{"medical_department": self.cardio}, {"medical_department": self.nephro}],
				"document_types": [{"document_type": "Patient Encounter"}],
			}
		).insert(ignore_permissions=True)
		clear_policy_cache()
		self.assertTrue(self._can(self.u_nephro))
		self.assertFalse(self._can(self.u_ortho))

	def test_sharing_group_scoped_to_doctype(self):
		frappe.get_doc(
			{
				"doctype": "Specialty Sharing Group",
				"group_name": fx.uid("VitalsOnly"),
				"departments": [{"medical_department": self.cardio}, {"medical_department": self.nephro}],
				"document_types": [{"document_type": "Vital Signs"}],
			}
		).insert(ignore_permissions=True)
		clear_policy_cache()
		self.assertFalse(self._can(self.u_nephro))

	def test_other_company_denied_even_same_department(self):
		self.assertFalse(self._can(self.u_branch))

	def test_care_relationship_grants_access(self):
		fx.visit(self.patient, self.p_ortho, self.ortho)
		self.assertTrue(self._can(self.u_ortho))

	def test_restricted_patient_hides_from_department_and_care(self):
		p = fx.patient(restricted=True)
		enc = fx.encounter(p, self.p_author, self.cardio)
		fx.visit(p, self.p_ortho, self.ortho)
		u_cardio2 = fx.user()
		fx.practitioner(u_cardio2, self.cardio)
		self.assertTrue(self._can(self.u_author, enc))  # author
		self.assertFalse(self._can(self.u_ortho, enc))  # care relationship does not open restricted
		self.assertFalse(self._can(u_cardio2, enc))  # same department does not either

	def test_break_glass_grants_and_audits(self):
		from hmis.api.emr import request_break_glass

		self.assertFalse(self._can(self.u_ortho))
		frappe.set_user(self.u_ortho)
		grant = request_break_glass(self.patient, "Unconscious patient in ED, needs history", company=fx.COMPANY)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Medical Record Access Grant", grant, "status"), "Approved")
		self.assertTrue(self._can(self.u_ortho))
		self.assertTrue(frappe.db.exists("Medical Record Access Log", {"user": self.u_ortho, "action": "Break Glass"}))

	def test_break_glass_requires_reason(self):
		from hmis.api.emr import request_break_glass

		frappe.set_user(self.u_ortho)
		with self.assertRaises(frappe.ValidationError):
			request_break_glass(self.patient, "short")

	def test_standard_grant_needs_authority(self):
		from hmis.api.emr import decide_access, request_access

		frappe.set_user(self.u_ortho)
		g = request_access(self.patient, "Second opinion requested by patient", fx.COMPANY)
		with self.assertRaises(frappe.PermissionError):
			decide_access(g, 1)  # cannot self-approve
		frappe.set_user("Administrator")
		cs = frappe.get_doc("HMIS Company Settings", fx.COMPANY) if frappe.db.exists("HMIS Company Settings", fx.COMPANY) else frappe.get_doc({"doctype": "HMIS Company Settings", "company": fx.COMPANY})
		officer = fx.user(roles=("Medical Records Officer",))
		cs.append("authority_users", {"user": officer})
		cs.save(ignore_permissions=True) if not cs.is_new() else cs.insert(ignore_permissions=True)
		clear_user_cache()
		frappe.set_user(officer)
		self.assertEqual(decide_access(g, 1), "Approved")
		frappe.set_user("Administrator")
		self.assertTrue(self._can(self.u_ortho))

	def test_list_view_matches_document_check(self):
		frappe.local.hmis_ctx = {}
		frappe.set_user(self.u_ortho)
		visible = frappe.get_list("Patient Encounter", filters={"name": self.enc.name}, pluck="name")
		frappe.set_user("Administrator")
		self.assertEqual(visible, [])
		frappe.local.hmis_ctx = {}
		frappe.set_user(self.u_author)
		visible = frappe.get_list("Patient Encounter", filters={"name": self.enc.name}, pluck="name")
		frappe.set_user("Administrator")
		self.assertEqual(visible, [self.enc.name])

	def test_list_view_follows_care_relationship(self):
		fx.visit(self.patient, self.p_ortho, self.ortho)
		frappe.local.hmis_ctx = {}
		self.assertTrue(self._can(self.u_ortho))
		frappe.set_user(self.u_ortho)
		visible = frappe.get_list("Patient Encounter", filters={"name": self.enc.name}, pluck="name")
		frappe.set_user("Administrator")
		self.assertEqual(visible, [self.enc.name])

	def test_practitioner_user_permission_narrowed(self):
		for up in frappe.get_all("User Permission", filters={"user": self.u_ortho, "allow": "Healthcare Practitioner"}, fields=["apply_to_all_doctypes", "applicable_for"]):
			self.assertFalse(up.apply_to_all_doctypes)
			self.assertEqual(up.applicable_for, "Healthcare Practitioner")

	def test_query_conditions_empty_for_admin_and_disabled(self):
		self.assertEqual(build_query_conditions("Patient Encounter", "Administrator"), "")
		s = frappe.get_single("HMIS Settings")
		s.enforce_record_access = 0
		s.save(ignore_permissions=True)
		clear_policy_cache()
		try:
			self.assertEqual(build_query_conditions("Patient Encounter", self.u_ortho), "")
			self.assertTrue(self._can(self.u_ortho))
		finally:
			s.enforce_record_access = 1
			s.save(ignore_permissions=True)
			clear_policy_cache()

	def test_access_log_is_append_only(self):
		from hmis.events.audit import log_access

		frappe.set_user(self.u_author)
		log_access(self.patient, fx.COMPANY, "Read", "Patient Encounter", self.enc.name, "author", dedupe_minutes=0)
		frappe.set_user("Administrator")
		name = frappe.db.get_value("Medical Record Access Log", {"user": self.u_author, "reference_name": self.enc.name})
		log = frappe.get_doc("Medical Record Access Log", name)
		log.access_rule = "tampered"
		with self.assertRaises(frappe.ValidationError):
			log.save(ignore_permissions=True)
