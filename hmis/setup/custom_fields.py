"""Custom fields added to core Healthcare / ERPNext doctypes.

Only created for doctypes that exist on the site, so the same app installs on
plain healthcare v14..v17 and on sites that also run hms_tz.
"""

from __future__ import annotations

from hmis.constants import ORDER_CHILD_DOCTYPES


def _f(fieldname, fieldtype, label, insert_after, **kw):
	d = {"fieldname": fieldname, "fieldtype": fieldtype, "label": label, "insert_after": insert_after}
	d.update(kw)
	return d


def get_custom_fields():
	order_fields = [
		_f("hmis_payer", "Data", "Payer (HMIS)", "", read_only=1, in_list_view=0, allow_on_submit=1),
		_f("hmis_check_status", "Data", "Check Status", "hmis_payer", read_only=1, hidden=1),
		_f("hmis_patient_pays", "Check", "Patient Pays (Cash)", "hmis_check_status"),
		_f("hmis_preauth_number", "Data", "Pre-auth No.", "hmis_patient_pays"),
		_f("hmis_override_reason", "Small Text", "Override Reason", "hmis_preauth_number", description="Required to proceed when a check blocks this order"),
	]
	fields = {
		"Patient": [
			_f("hmis_sb_security", "Section Break", "Record Security & Allergies", "", collapsible=1),
			_f("hmis_restricted", "Check", "Restricted Records", "hmis_sb_security", description="VIP / staff / sensitive patient: only treating clinicians, grants and the record authority can open clinical records"),
			_f("hmis_restricted_reason", "Small Text", "Restriction Reason", "hmis_restricted", depends_on="hmis_restricted"),
			_f("hmis_allergies", "Table", "Allergies (coded)", "hmis_restricted_reason", options="HMIS Patient Allergy"),
			_f("hmis_sb_cr", "Section Break", "Client Registry (DHA)", "hmis_allergies", collapsible=1),
			_f("hmis_id_type", "Select", "ID Type", "hmis_sb_cr", options="National ID\nPassport\nBirth Certificate\nAlien ID\nRefugee ID\nMandate Number", default="National ID"),
			_f("hmis_id_number", "Data", "ID Number", "hmis_id_type"),
			_f("hmis_cr_id", "Data", "Client Registry ID", "hmis_id_number", read_only=1, unique=0),
			_f("hmis_cr_verified_on", "Datetime", "CR Verified On", "hmis_cr_id", read_only=1),
			_f("hmis_deceased", "Check", "Deceased (registry)", "hmis_cr_verified_on", read_only=1),
		],
		"Healthcare Practitioner": [
			_f("hmis_sb_hwr", "Section Break", "Health Worker Registry (DHA)", "", collapsible=1),
			_f("hmis_cadre", "Select", "Cadre", "hmis_sb_hwr", options="\nDoctor\nDentist\nClinical Officer\nNurse\nMidwife\nPharmacist"),
			_f("hmis_regulator", "Select", "Regulator", "hmis_cadre", options="\nKMPDC\nCOC\nNCK\nPPB", description="Doctors KMPDC, clinical officers COC, nurses NCK, pharmacy PPB"),
			_f("hmis_registration_number", "Data", "Registration Number", "hmis_regulator"),
			_f("hmis_licence_active", "Check", "Licence Active (registry)", "hmis_registration_number", read_only=1),
			_f("hmis_hwr_verified_on", "Datetime", "Registry Checked On", "hmis_licence_active", read_only=1),
		],
		"Patient Appointment": [
			_f("hmis_visit", "Link", "Patient Visit", "", options="Patient Visit", read_only=1, allow_on_submit=1),
			_f("hmis_queue_token", "Link", "Queue Token", "hmis_visit", options="HMIS Queue Token", read_only=1, allow_on_submit=1),
			_f("hmis_needs_reschedule", "Check", "Needs Rescheduling (leave)", "hmis_queue_token", read_only=1, allow_on_submit=1),
		],
		"Vital Signs": [
			_f("hmis_sb_vitals", "Section Break", "Early Warning (NEWS2)", "bp"),
			_f("hmis_spo2", "Float", "SpO2 (%)", "hmis_sb_vitals"),
			_f("hmis_on_oxygen", "Check", "On Supplemental Oxygen", "hmis_spo2"),
			_f("hmis_consciousness", "Select", "Consciousness (ACVPU)", "hmis_on_oxygen", options="Alert\nNew Confusion\nVoice\nPain\nUnresponsive", default="Alert"),
			_f("hmis_cb_vitals", "Column Break", "", "hmis_consciousness"),
			_f("hmis_blood_glucose", "Float", "Blood Glucose (mmol/L)", "hmis_cb_vitals"),
			_f("hmis_pain_score", "Int", "Pain Score (0-10)", "hmis_blood_glucose"),
			_f("hmis_news2_score", "Int", "NEWS2 Score", "hmis_pain_score", read_only=1, bold=1),
			_f("hmis_news2_risk", "Data", "NEWS2 Risk", "hmis_news2_score", read_only=1),
			_f("hmis_vital_flags", "Small Text", "Abnormal Flags", "hmis_news2_risk", read_only=1, hidden=1),
			_f("hmis_visit", "Link", "Patient Visit", "hmis_vital_flags", options="Patient Visit", read_only=1),
		],
		"Patient Encounter": [
			_f("hmis_visit", "Link", "Patient Visit", "appointment", options="Patient Visit", read_only=1),
			_f("hmis_restricted", "Check", "Restricted (sensitive diagnosis)", "hmis_visit", read_only=1),
			_f("hmis_warehouse", "Link", "Dispensing Warehouse", "hmis_restricted", options="Warehouse", description="Overrides the company default pharmacy"),
			_f("hmis_sb_dx", "Section Break", "Diagnosis (ICD-11)", "hmis_warehouse"),
			_f("hmis_icd11_diagnoses", "Table", "ICD-11 Diagnoses", "hmis_sb_dx", options="HMIS Encounter Diagnosis"),
			_f("hmis_order_check_html", "HTML", "Order Checks", "hmis_icd11_diagnoses"),
			_f("hmis_order_checks", "Long Text", "Order Check Data", "hmis_order_check_html", hidden=1, read_only=1, no_copy=1),
		],
		"Employee": [
			_f("hmis_sb_clinical", "Section Break", "Clinical Role (HMIS)", "", collapsible=1),
			_f("hmis_staff_type", "Select", "Clinical Staff Type", "hmis_sb_clinical", options="\nDoctor\nNurse\nLaboratory\nRadiology\nPharmacy\nMedical Records\nFront Desk\nOther"),
			_f("hmis_medical_department", "Link", "Medical Department", "hmis_staff_type", options="Medical Department"),
			_f("hmis_practitioner", "Link", "Healthcare Practitioner", "hmis_medical_department", options="Healthcare Practitioner", read_only=1),
			_f("hmis_credentials", "Table", "Licences & Credentials", "hmis_practitioner", options="HMIS Staff Credential"),
		],
		"Department": [
			_f("hmis_medical_department", "Link", "Medical Department (HMIS)", "department_name", options="Medical Department"),
		],
		"Item": [
			_f("hmis_generic_name", "Data", "Generic / Active Ingredient", "item_group", description="Used for allergy checks"),
		],
		"Sales Invoice": [
			_f("hmis_sb", "Section Break", "HMIS", "customer", collapsible=1),
			_f("hmis_patient", "Link", "Patient (HMIS)", "hmis_sb", options="Patient"),
			_f("hmis_visit", "Link", "Patient Visit", "hmis_patient", options="Patient Visit"),
			_f("hmis_discount_adjusts_doctor_share", "Check", "Discount Adjusts Doctor Share", "hmis_visit",
				description="Tick when the discount on this bill should also reduce doctors' share bases (each line can be ticked separately)"),
			_f("hmis_payer_role", "Select", "Bill To", "hmis_visit", options="\nPayer\nPatient"),
			_f("hmis_cb", "Column Break", "", "hmis_payer_role"),
			_f("hmis_patient_policy", "Link", "Patient Policy", "hmis_cb", options="HMIS Patient Policy", depends_on="eval:doc.hmis_payer_role=='Payer'"),
			_f("hmis_payer_plan", "Link", "Payer Plan", "hmis_patient_policy", options="HMIS Payer Plan", read_only=1, fetch_from="hmis_patient_policy.payer_plan"),
			_f("hmis_preauth_number", "Data", "Pre-auth No.", "hmis_payer_plan"),
		],
		"Sales Invoice Item": [
			_f("hmis_payer_share_reason", "Data", "Share Reason", "description", read_only=1),
			_f("hmis_order_kind", "Data", "Order Kind", "hmis_payer_share_reason", read_only=1, hidden=1),
			_f("hmis_performing_practitioner", "Link", "Performing Doctor", "hmis_order_kind", options="Healthcare Practitioner", allow_on_submit=1),
			_f("hmis_ordering_practitioner", "Link", "Ordering Doctor", "hmis_performing_practitioner", options="Healthcare Practitioner", allow_on_submit=1),
			_f("hmis_authorising_practitioner", "Link", "Authorising Doctor", "hmis_ordering_practitioner", options="Healthcare Practitioner", allow_on_submit=1),
			_f("hmis_discount_adjusts_doctor_share", "Check", "Discount Adjusts Doctor Share", "hmis_authorising_practitioner",
				description="Tick when this line's discount should also reduce the doctor's share base"),
			_f("hmis_evidence_doctype", "Link", "Evidence Type", "hmis_discount_adjusts_doctor_share", options="DocType", read_only=1, hidden=1),
			_f("hmis_evidence_name", "Dynamic Link", "Evidence", "hmis_evidence_doctype", options="hmis_evidence_doctype", read_only=1, hidden=1),
		],
	}
	fields["Clinical Procedure"] = [
		_f("hmis_sb_team", "Section Break", "Procedure Team (HMIS)", "", collapsible=1),
		_f("hmis_team", "Table", "Team", "hmis_sb_team", options="HMIS Procedure Team Member", description="Who performed: surgeon, anaesthetist, assistant. Doctor share is paid from this, not from the booking"),
		_f("hmis_op_note_signed", "Check", "Operation Note Signed", "hmis_team"),
	]
	fields["Lab Test"] = [
		_f("hmis_authorising_practitioner", "Link", "Authorised By (Doctor)", "", options="Healthcare Practitioner", description="Pathologist / radiologist who verified the result"),
	]
	fields["Healthcare Service Unit"] = [
		_f("hmis_sb_bed", "Section Break", "Bed (HMIS)", "", collapsible=1),
		_f("hmis_bed_status", "Link", "Bed Status", "hmis_sb_bed", options="HMIS Bed Status", read_only=1, in_list_view=1, in_standard_filter=1),
		_f("hmis_admission", "Link", "Current Admission", "hmis_bed_status", options="HMIS Admission", read_only=1),
		_f("hmis_nursing_station", "Link", "Nursing Station", "hmis_admission", options="HMIS Nursing Station", read_only=1),
		_f("hmis_bed_gender", "Select", "Bed Gender", "hmis_nursing_station", options="Any\nMale\nFemale", default="Any"),
		_f("hmis_isolation", "Check", "Isolation Bed", "hmis_bed_gender"),
	]
	fields["Patient"] += [
		_f("hmis_unknown", "Check", "Unidentified Patient", "hmis_deceased", read_only=1, description="Registered at emergency without identity; identify from the Emergency Registration"),
	]
	fields["Medical Department"] = [
		_f("hmis_sb_ip", "Section Break", "Inpatient (HMIS)", "", collapsible=1),
		_f("hmis_discharge_template", "Link", "Discharge Summary Template", "hmis_sb_ip", options="HMIS Discharge Summary Template"),
	]
	fields["Item"] = [
		_f("hmis_sb_med", "Section Break", "Medication Safety (HMIS)", "", collapsible=1),
		_f("hmis_high_alert", "Check", "High-alert Medicine", "hmis_sb_med", description="Needs a second nurse's check at administration"),
		_f("hmis_controlled", "Check", "Controlled Drug", "hmis_high_alert", description="Two signatures and a running register"),
	]
	for dt in ORDER_CHILD_DOCTYPES:
		fields[dt] = [dict(f) for f in order_fields]
	fields["Drug Prescription"].insert(
		0,
		_f("hmis_qty", "Float", "Dispense Qty", "", description="Leave empty to calculate from dosage, period and interval"),
	)
	fields["Drug Prescription"][1]["insert_after"] = "hmis_qty"
	return fields


def install_custom_fields():
	import frappe
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	from hmis import compat

	todo = {}
	for dt, fields in get_custom_fields().items():
		if not compat.doctype_exists(dt):
			continue
		meta = frappe.get_meta(dt)
		core = [df.fieldname for df in meta.fields if not df.fieldname.startswith("hmis_")]
		anchor = core[-1] if core else None  # stable: never one of our own fields
		prepared = []
		last = None
		for f in fields:
			f = dict(f)
			if not f.get("insert_after") or not (meta.has_field(f["insert_after"]) or f["insert_after"] == last or any(p["fieldname"] == f["insert_after"] for p in prepared)):
				f["insert_after"] = last or anchor
			prepared.append(f)
			last = f["fieldname"]
		changed = [f for f in prepared if _needs_update(dt, f)]
		if changed:
			todo[dt] = changed
	if todo:
		create_custom_fields(todo, update=True)
	return list(todo)


_COMPARE = ("fieldtype", "label", "options", "insert_after", "read_only", "hidden", "depends_on", "fetch_from", "allow_on_submit", "default")


def _needs_update(dt, f):
	"""Only touch custom fields that are missing or differ: re-saving unchanged
	fields on every migrate is slow and, on v16, re-runs asset-dependent checks."""
	import frappe

	existing = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": f["fieldname"]}, list(_COMPARE), as_dict=True)
	if not existing:
		return True
	for k in _COMPARE:
		want = f.get(k)
		have = existing.get(k)
		if k in ("read_only", "hidden", "allow_on_submit"):
			if int(want or 0) != int(have or 0):
				return True
		elif (want or None) != (have or None):
			return True
	return False


def remove_custom_fields():
	import frappe

	for dt, fields in get_custom_fields().items():
		for f in fields:
			name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": f["fieldname"]})
			if name:
				frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
