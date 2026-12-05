"""Healthcare creates a User Permission (user -> own Healthcare Practitioner) that
applies to *all* doctypes. On every doctype with a practitioner link (Patient
Encounter, Lab Test, Vital Signs ...) that hides records authored by other
practitioners, which silently defeats care relationships, specialty sharing
and break-glass. When HMIS record access is enforced, that permission is
narrowed to the Healthcare Practitioner doctype itself; HMIS decides the rest.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint


def narrow_user_permission(practitioner: str, user: str | None):
	if not user:
		return 0
	changed = 0
	for up in frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Healthcare Practitioner", "for_value": practitioner},
		fields=["name", "apply_to_all_doctypes", "applicable_for"],
	):
		if cint(up.apply_to_all_doctypes) or up.applicable_for != "Healthcare Practitioner":
			frappe.db.set_value(
				"User Permission",
				up.name,
				{"apply_to_all_doctypes": 0, "applicable_for": "Healthcare Practitioner"},
				update_modified=False,
			)
			changed += 1
	if changed:
		frappe.cache().hdel("user_permissions", user)
	return changed


def on_update(doc, method=None):
	if not cint(frappe.db.get_single_value("HMIS Settings", "enforce_record_access")):
		return
	narrow_user_permission(doc.name, doc.get("user_id"))


def narrow_all():
	"""Run on install/migrate for existing practitioners."""
	if not cint(frappe.db.get_single_value("HMIS Settings", "enforce_record_access")):
		return 0
	total = 0
	for p in frappe.get_all("Healthcare Practitioner", filters={"user_id": ("is", "set")}, fields=["name", "user_id"]):
		total += narrow_user_permission(p.name, p.user_id)
	return total


def narrow_all_hook(doc=None, method=None):
	narrow_all()
