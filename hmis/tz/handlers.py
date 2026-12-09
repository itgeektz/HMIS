"""Tanzania pack rules hms_tz kept inside its copies of Healthcare doctypes (NHIF coverage)."""

import frappe
from frappe.utils import cint


def _source_encounter(doc):
	name = doc.get("order_group") or (doc.get("ref_docname") if doc.get("ref_doctype") == "Patient Encounter" else None)
	if name and doc.get("source_doc") in (None, "", "Patient Encounter") and frappe.db.exists("Patient Encounter", name):
		return frappe.get_doc("Patient Encounter", name)
	return None


def therapy_plan_before_insert(doc, method=None):
	"""Therapies cancelled, over the coverage limit or not available in-house are not planned; the plan
	carries the encounter's appointment, age, sex and coverage plan (hms_tz create_therapy_plan)."""
	enc = _source_encounter(doc)
	if not enc:
		return
	skip = {r.therapy_type for r in enc.get("therapies") or []
		if cint(r.get("is_cancelled")) or cint(r.get("hms_tz_is_limit_exceeded")) or cint(r.get("is_not_available_inhouse"))}
	prescribe = {r.therapy_type: cint(r.get("prescribe")) for r in enc.get("therapies") or []}
	doc.therapy_plan_details = [r for r in doc.therapy_plan_details if r.therapy_type not in skip]
	for r in doc.therapy_plan_details:
		if r.meta.has_field("prescribe"):
			r.prescribe = prescribe.get(r.therapy_type, 0)
	if not doc.therapy_plan_details:
		frappe.throw(frappe._("No therapy can be planned: all were cancelled, over the coverage limit or not available in-house."))
	for src, dst in (("appointment", "hms_tz_appointment"), ("patient_age", "hms_tz_patient_age"), ("patient_sex", "hms_tz_patient_sex"),
		("insurance_coverage_plan", "hms_tz_insurance_coverage_plan"), ("company", "company")):
		if doc.meta.has_field(dst) and enc.get(src):
			doc.set(dst, enc.get(src))
	for f, v in (("ref_doctype", "Patient Encounter"), ("ref_docname", enc.name)):
		if doc.meta.has_field(f):
			doc.set(f, v)


def therapy_plan_after_insert(doc, method=None):
	enc = _source_encounter(doc)
	if enc and enc.meta.has_field("therapy_plan"):
		frappe.db.set_value("Patient Encounter", enc.name, "therapy_plan", doc.name, update_modified=False)
