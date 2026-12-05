"""Duty roster from HRMS: Shift Assignments, approved Leave Applications and the
employee's Holiday List decide whether a practitioner can be booked and
whether a nurse is on duty."""

from __future__ import annotations

from datetime import datetime

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, get_time, getdate, now_datetime

from hmis.engine import workforce as W
from hmis.hr.staff import employee_for_practitioner
from hmis.utils.context import settings


def _shifts(employee, d_from, d_to):
	rows = frappe.get_all(
		"Shift Assignment",
		filters={"employee": employee, "docstatus": 1, "status": "Active", "start_date": ("<=", d_to)},
		fields=["name", "shift_type", "start_date", "end_date"],
	)
	out = []
	for r in rows:
		if r.end_date and getdate(r.end_date) < getdate(d_from):
			continue
		st = frappe.get_cached_value("Shift Type", r.shift_type, ["start_time", "end_time"], as_dict=True)
		if not st:
			continue
		out.append(W.Shift(getdate(r.start_date), getdate(r.end_date) if r.end_date else None, get_time(st.start_time), get_time(st.end_time), r.name))
	return out


def _leaves(employee, d_from, d_to):
	rows = frappe.get_all(
		"Leave Application",
		filters={"employee": employee, "docstatus": 1, "status": "Approved", "from_date": ("<=", d_to), "to_date": (">=", d_from)},
		fields=["name", "from_date", "to_date", "half_day", "half_day_date", "leave_type"],
	)
	return [
		W.Leave(getdate(r.from_date), getdate(r.to_date), getdate(r.half_day_date) if cint(r.half_day) and r.half_day_date else None, r.leave_type, r.name)
		for r in rows
	]


def holiday_list_for(employee, as_on=None):
	"""ERPNext's resolver honours HRMS overrides (v16: Holiday List Assignment);
	fall back to Employee / Company fields on older versions."""
	import inspect

	try:
		from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee

		kwargs = {"raise_exception": False}
		if "as_on" in inspect.signature(get_holiday_list_for_employee).parameters:
			kwargs["as_on"] = as_on
		hl = get_holiday_list_for_employee(employee, **kwargs)
		if hl:
			return hl
	except Exception:
		pass
	hl = frappe.db.get_value("Employee", employee, "holiday_list") if frappe.get_meta("Employee").has_field("holiday_list") else None
	if not hl:
		company = frappe.db.get_value("Employee", employee, "company")
		if company and frappe.get_meta("Company").has_field("default_holiday_list"):
			hl = frappe.get_cached_value("Company", company, "default_holiday_list")
	return hl


def _holidays(employee, d_from, d_to):
	hl = holiday_list_for(employee, d_from)
	if not hl:
		return []
	return [getdate(d) for d in frappe.get_all("Holiday", filters={"parent": hl, "holiday_date": ("between", [d_from, d_to])}, pluck="holiday_date")]


def employee_availability(employee, moment: datetime, require_shift=None) -> W.Availability:
	if require_shift is None:
		require_shift = bool(cint(settings().get("require_shift_for_appointments")))
	d = moment.date()
	return W.availability(
		moment,
		_shifts(employee, add_days(d, -1), d),
		_leaves(employee, d, d),
		_holidays(employee, d, d),
		require_shift=require_shift,
	)


def practitioner_availability(practitioner, moment: datetime) -> W.Availability:
	emp = employee_for_practitioner(practitioner)
	if not emp:
		return W.Availability(True, "No employee linked", "OK")
	return employee_availability(emp, moment)


def on_duty(employee, moment=None) -> bool:
	moment = moment or now_datetime()
	a = employee_availability(employee, moment, require_shift=True)
	return a.available


# --------------------------------------------------------------------------- hooks
def validate_appointment(doc, method=None):
	if doc.status == "Cancelled" or not doc.practitioner or not doc.appointment_date:
		return
	s = settings()
	if not (cint(s.get("block_appointments_on_leave")) or cint(s.get("require_shift_for_appointments"))):
		return
	moment = get_datetime(f"{doc.appointment_date} {doc.appointment_time or '00:00:00'}")
	a = practitioner_availability(doc.practitioner, moment)
	if not a.available:
		if a.code in ("LEAVE", "HOLIDAY") and not cint(s.get("block_appointments_on_leave")):
			frappe.msgprint(_("{0}: {1}").format(doc.practitioner, a.reason), indicator="orange", alert=True)
			return
		frappe.throw(_("Practitioner {0} is not available: {1}").format(doc.practitioner, a.reason), title=_("Practitioner unavailable"))
	from hmis.hr.credentials import assert_allowed

	assert_allowed(employee_for_practitioner(doc.practitioner), "Appointments", f"booking {doc.practitioner}")


def on_leave_approved(doc, method=None):
	"""Approved leave: flag booked appointments of that practitioner for rescheduling."""
	if doc.docstatus != 1 or doc.status != "Approved":
		return
	practitioner = frappe.db.get_value("Healthcare Practitioner", {"employee": doc.employee}, "name")
	if not practitioner:
		return
	lv = W.Leave(getdate(doc.from_date), getdate(doc.to_date), getdate(doc.half_day_date) if cint(doc.get("half_day")) and doc.get("half_day_date") else None, doc.leave_type)
	appts = frappe.get_all(
		"Patient Appointment",
		filters={"practitioner": practitioner, "appointment_date": ("between", [doc.from_date, doc.to_date]), "status": ("not in", ["Cancelled", "Closed", "Checked Out"])},
		fields=["name", "patient", "patient_name", "appointment_date", "appointment_time", "company"],
	)
	conflicts = []
	for a in appts:
		m = get_datetime(f"{a.appointment_date} {a.appointment_time or '00:00:00'}")
		if not W.availability(m, leaves=[lv]).available:
			conflicts.append(a)
			if frappe.get_meta("Patient Appointment").has_field("hmis_needs_reschedule"):
				frappe.db.set_value("Patient Appointment", a.name, "hmis_needs_reschedule", 1, update_modified=False)
	if not conflicts:
		return
	desks = _front_desk_users()
	for user in desks:
		frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": user,
				"reference_type": "Leave Application",
				"reference_name": doc.name,
				"description": _("{0} appointment(s) of {1} fall in approved leave {2} to {3}: {4}").format(
					len(conflicts), practitioner, doc.from_date, doc.to_date, ", ".join(c.name for c in conflicts[:20])
				),
			}
		).insert(ignore_permissions=True)
	frappe.msgprint(_("{0} booked appointment(s) need rescheduling").format(len(conflicts)), alert=True)
	return conflicts


def _front_desk_users():
	return frappe.get_all("Has Role", filters={"role": "HMIS Front Desk", "parenttype": "User"}, pluck="parent", distinct=True)[:20]
