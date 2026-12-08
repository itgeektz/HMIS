"""Worklist endpoints for the inpatient pages."""

import frappe
from frappe.utils import add_to_date, now_datetime


@frappe.whitelist()
def station_worklist(station):
	frappe.has_permission("HMIS Admission", "read", throw=True)
	open_states = ["Bed Reserved", "Admitted", "Discharge Initiated", "Ready for Billing", "Bill Locked"]
	pats = frappe.get_all("HMIS Admission", filters={"nursing_station": station, "status": ["in", open_states]},
		fields=["name", "patient", "patient_name", "bed", "status", "emergency", "visit"], order_by="bed")
	for p in pats:
		p.bed_label = frappe.db.get_value("Healthcare Service Unit", p.bed, "healthcare_service_unit_name") if p.bed else None
		p.news2_risk = frappe.db.get_value("Patient Visit", p.visit, "news2_risk") if p.visit else None
	names = [p.name for p in pats if p.status != "Bed Reserved"] or [""]
	due = frappe.db.sql("""select m.name, m.admission, m.item_code, m.scheduled, m.status, o.high_alert, a.patient_name
		from `tabHMIS MAR Entry` m join `tabHMIS IP Medication Order` o on o.name=m.`order` join `tabHMIS Admission` a on a.name=m.admission
		where m.admission in %(adm)s and ((m.status='Due' and m.scheduled <= %(until)s) or (m.status='Missed' and m.scheduled >= %(since)s))
		order by m.scheduled limit 200""", {"adm": names, "until": add_to_date(now_datetime(), hours=2), "since": add_to_date(now_datetime(), hours=-24)}, as_dict=True)
	arrivals = [{"admission": p.name, "patient_name": p.patient_name, "bed": p.bed, "kind": "Admission"} for p in pats if p.status == "Bed Reserved"]
	for t in frappe.get_all("HMIS Transfer Request", filters={"to_station": station, "status": "Requested"}, fields=["name", "admission", "patient_name", "to_bed"]):
		arrivals.append({"admission": t.admission, "patient_name": t.patient_name, "to_bed": t.to_bed, "kind": "Transfer " + t.name})
	waiting = frappe.get_all("HMIS IP Indent", filters={"nursing_station": station, "status": "Waiting for Money"}, fields=["name", "admission", "patient"])
	for w in waiting:
		w.patient_name = frappe.db.get_value("Patient", w.patient, "patient_name") if w.patient else None
	return {"patients": pats, "due_meds": due, "arrivals": arrivals,
		"discharges": [p for p in pats if p.status in ("Discharge Initiated", "Ready for Billing", "Bill Locked")], "waiting_money": waiting}
