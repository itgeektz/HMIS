"""Admission: request, bed reservation, arrival at the ward, care team,
transfers and quick emergency registration (including unknown patients)."""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime, nowdate

from hmis.engine import inpatient as I
from hmis.ip import beds as B

SINGLE_ROLES = ("Primary Consultant", "Ward Doctor", "Primary Nurse")
OPEN = ("Requested", "Bed Reserved", "Admitted", "Discharge Initiated", "Ready for Billing", "Bill Locked")


def active_admission(patient):
	return frappe.db.get_value("HMIS Admission", {"patient": patient, "status": ["in", OPEN]}, "name")


# ------------------------------------------------------------------ request
@frappe.whitelist(methods=["POST"])
def request_admission(patient, reason, company=None, visit=None, visit_type="IP", admission_type="Elective",
	requested_room_type=None, admitting_practitioner=None, consultant=None, medical_department=None,
	provisional_diagnosis=None, expected_los_days=None):
	frappe.has_permission("HMIS Admission", "create", throw=True)
	if active_admission(patient):
		frappe.throw(_("Patient already has an open admission {0}").format(active_admission(patient)))
	v = frappe.get_doc("Patient Visit", visit) if visit else None
	adm = frappe.get_doc({
		"doctype": "HMIS Admission", "patient": patient, "visit": visit, "company": company or (v.company if v else None),
		"reason": reason, "visit_type": visit_type, "admission_type": admission_type, "requested_room_type": requested_room_type,
		"medical_department": medical_department or (v.medical_department if v else None),
		"provisional_diagnosis": provisional_diagnosis, "expected_los_days": cint(expected_los_days) or None,
		"emergency": int(bool(v and (cint(v.get("emergency")) or v.visit_type == "Emergency"))),
	})
	if adm.emergency:
		adm.admission_type = "Emergency"
	now = now_datetime()
	admitting = admitting_practitioner or (v.practitioner if v else None)
	if admitting:
		adm.append("care_team", {"role": "Admitting Doctor", "practitioner": admitting, "from_datetime": now, "active": 1})
	if consultant:
		adm.append("care_team", {"role": "Primary Consultant", "practitioner": consultant, "from_datetime": now, "active": 1})
	adm.insert()
	return adm.name


@frappe.whitelist(methods=["POST"])
def reserve_bed(admission, bed):
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	if adm.status not in ("Requested", "Bed Reserved"):
		frappe.throw(_("Admission is {0}").format(adm.status))
	B.check_bookable(bed, adm.patient)
	if adm.bed and adm.bed != bed and B.status_of(adm.bed) == "Reserved":
		B.set_status(adm.bed, "Vacant Clean")
	B.set_status(bed, "Reserved", adm.name)
	adm.bed = bed
	adm.room_type = frappe.db.get_value("Healthcare Service Unit", bed, "service_unit_type")
	adm.nursing_station = B.station_for(bed)
	adm.reserved_until = B.reservation_end()
	adm.status = "Bed Reserved"
	from hmis.ip import billing

	billing.apply_advance_rule(adm)
	adm.save()
	return {"bed": bed, "reserved_until": str(adm.reserved_until), "advance_required": adm.advance_required}


@frappe.whitelist(methods=["POST"])
def receive_at_ward(admission, scan=None):
	"""Nurse accepts the patient at the bed: the wristband (admission number or UHID) must match."""
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	if adm.status != "Bed Reserved":
		frappe.throw(_("Admission is {0}; reserve a bed first").format(adm.status))
	if scan and str(scan).strip() not in (adm.name, adm.patient):
		frappe.throw(_("Wristband does not match this admission"), title=_("Wrong patient"))
	now = now_datetime()
	B.set_status(adm.bed, "Occupied", adm.name)
	adm.status = "Admitted"
	adm.admitted_on = now
	adm.reserved_until = None
	adm.append("bed_history", {"service_unit": adm.bed, "room_type": adm.room_type, "nursing_station": adm.nursing_station, "start": now, "reason": "Admission"})
	adm.save()
	if scan:
		adm.add_comment("Info", _("Identity confirmed by wristband scan at the ward"))
	return adm.status


@frappe.whitelist(methods=["POST"])
def cancel_admission(admission, reason):
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	if adm.status not in ("Requested", "Bed Reserved"):
		frappe.throw(_("Only an admission that has not arrived at the ward can be cancelled; use discharge instead"))
	if adm.bed and B.status_of(adm.bed) == "Reserved":
		B.set_status(adm.bed, "Vacant Clean")
	adm.db_set("status", "Cancelled")
	adm.add_comment("Info", _("Cancelled: {0}").format(reason))


# ------------------------------------------------------------------ care team
@frappe.whitelist(methods=["POST"])
def set_care_team(admission, role, practitioner=None, user=None, reason=None):
	"""Add a care-team member. Consultant / ward doctor / primary nurse are single:
	the previous one is closed (a logged transfer of care)."""
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	now = now_datetime()
	if role in SINGLE_ROLES:
		for m in adm.care_team:
			if m.role == role and cint(m.active):
				if role == "Primary Consultant" and not reason:
					frappe.throw(_("Changing the consultant is a transfer of care: give a reason"))
				m.active, m.to_datetime = 0, now
	adm.append("care_team", {"role": role, "practitioner": practitioner, "user": user, "from_datetime": now, "active": 1, "reason": reason})
	adm.save()
	return [m.as_dict() for m in adm.care_team if cint(m.active)]


def care_roles_of(adm, user=None):
	"""Care-team roles the user holds on this admission now."""
	user = user or frappe.session.user
	prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": user}, "name")
	return {m.role for m in adm.care_team if cint(m.active) and ((prac and m.practitioner == prac) or m.user == user)}


def consultant_of(adm):
	for m in adm.care_team:
		if m.role == "Primary Consultant" and cint(m.active):
			return m.practitioner
	return None


# ------------------------------------------------------------------ transfers
@frappe.whitelist(methods=["POST"])
def accept_transfer(request):
	t = frappe.get_doc("HMIS Transfer Request", request)
	t.check_permission("write")
	if t.status != "Requested":
		frappe.throw(_("Transfer is {0}").format(t.status))
	adm = frappe.get_doc("HMIS Admission", t.admission)
	if adm.status not in ("Admitted", "Discharge Initiated"):
		frappe.throw(_("Patient is not in a bed"))
	B.check_bookable(t.to_bed, adm.patient)
	now = now_datetime()
	from hmis.ip import billing

	billing.post_room_charges(adm, until=now)  # charge the old room up to the move
	old = adm.bed
	for h in adm.bed_history:
		if not h.end:
			h.end = now
	B.set_status(t.to_bed, "Reserved", adm.name)
	B.set_status(t.to_bed, "Occupied", adm.name)
	B.vacate(old, adm.name)
	adm.bed = t.to_bed
	adm.room_type = frappe.db.get_value("Healthcare Service Unit", t.to_bed, "service_unit_type")
	adm.nursing_station = B.station_for(t.to_bed)
	adm.append("bed_history", {"service_unit": t.to_bed, "room_type": adm.room_type, "nursing_station": adm.nursing_station, "start": now, "reason": t.reason})
	adm.save()
	t.db_set({"status": "Accepted", "accepted_by": frappe.session.user, "moved_on": now})
	# SHA per-diem switch (ward <-> ICU) follows the room type when DHA is on
	try:
		from hmis.dha.settings import enabled

		if enabled() and adm.visit and frappe.db.get_value("Patient Visit", adm.visit, "sha_claim"):
			frappe.get_attr("hmis.dha.events.on_ip_transfer")(adm, old, t.to_bed)
	except (ImportError, AttributeError):
		pass
	return adm.bed


# ------------------------------------------------------------------ emergency registration
def register_emergency(er):
	"""Create the Patient (temporary identity if unknown) and an emergency visit."""
	if er.patient:
		return
	if cint(er.unknown_patient):
		seq = frappe.db.count("Patient", {"hmis_unknown": 1}) + 1
		first, last = I.unknown_patient_name(er.sex, er.approx_age, seq)
	else:
		if not er.first_name:
			frappe.throw(_("Enter the patient's first name, or tick Unidentified patient"))
		first, last = er.first_name, er.last_name
	p = frappe.new_doc("Patient")
	p.update({"first_name": first, "last_name": last, "sex": er.sex, "mobile": er.mobile, "hmis_unknown": cint(er.unknown_patient)})
	if er.approx_age:
		p.dob = frappe.utils.add_years(nowdate(), -cint(er.approx_age))
	p.flags.ignore_mandatory = True
	p.insert(ignore_permissions=True)
	v = frappe.get_doc({
		"doctype": "Patient Visit", "patient": p.name, "company": er.company, "visit_date": nowdate(), "visit_type": "Emergency",
		"status": "Registered", "payer_type": "Cash", "emergency": 1, "presentation_time": now_datetime(),
		"notes": "\n".join(x for x in [er.chief_complaint, er.triage_level, f"Brought by: {er.brought_by}" if er.brought_by else ""] if x),
	})
	v.flags.ignore_mandatory = True
	v.insert(ignore_permissions=True)
	er.patient, er.visit = p.name, v.name


@frappe.whitelist(methods=["POST"])
def identify_patient(registration, first_name, last_name=None, dob=None, mobile=None, id_type=None, id_number=None):
	"""Give an unknown emergency patient their real identity; history and bills stay on the same record."""
	er = frappe.get_doc("HMIS Emergency Registration", registration)
	er.check_permission("write")
	p = frappe.get_doc("Patient", er.patient)
	old = p.patient_name
	p.update({"first_name": first_name, "last_name": last_name, "hmis_unknown": 0})
	if dob:
		p.dob = dob
	if mobile:
		p.mobile = mobile
	if id_type and p.meta.has_field("hmis_id_type"):
		p.hmis_id_type, p.hmis_id_number = id_type, id_number
	p.flags.ignore_permissions = True
	p.save()
	er.db_set({"identified": 1, "identified_on": now_datetime()})
	p.add_comment("Info", _("Identified at emergency: was {0}").format(old))
	return p.patient_name


def emergency_window_open(adm_or_visit):
	"""Orders for an emergency-tagged patient skip the money check for a while after arrival."""
	from hmis.ip.settings import num

	hours = num("emergency_release_hours", 24)
	v = None
	if adm_or_visit.doctype == "HMIS Admission":
		if not cint(adm_or_visit.emergency):
			return False
		v = frappe.db.get_value("Patient Visit", adm_or_visit.visit, ["presentation_time", "creation"], as_dict=True) if adm_or_visit.visit else None
		start = (v and (v.presentation_time or v.creation)) or adm_or_visit.creation
	else:
		if not cint(adm_or_visit.get("emergency")):
			return False
		start = adm_or_visit.get("presentation_time") or adm_or_visit.creation
	return (now_datetime() - get_datetime(start)).total_seconds() <= hours * 3600
