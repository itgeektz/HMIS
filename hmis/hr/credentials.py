"""Practising licences and certifications held on Employee (HMIS Staff Credential
rows). Expired mandatory credentials block prescribing, record access or
appointments according to each Credential Type."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

from hmis.engine import workforce as W
from hmis.utils.context import settings

KEY = "hmis:credential_blocks"


def credential_types():
	out = []
	for t in frappe.get_all(
		"HMIS Credential Type",
		fields=["name", "staff_types", "mandatory", "block_prescribing", "block_record_access", "block_appointments", "warn_days", "grace_days"],
	):
		blocks = set()
		if cint(t.block_prescribing):
			blocks.add("Prescribing")
		if cint(t.block_record_access):
			blocks.add("Record Access")
		if cint(t.block_appointments):
			blocks.add("Appointments")
		out.append(
			W.CredentialType(
				t.name,
				{x.strip() for x in (t.staff_types or "").splitlines() if x.strip()},
				blocks,
				cint(t.warn_days),
				cint(t.grace_days),
				bool(cint(t.mandatory)),
			)
		)
	return out


def statuses_for(employee, today=None):
	if not employee:
		return []
	staff_type = frappe.db.get_value("Employee", employee, "hmis_staff_type") or "Doctor"
	creds = [
		W.Credential(r.credential_type, getdate(r.valid_till) if r.valid_till else None, getdate(r.valid_from) if r.valid_from else None, bool(cint(r.verified)), r.number or "")
		for r in frappe.get_all(
			"HMIS Staff Credential",
			filters={"parent": employee, "parenttype": "Employee"},
			fields=["credential_type", "valid_till", "valid_from", "verified", "number"],
		)
	]
	return W.credential_status(credential_types(), creds, staff_type, getdate(today or nowdate()))


def blocked(employee) -> set:
	if not employee or not cint(settings().get("credential_check")):
		return set()
	cache = frappe.cache().get_value(KEY) or {}
	key = f"{employee}:{nowdate()}"
	if key not in cache:
		cache[key] = sorted(W.blocked_actions(statuses_for(employee)))
		frappe.cache().set_value(KEY, cache, expires_in_sec=3600)
	return set(cache[key])


def clear_cache(doc=None, method=None):
	frappe.cache().delete_value(KEY)
	from hmis.utils.context import clear_user_cache

	clear_user_cache()


def assert_allowed(employee, action, what=""):
	if action in blocked(employee):
		msgs = [s.message for s in statuses_for(employee) if action in s.blocks]
		frappe.throw(
			_("{0} is blocked for {1}: {2}").format(action, what or employee, "; ".join(msgs)),
			title=_("Credential expired or missing"),
		)


def employee_for_user(user):
	return frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")


# --------------------------------------------------------------------------- hooks
def validate_encounter_prescriber(doc, method=None):
	"""Patient Encounter before_submit: the practitioner must hold valid prescribing credentials."""
	from hmis.hr.staff import employee_for_practitioner

	has_orders = any(doc.get(t) for t in ("drug_prescription", "lab_test_prescription", "procedure_prescription") if doc.meta.has_field(t))
	if has_orders:
		assert_allowed(employee_for_practitioner(doc.practitioner), "Prescribing", doc.practitioner)


def notify_expiring():
	"""Daily: remind HR and the employee about credentials entering the warning window or expired."""
	hr_users = frappe.get_all("Has Role", filters={"role": "HR Manager", "parenttype": "User"}, pluck="parent", distinct=True)
	for emp in frappe.get_all("Employee", filters={"status": "Active", "hmis_staff_type": ("is", "set")}, fields=["name", "employee_name", "user_id"]):
		bad = [s for s in statuses_for(emp.name) if s.status in (W.EXPIRING, W.EXPIRED, W.MISSING, W.GRACE)]
		if not bad:
			continue
		recipients = [u for u in hr_users if u not in ("Administrator",)] + ([emp.user_id] if emp.user_id else [])
		if recipients:
			frappe.sendmail(
				recipients=recipients,
				subject=_("Credentials need attention: {0}").format(emp.employee_name),
				message="<br>".join(frappe.utils.escape_html(s.message) for s in bad),
				now=False,
			)
	clear_cache()
