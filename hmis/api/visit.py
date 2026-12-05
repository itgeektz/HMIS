"""Appointment + consultation registration in one step."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from hmis.api.token import issue_token, register_patient
from hmis.events.patient_appointment import ensure_visit


@frappe.whitelist(methods=["POST"])
def book_appointment_with_registration(patient, practitioner, appointment_date, appointment_time, company,
	department=None, appointment_type=None, service_unit=None, payer_type="Cash", patient_policy=None,
	service_point=None, duration=None):
	"""Creates the Patient Appointment and its Patient Visit atomically.

	The visit starts as *Booked*; it becomes *Registered* when the patient
	checks in on the day (token + geo/QR, or desk)."""
	frappe.has_permission("Patient Appointment", "create", throw=True)
	if payer_type != "Cash" and not patient_policy:
		frappe.throw(_("Select the patient's policy for {0} visits").format(payer_type))
	appt = frappe.get_doc(
		{
			"doctype": "Patient Appointment",
			"patient": patient,
			"practitioner": practitioner,
			"department": department or frappe.db.get_value("Healthcare Practitioner", practitioner, "department"),
			"appointment_date": appointment_date,
			"appointment_time": appointment_time,
			"appointment_type": appointment_type,
			"service_unit": service_unit,
			"company": company,
			"duration": duration,
		}
	)
	if appt.meta.has_field("appointment_for") and not appt.get("appointment_for"):
		appt.appointment_for = "Practitioner"  # v15+ mandatory
	if not appt.appointment_type:
		appt.appointment_type = frappe.db.get_value("Appointment Type", {}, "name")
	appt.flags.hmis_skip_visit = True
	appt.insert()
	visit = ensure_visit(appt, status="Booked", payer_type=payer_type, patient_policy=patient_policy, service_point=service_point)
	return {"appointment": appt.name, "visit": visit.name}


@frappe.whitelist(methods=["POST"])
def check_in_appointment(appointment, service_point):
	"""Front desk check-in of a booked patient: token + registration in one click."""
	appt = frappe.get_doc("Patient Appointment", appointment)
	appt.check_permission("write")
	if getdate(appt.appointment_date) != getdate(nowdate()):
		frappe.throw(_("Appointment {0} is not for today").format(appointment))
	tok = issue_token(service_point, mobile_no=frappe.db.get_value("Patient", appt.patient, "mobile"), source="Appointment", appointment=appt.name, patient=appt.patient)
	visit = ensure_visit(appt, service_point=service_point)
	res = register_patient(tok["name"], patient=appt.patient, practitioner=appt.practitioner, medical_department=appt.department,
		payer_type=visit.payer_type, patient_policy=visit.patient_policy)
	if appt.meta.has_field("hmis_queue_token"):
		appt.db_set("hmis_queue_token", tok["name"], update_modified=False)
	if appt.status in ("Scheduled", "Open"):
		appt.db_set("status", "Checked In" if "Checked In" in (appt.meta.get_field("status").options or "") else appt.status)
	return res


@frappe.whitelist()
def get_open_visit(patient, company=None):
	filters = {"patient": patient, "status": ("not in", ["Completed", "Cancelled"])}
	if company:
		filters["company"] = company
	return frappe.get_all("Patient Visit", filters=filters, fields=["*"], order_by="creation desc", limit=1)


@frappe.whitelist(methods=["POST"])
def start_encounter(visit):
	"""Doctor opens the encounter from the visit (keeps links consistent)."""
	v = frappe.get_doc("Patient Visit", visit)
	v.check_permission("read")
	if v.encounter:
		return v.encounter
	enc = frappe.new_doc("Patient Encounter")
	enc.update(
		{
			"patient": v.patient,
			"company": v.company,
			"practitioner": v.practitioner,
			"medical_department": v.medical_department,
			"appointment": v.appointment,
			"encounter_date": nowdate(),
			"hmis_visit": v.name,
		}
	)
	if enc.meta.has_field("appointment_type") and not enc.get("appointment_type"):
		# Healthcare v16 makes it mandatory on the encounter
		enc.appointment_type = (
			frappe.db.get_value("Patient Appointment", v.appointment, "appointment_type") if v.appointment else None
		) or frappe.db.get_value("Appointment Type", {}, "name")
	enc.flags.hmis_skip_checks = True
	enc.insert()
	v.db_set("encounter", enc.name)
	v.db_set("status", "In Consultation")
	return enc.name
