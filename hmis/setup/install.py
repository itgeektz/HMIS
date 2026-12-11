from __future__ import annotations

import frappe

from hmis import compat
from hmis.constants import PROTECTED_DOCTYPES, ROLES
from hmis.setup.custom_fields import install_custom_fields, remove_custom_fields

DEFAULT_BYPASS = {
	"Patient Visit": "HMIS Front Desk\nHMIS Billing",
}


def after_install():
	from hmis.healthcare.setup import setup_healthcare

	setup_healthcare()  # Frappe Health masters, domain, custom fields on ERPNext doctypes
	create_roles()
	from hmis.setup.role_permissions import ensure as ensure_role_permissions

	ensure_role_permissions()
	install_custom_fields()
	seed_settings()
	seed_workforce_and_operations()
	from hmis.api.icd11 import ensure_standard

	ensure_standard()
	from hmis.events.practitioner import narrow_all

	narrow_all()
	frappe.db.commit()
	from hmis.setup.absorb import after_install as adopt_after_install

	adopt_after_install()
	_workspace()


def after_migrate():
	create_roles()
	from hmis.setup.role_permissions import ensure as ensure_role_permissions

	ensure_role_permissions()
	install_custom_fields()
	seed_settings(only_missing=True)
	seed_workforce_and_operations()
	from hmis.events.practitioner import narrow_all
	from hmis.utils.context import clear_policy_cache

	narrow_all()
	clear_policy_cache()
	from hmis.setup.absorb import apply_switches
	from hmis.tz.setup import after_migrate as tz_after_migrate

	apply_switches()

	tz_after_migrate()
	_workspace()


def before_uninstall():
	remove_custom_fields()


def create_roles():
	for role, desc in ROLES.items():
		if not frappe.db.exists("Role", role):
			doc = frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1})
			if doc.meta.has_field("description"):
				doc.description = desc
			doc.insert(ignore_permissions=True)


def backfill_single_defaults(doctype="HMIS Settings"):
	"""Frappe does not apply field defaults to Single doctypes on migrate; fields
	added in an upgrade would otherwise read as empty (e.g. checks as off)."""
	meta = frappe.get_meta(doctype)
	stored = {r.field for r in frappe.db.sql("select field from `tabSingles` where doctype=%s", doctype, as_dict=True)}
	for df in meta.fields:
		if df.default and df.fieldname not in stored and df.fieldtype not in ("Table", "Section Break", "Column Break", "HTML"):
			frappe.db.set_single_value(doctype, df.fieldname, df.default)
	frappe.clear_document_cache(doctype, doctype) if hasattr(frappe, "clear_document_cache") else frappe.clear_cache(doctype=doctype)


def seed_settings(only_missing=False):
	from hmis.engine.vitals import DEFAULT_ADULT_RANGES
	from hmis.utils.context import detect_fields

	backfill_single_defaults()
	s = frappe.get_single("HMIS Settings")
	existing = {r.document_type for r in s.protected_doctypes}
	changed = False
	for dt in PROTECTED_DOCTYPES:
		if dt in existing or not compat.doctype_exists(dt):
			continue
		row = detect_fields(dt)
		if not row["patient_field"]:
			continue
		s.append("protected_doctypes", {"document_type": dt, "enabled": 1, "bypass_roles": DEFAULT_BYPASS.get(dt, ""), **row})
		changed = True
	if not s.vital_ranges:
		for r in DEFAULT_ADULT_RANGES:
			s.append("vital_ranges", vars(r))
		changed = True
	if not only_missing and not s.sensitive_icd11_prefixes:
		s.sensitive_icd11_prefixes = "1C6\n6\nH"
		changed = True
	if changed:
		s.flags.ignore_permissions = True
		s.flags.ignore_mandatory = True
		s.save()


REJECTION_REASONS = {
	"Not covered by plan": "Bill Patient",
	"Missing pre-authorisation": "Write Off",
	"Documentation incomplete": "Resubmit",
	"Duplicate claim": "Write Off",
	"Member not eligible": "Bill Patient",
	"Tariff difference": "Write Off",
}

CREDENTIAL_TYPES = [
	{"credential_name": "Medical Practising Licence", "staff_types": "Doctor", "block_prescribing": 1, "block_record_access": 1, "block_appointments": 1, "warn_days": 60, "grace_days": 0},
	{"credential_name": "Nursing Licence", "staff_types": "Nurse", "block_record_access": 1, "warn_days": 60},
	{"credential_name": "Pharmacy Licence", "staff_types": "Pharmacy", "block_record_access": 1, "warn_days": 60},
	{"credential_name": "Basic Life Support", "staff_types": "Doctor\nNurse", "mandatory": 0, "warn_days": 30},
]


# Starter SHA intervention structure (codes, access points, payment, flags) as
# published on DHA's terminology server. Tariffs are left at 0: take the payable
# amount for your facility level from GET /patients/benefits/interventions.
SHA_STARTER = [
	dict(code="SHA-12-001", intervention_name="Consultation", access_point="OP", kind="capitation", payment="Capitation", levels="2,3,4", schemes="UHC"),
	dict(code="PMF-12-001", intervention_name="Consultation (POMSF)", access_point="OP", kind="fee", payment="Fee for service", levels="2,3,4,5,6", schemes="PMF"),
	dict(code="SHA-12-009", intervention_name="Minor surgical/medical procedures", access_point="OP", kind="capitation", payment="Capitation", levels="2,3,4", schemes="UHC"),
	dict(code="SHA-09-110", intervention_name="Chest X-ray AP", access_point="OP and IP", kind="fee"),
	dict(code="SHA-09-055", intervention_name="MRI", access_point="OP and IP", kind="fee", needs_preauth=1, required_doc_types="PREAUTH_FORM\nIMAGING_RESULT"),
	dict(code="SHA-07-001", intervention_name="Management of medical cases (per diem)", access_point="IP", kind="per_diem", payment="Per diem"),
	dict(code="SHA-07-002", intervention_name="Management of surgical complications (per diem)", access_point="IP", kind="per_diem", payment="Per diem"),
	dict(code="SHA-07-005", intervention_name="Post-partum complications", access_point="IP", kind="case", payment="Case based"),
	dict(code="SHA-03-001", intervention_name="ICU", access_point="IP", kind="per_diem", payment="Per diem", critical_care=1),
	dict(code="SHA-03-002", intervention_name="HDU", access_point="IP", kind="per_diem", payment="Per diem"),
	dict(code="SHA-03-003", intervention_name="NICU", access_point="IP", kind="per_diem", payment="Per diem", critical_care=1, max_age=0.08),
	dict(code="SHA-03-004", intervention_name="PICU", access_point="IP", kind="per_diem", payment="Per diem", critical_care=1, max_age=12),
	dict(code="SHA-08-005", intervention_name="Vaginal delivery", access_point="IP", kind="case", payment="Case based", levels="2,3,4,5,6", schemes="UHC\nPMF", gender="Female", min_age=10, max_age=100, global_nights=2, required_doc_types="BIRTH_NOTIFICATION\nDISCHARGE_SUMMARY"),
	dict(code="SHA-08-006", intervention_name="Caesarean section", access_point="IP", kind="case", payment="Case based", levels="3,4,5,6", gender="Female", global_nights=3),
	dict(code="SHA-19-119", intervention_name="Appendicectomy", access_point="IP", kind="case", levels="4,5,6", needs_preauth=1, needs_manual_preauth_approval=1, requires_surgical_preauth=1, needs_doctor_authorization=1, global_nights=3),
	dict(code="SHA-16-001", intervention_name="Haemodialysis session", access_point="OP and IP", kind="addon", tariff=10650, needs_preauth=1, required_doc_types="LAB_RESULTS"),
	dict(code="SHA-16-007", intervention_name="Dialysis for acute kidney injury", access_point="IP", kind="addon"),
	dict(code="SHA-01-001", intervention_name="Ambulance service (intra-metro <= 25 km)", access_point="OP and IP", kind="fee", payment="Fixed fee", emergency=1),
	dict(code="SHA-01-002", intervention_name="Ambulance service (extra-metro > 25 km)", access_point="OP and IP", kind="fee", payment="Fixed fee", emergency=1),
	dict(code="SHA-01-005", intervention_name="Shock states", access_point="OP and IP", kind="fee", emergency=1, schemes="ECCIF"),
	dict(code="SHA-15-002", intervention_name="Physical therapy", access_point="OP and IP", kind="fee", levels="2,3,4,5,6", schemes="PMF"),
]


def seed_sha_starter():
	if not compat.doctype_exists("SHA Intervention"):
		return
	for row in SHA_STARTER:
		if not frappe.db.exists("SHA Intervention", row["code"]):
			frappe.get_doc(dict({"doctype": "SHA Intervention", "enabled": 1}, **row)).insert(ignore_permissions=True)


def seed_workforce_and_operations():
	from hmis.lab.seed import seed as seed_lab

	seed_lab()
	seed_sha_starter()
	if compat.doctype_exists("DHA Settings"):
		backfill_single_defaults("DHA Settings")
	if compat.doctype_exists("HMIS Finance Settings"):
		backfill_single_defaults("HMIS Finance Settings")
		for mop, kind in (("M-Pesa", "Phone"), ("Cheque", "Bank")):
			if not frappe.db.exists("Mode of Payment", mop):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": mop, "type": kind, "enabled": 1}).insert(ignore_permissions=True)
	if compat.doctype_exists("HMIS Share Policy"):
		from hmis.share.policy import seed as seed_share

		seed_share()
	if compat.doctype_exists("HMIS IP Settings"):
		from hmis.ip.seed import seed_all

		backfill_single_defaults("HMIS IP Settings")
		seed_all()
	for reason, action in REJECTION_REASONS.items():
		if compat.doctype_exists("HMIS Rejection Reason") and not frappe.db.exists("HMIS Rejection Reason", reason):
			frappe.get_doc({"doctype": "HMIS Rejection Reason", "reason": reason, "action": action}).insert(ignore_permissions=True)
	for ct in CREDENTIAL_TYPES:
		if compat.doctype_exists("HMIS Credential Type") and not frappe.db.exists("HMIS Credential Type", ct["credential_name"]):
			frappe.get_doc({"doctype": "HMIS Credential Type", "mandatory": 1, **ct}).insert(ignore_permissions=True)
	if compat.doctype_exists("Salary Component") and not frappe.db.exists("Salary Component", "Clinician Fee Share"):
		frappe.get_doc(
			{"doctype": "Salary Component", "salary_component": "Clinician Fee Share", "salary_component_abbr": "CFS", "type": "Earning", "description": "HMIS clinician revenue share"}
		).insert(ignore_permissions=True)
	if compat.doctype_exists("Salary Component") and not frappe.db.get_single_value("HMIS Settings", "fee_salary_component"):
		frappe.db.set_single_value("HMIS Settings", "fee_salary_component", "Clinician Fee Share")


def _workspace():
	"""Rebuild the HMIS workspace from the code (never fails an install or migrate)."""
	from hmis.setup.workspace import sync

	try:
		sync()
	except Exception:
		frappe.log_error(frappe.get_traceback(), "HMIS workspace")
