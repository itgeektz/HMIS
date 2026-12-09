"""Appointment and consultation registration go hand in hand: every appointment
owns exactly one Patient Visit, created with it and cancelled with it."""

from __future__ import annotations

import frappe
from frappe.utils import cint


def _visit_name(appointment):
	return frappe.db.get_value("Patient Visit", {"appointment": appointment, "docstatus": ("<", 2)}, "name")


def after_insert(doc, method=None):
	if getattr(doc.flags, "hmis_skip_visit", False):
		return
	if not cint(frappe.get_cached_doc("HMIS Settings").auto_create_visit_from_appointment):
		return
	ensure_visit(doc)


def ensure_visit(appt, status="Booked", payer_type=None, patient_policy=None, service_point=None):
	name = _visit_name(appt.name)
	if name:
		return frappe.get_doc("Patient Visit", name)
	visit = frappe.get_doc(
		{
			"doctype": "Patient Visit",
			"patient": appt.patient,
			"company": appt.company,
			"visit_date": appt.appointment_date,
			"status": status,
			"visit_type": "Follow-up" if appt.get("follow_up") else "OPD",
			"practitioner": appt.practitioner,
			"medical_department": appt.department,
			"appointment": appt.name,
			"service_point": service_point,
			"payer_type": payer_type or ("Insurance" if patient_policy else "Cash"),
			"patient_policy": patient_policy,
		}
	)
	visit.flags.ignore_permissions = True
	visit.insert()
	if appt.meta.has_field("hmis_visit"):
		appt.db_set("hmis_visit", visit.name, update_modified=False)
	return visit


def on_update(doc, method=None):
	name = _visit_name(doc.name)
	if not name:
		return
	visit = frappe.get_doc("Patient Visit", name)
	changed = False
	if doc.status == "Cancelled" and visit.status != "Cancelled":
		visit.status, changed = "Cancelled", True
	for src, dst in (("practitioner", "practitioner"), ("department", "medical_department"), ("appointment_date", "visit_date")):
		if doc.get(src) and str(visit.get(dst)) != str(doc.get(src)) and visit.status in ("Booked", "Registered"):
			visit.set(dst, doc.get(src))
			changed = True
	if changed:
		visit.flags.ignore_permissions = True
		visit.save()


def on_cancel(doc, method=None):
	name = _visit_name(doc.name)
	if name:
		frappe.db.set_value("Patient Visit", name, "status", "Cancelled")


@frappe.whitelist()
def update_status(appointment_id, status):
	"""Wraps healthcare's update_status (a raw set_value that fires no hooks) so
	the Patient Visit follows cancellations/reopenings made from the calendar."""
	from hmis.healthcare.doctype.patient_appointment.patient_appointment import update_status as _core
	from hmis.rules.hospital import guard_cancellation

	guard_cancellation(appointment_id, status)
	out = _core(appointment_id, status)
	sync_visit_status(appointment_id)
	return out


def sync_visit_status(appointment_id):
	status = frappe.db.get_value("Patient Appointment", appointment_id, "status")
	name = _visit_name(appointment_id)
	if not name:
		return
	current = frappe.db.get_value("Patient Visit", name, "status")
	if status == "Cancelled" and current != "Cancelled":
		frappe.db.set_value("Patient Visit", name, "status", "Cancelled")
	elif status != "Cancelled" and current == "Cancelled":
		frappe.db.set_value("Patient Visit", name, "status", "Booked")
