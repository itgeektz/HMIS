"""Hospital rules taken from hms_tz's copies of Healthcare doctypes.

They are hospital practice, not Tanzanian law, so they live in HMIS core behind switches in
HMIS Settings > Hospital Rules. A site moving from hms_tz gets them switched on.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, getdate, today


def _on(field):
	try:
		return cint(frappe.db.get_single_value("HMIS Settings", field))
	except Exception:
		return 0


# --------------------------------------------------------------------------- appointments


def guard_cancellation(appointment_id, status):
	"""Before an appointment is cancelled: encounters and invoices must be dealt with first."""
	if status not in ("Cancelled",) or not _on("guard_appointment_cancellation"):
		return
	encounters = frappe.get_all("Patient Encounter", filters={"appointment": appointment_id}, fields=["name", "docstatus"])
	if len([e for e in encounters if e.docstatus == 1]) > 1:
		frappe.throw(_("This appointment has more than one submitted encounter. It cannot be cancelled."))
	for e in encounters:
		if e.docstatus == 1:
			frappe.throw(_("This appointment has a submitted encounter {0}. Cancel the encounter first.").format(e.name))
	if frappe.db.get_value("Patient Appointment", appointment_id, "ref_sales_invoice"):
		frappe.throw(_("This appointment is already invoiced. Cancel or return the invoice first."))
	for e in encounters:
		if e.docstatus == 0:
			frappe.get_doc("Patient Encounter", e.name).delete(ignore_permissions=True)


def stale_appointments(on=None):
	"""Yesterday's appointments still open, without a submitted encounter or an invoice."""
	day = add_days(getdate(on or today()), -1)
	rows = frappe.db.sql(
		"""select a.name from `tabPatient Appointment` a
		where a.appointment_date=%s and a.status in ('Open', 'Scheduled') and ifnull(a.ref_sales_invoice, '')=''
		and ifnull(a.inpatient_record, '')=''
		and not exists (select 1 from `tabPatient Encounter` e where e.appointment=a.name and e.docstatus=1)""",
		day,
	)
	return [r[0] for r in rows]


def cancel_stale_appointments():
	"""Daily: cancel yesterday's open appointments nobody saw (hms_tz cancel_open_appointment)."""
	if not _on("auto_cancel_stale_appointments"):
		return
	from hmis.events.patient_appointment import update_status

	for name in stale_appointments():
		try:
			update_status(name, "Cancelled")
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), f"Auto-cancel appointment {name}")


# --------------------------------------------------------------------------- inpatient discharge


def _unbilled(ir):
	out = []
	for row in ir.get("inpatient_occupancies") or []:
		if cint(row.get("is_confirmed")) and not cint(row.get("invoiced")):
			out.append(_("Bed {0} (row {1})").format(row.service_unit, row.idx))
	for row in ir.get("inpatient_consultancy") or []:  # hms_tz table, present when the Tanzania pack is on
		if cint(row.get("is_confirmed")) and not cint(row.get("hms_tz_invoiced")):
			out.append(_("Consultation {0} (row {1})").format(row.get("consultation_item"), row.idx))
	if frappe.get_meta("Patient Appointment").has_field("invoiced"):
		for a in frappe.get_all("Patient Appointment", filters={"inpatient_record": ir.name, "docstatus": ("<", 2), "invoiced": 0,
			"status": ("!=", "Cancelled")}, pluck="name"):
			out.append(_("Appointment {0}").format(a))
	return out


def _pending_orders(ir):
	"""Returns (blocking, warnings) for orders of this admission that are still open."""
	block, warn = [], []
	if frappe.db.exists("DocType", "LRPMT Returns"):
		for d in frappe.get_all("LRPMT Returns", filters={"inpatient_record": ir.name, "docstatus": 0}, pluck="name"):
			block.append(_("Returns {0} not submitted").format(d))
	encounters = frappe.get_all("Patient Encounter", filters={"inpatient_record": ir.name}, pluck="name")
	if encounters:
		has_wf = frappe.get_meta("Clinical Procedure").has_field("workflow_state")
		flt = {"patient": ir.patient, "docstatus": 0}
		if frappe.get_meta("Clinical Procedure").has_field("ref_docname"):
			flt["ref_docname"] = ("in", encounters)
		else:
			flt["inpatient_record"] = ir.name
		if has_wf:
			flt["workflow_state"] = ("!=", "Not Serviced")
		for d in frappe.get_all("Clinical Procedure", filters=flt, fields=["name", "procedure_template"]):
			block.append(_("Procedure {0} ({1}) not submitted").format(d.procedure_template, d.name))
		for dt, label in (("Lab Test", _("Lab test")), ("Radiology Examination", _("Radiology"))):
			if frappe.db.exists("DocType", dt) and frappe.get_meta(dt).has_field("ref_docname"):
				for d in frappe.get_all(dt, filters={"patient": ir.patient, "ref_docname": ("in", encounters), "docstatus": 0}, pluck="name"):
					warn.append(_("{0} {1} not submitted").format(label, d))
		if frappe.get_meta("Delivery Note").has_field("reference_name"):
			for d in frappe.get_all("Delivery Note", filters={"reference_name": ("in", encounters), "docstatus": 0, "is_return": 0}, pluck="name"):
				warn.append(_("Delivery Note {0} not submitted").format(d))
	return block, warn


def inpatient_record_validate(doc, method=None):
	before = doc.get_doc_before_save()
	old = before.status if before else None
	if doc.status == old:
		return
	if doc.status in ("Discharge Scheduled", "Discharged"):
		if old == "Admission Scheduled" or (not old and doc.status == "Discharge Scheduled"):
			frappe.throw(_("The patient was not admitted. Admit the patient before scheduling discharge."))
		mode = frappe.db.get_single_value("HMIS Settings", "discharge_pending_orders") or "Off"
		if mode != "Off":
			block, warn = _pending_orders(doc)
			if block and mode == "Block":
				frappe.throw("<br>".join(block), title=_("Close these before discharge"))
			if block or warn:
				frappe.msgprint("<br>".join(block + warn), title=_("Open orders"), indicator="orange")
	if doc.status == "Discharged" and _on("block_discharge_unbilled") and not doc.get("insurance_subscription") \
		and not cint(frappe.get_cached_value("Company", doc.company, "allow_discharge_patient_with_pending_unbilled_invoices") or 0):
		pending = _unbilled(doc)
		if pending:
			frappe.throw(_("Cannot discharge: these are not billed yet:") + "<br>" + "<br>".join(pending), title=_("Unbilled items"))


# --------------------------------------------------------------------------- masters


def no_delete_disable_instead(doc, method=None):
	if _on("masters_disable_not_delete") and not frappe.flags.in_test_cleanup:
		frappe.throw(_("Not permitted. Disable the {0} instead of deleting it.").format(_(doc.doctype)))


def billable_rate_required(doc, method=None):
	if not _on("masters_disable_not_delete"):
		return
	rate_field = {"Lab Test Template": "lab_test_rate", "Healthcare Service Unit Type": "rate", "Clinical Procedure Template": "rate",
		"Therapy Type": "rate"}.get(doc.doctype)
	if rate_field and cint(doc.get("is_billable")) and not cint(doc.get("disabled")) and (doc.get(rate_field) or 0) <= 0:
		frappe.throw(_("Standard selling rate must be greater than zero for a billable {0}.").format(_(doc.doctype)))
