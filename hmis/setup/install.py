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
	from hmis.api.icd11 import ensure_standard

	ensure_standard()
	from hmis.events.practitioner import narrow_all

	narrow_all()
	frappe.db.commit()


def after_migrate():
	create_roles()
	install_custom_fields()
	seed_settings(only_missing=True)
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


def seed_settings(only_missing=False):
	from hmis.engine.vitals import DEFAULT_ADULT_RANGES
	from hmis.utils.context import detect_fields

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
