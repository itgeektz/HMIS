from __future__ import annotations

import frappe

from hmis import compat
from hmis.constants import PROTECTED_DOCTYPES, ROLES
from hmis.setup.custom_fields import install_custom_fields, remove_custom_fields

DEFAULT_BYPASS = {
	"Patient Visit": "HMIS Front Desk\nHMIS Billing",
}


def after_install():
	create_roles()
	install_custom_fields()
	seed_settings()
	seed_workforce_and_operations()
	from hmis.api.icd11 import ensure_standard

	ensure_standard()
	from hmis.events.practitioner import narrow_all

	narrow_all()
	frappe.db.commit()


def after_migrate():
	create_roles()
	install_custom_fields()
	seed_settings(only_missing=True)
	seed_workforce_and_operations()
	from hmis.events.practitioner import narrow_all
	from hmis.utils.context import clear_policy_cache

	narrow_all()
	clear_policy_cache()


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


def seed_workforce_and_operations():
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
