"""Nursing forms, clinical notes (amendment / addendum), bedside tests,
referrals, the patient history timeline and the forms offered per screen."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from hmis.engine import inpatient as I
from hmis.ip.settings import num

# ------------------------------------------------------------------ forms


def _options(field):
	out = []
	for line in (field.options or "").splitlines():
		if not line.strip():
			continue
		label, _sep, score = line.partition("|")
		out.append((label.strip(), flt(score) if score.strip() else None))
	return out


def score_form(template, data):
	"""(score, band, action, alert) for a response."""
	t = frappe.get_cached_doc("HMIS Form Template", template) if isinstance(template, str) else template
	data = data or {}
	score, scored = 0.0, False
	for f in t.fields:
		v = data.get(f.fieldname)
		if cint(f.reqd) and v in (None, "", []):
			frappe.throw(_("{0} is required").format(f.label))
		if f.fieldtype == "Select":
			for label, pts in _options(f):
				if pts is not None and str(v) == label:
					score += pts
					scored = True
		elif f.fieldtype == "Check" and flt(f.score_if_checked):
			scored = True
			if cint(v):
				score += flt(f.score_if_checked)
	if not scored:
		return None, None, None, False
	for b in t.bands:
		if flt(b.min_score) <= score <= (flt(b.max_score) if b.max_score not in (None, "") else 1e9):
			return score, b.band, b.action, bool(cint(b.alert))
	return score, None, None, False


def form_response_validate(doc, method=None):
	t = frappe.get_doc("HMIS Form Template", doc.template)
	data = json.loads(doc.data) if isinstance(doc.data, str) and doc.data else (doc.data or {})
	doc.template_version = t.version
	doc.score, doc.band, doc.action, alert = score_form(t, data)
	doc.recorded_by = doc.recorded_by or frappe.session.user
	doc.recorded_on = doc.recorded_on or now_datetime()
	if doc.admission and not doc.patient:
		doc.patient = frappe.db.get_value("HMIS Admission", doc.admission, "patient")
	doc.flags.hmis_alert = alert


def form_response_after_insert(doc, method=None):
	if doc.flags.hmis_alert and doc.admission:
		from hmis.ip import comms
		from hmis.ip.admission import consultant_of

		adm = frappe.get_doc("HMIS Admission", doc.admission)
		users = []
		c = consultant_of(adm)
		if c:
			u = frappe.db.get_value("Healthcare Practitioner", c, "user_id")
			users += [u] if u else []
		comms.event("form_alert", _("{0}: {1} score {2} ({3}). {4}").format(adm.patient_name, doc.template, doc.score, doc.band, doc.action or ""),
			users, ("HMIS Admission", adm.name))


def template_validate(doc, method=None):
	if doc.is_new():
		return
	before = doc.get_doc_before_save()
	if before and json.dumps([f.as_dict() for f in before.fields], default=str, sort_keys=True) != json.dumps(
		[f.as_dict() for f in doc.fields], default=str, sort_keys=True):
		doc.version = cint(doc.version) + 1
	names = [f.fieldname for f in doc.fields]
	if len(names) != len(set(names)):
		frappe.throw(_("Field names must be unique in a form"))


@frappe.whitelist()
def forms_for(screen, patient=None, admission=None, visit_type=None):
	"""Templates attached to a screen that fit this patient (age, sex, department, visit type)."""
	age = None
	sex = None
	dept = None
	if patient:
		dob, sex = frappe.db.get_value("Patient", patient, ["dob", "sex"]) or (None, None)
		if dob:
			age = (getdate() - getdate(dob)).days / 365.25
	if admission:
		dept, visit_type = frappe.db.get_value("HMIS Admission", admission, ["medical_department", "visit_type"])
	out = []
	for s in frappe.get_all("HMIS Form Screen", filters={"screen": screen, "parenttype": "HMIS Form Template"},
		fields=["parent", "visit_type", "min_age", "max_age", "sex", "medical_department", "mandatory_on_admission"]):
		if not cint(frappe.db.get_value("HMIS Form Template", s.parent, "enabled")):
			continue
		if s.visit_type and visit_type and s.visit_type != visit_type:
			continue
		if age is not None and ((s.min_age and age < flt(s.min_age)) or (s.max_age and age > flt(s.max_age))):
			continue
		if s.sex and sex and s.sex != sex:
			continue
		if s.medical_department and dept and s.medical_department != dept:
			continue
		out.append({"template": s.parent, "mandatory": cint(s.mandatory_on_admission),
			"form_type": frappe.db.get_value("HMIS Form Template", s.parent, "form_type")})
	return out


@frappe.whitelist()
def template_fields(template):
	t = frappe.get_doc("HMIS Form Template", template)
	return {"name": t.name, "version": t.version, "form_type": t.form_type,
		"fields": [{"section": f.section, "label": f.label, "fieldname": f.fieldname, "fieldtype": f.fieldtype,
			"options": "\n".join(o for o, _s in _options(f)) if f.fieldtype == "Select" else f.options, "reqd": f.reqd} for f in t.fields],
		"bands": [b.as_dict() for b in t.bands]}


@frappe.whitelist(methods=["POST"])
def save_form(template, data, patient=None, admission=None, visit=None):
	frappe.has_permission("HMIS Form Response", "create", throw=True)
	d = frappe.get_doc({"doctype": "HMIS Form Response", "template": template, "patient": patient, "admission": admission, "visit": visit,
		"data": data if isinstance(data, str) else json.dumps(data)})
	if admission and not patient:
		d.patient = frappe.db.get_value("HMIS Admission", admission, "patient")
	d.insert()
	return {"name": d.name, "score": d.score, "band": d.band, "action": d.action}


# ------------------------------------------------------------------ notes
def note_validate(doc, method=None):
	user = frappe.session.user
	if doc.is_new():
		doc.author = user
		if doc.note_type == "Addendum":
			if not doc.amends:
				frappe.throw(_("An addendum must name the note it amends"))
			if not doc.addendum_reason:
				frappe.throw(_("Give the reason for the addendum"))
		if doc.admission and not doc.patient:
			doc.patient = frappe.db.get_value("HMIS Admission", doc.admission, "patient")
		if not doc.practitioner:
			doc.practitioner = frappe.db.get_value("Healthcare Practitioner", {"user_id": user}, "name")
		return
	before = doc.get_doc_before_save()
	if not before:
		return
	content = ("subjective", "objective", "assessment", "plan", "body", "note_type", "patient", "admission", "restricted")
	if any(before.get(f) != doc.get(f) for f in content):
		ok, why = I.can_edit_note(doc.author, user, get_datetime(doc.creation), cint(before.signed), now_datetime(), num("note_edit_hours", 24))
		if not ok and user != "Administrator":
			frappe.throw(why, title=_("Note locked"))


@frappe.whitelist(methods=["POST"])
def sign_note(note):
	n = frappe.get_doc("HMIS Clinical Note", note)
	if n.author != frappe.session.user:
		frappe.throw(_("Only the author signs a note"))
	n.db_set({"signed": 1, "signed_on": now_datetime()})
	_ward_round_charge(n)


def _ward_round_charge(n):
	"""A signed ward-round note bills one ward visit per doctor per day (fixed-rate doctor share)."""
	from hmis.ip.settings import ip

	item = ip().get("ward_round_item")
	if n.note_type != "Ward Round" or not n.admission or not item or not n.practitioner:
		return
	day = getdate(n.signed_on or now_datetime())
	if frappe.db.exists("HMIS IP Charge", {"admission": n.admission, "item_code": item, "performing_practitioner": n.practitioner, "service_date": day, "status": "Active"}):
		return
	adm = frappe.get_doc("HMIS Admission", n.admission)
	if adm.status not in ("Admitted", "Discharge Initiated"):
		return
	from hmis.ip import billing

	c = billing.post_charge(adm, item, 1, None, "Order", ("HMIS Clinical Note", n.name), service_date=day, gated=False)
	frappe.db.set_value("HMIS IP Charge", c, {"performing_practitioner": n.practitioner, "order_kind": "Ward Round", "evidence_doctype": "HMIS Clinical Note", "evidence_name": n.name})


@frappe.whitelist(methods=["POST"])
def add_addendum(note, body, reason):
	n = frappe.get_doc("HMIS Clinical Note", note)
	n.check_permission("read")
	a = frappe.get_doc({"doctype": "HMIS Clinical Note", "note_type": "Addendum", "amends": n.name, "patient": n.patient, "admission": n.admission,
		"visit": n.visit, "body": body, "addendum_reason": reason, "restricted": n.restricted})
	a.insert()
	return a.name


# ------------------------------------------------------------------ bedside tests
def bedside_after_insert(doc, method=None):
	from hmis.ip import billing

	adm = frappe.get_doc("HMIS Admission", doc.admission)
	charge = billing.post_charge(adm, doc.test_item, 1, None, "Bedside Test", ("HMIS Bedside Test", doc.name))
	doc.db_set({"charge": charge, "performed_by": frappe.session.user, "performed_on": now_datetime(), "patient": adm.patient})


# ------------------------------------------------------------------ referrals
def referral_validate(doc, method=None):
	if not (doc.to_practitioner or doc.to_department):
		frappe.throw(_("Refer to a doctor or a specialty"))
	if doc.is_new():
		doc.patient = frappe.db.get_value("HMIS Admission", doc.admission, "patient")
		doc.from_practitioner = doc.from_practitioner or frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")


@frappe.whitelist(methods=["POST"])
def respond_referral(referral, response, co_manage=0):
	r = frappe.get_doc("HMIS IP Referral", referral)
	prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
	if not prac:
		frappe.throw(_("Only a practitioner can respond to a referral"))
	if r.to_practitioner and r.to_practitioner != prac:
		dept = frappe.db.get_value("Healthcare Practitioner", prac, "department")
		if not (r.to_department and dept == r.to_department):
			frappe.throw(_("This referral is for {0}").format(r.to_practitioner))
	r.db_set({"status": "Co-managing" if cint(co_manage) else "Seen", "accepted_by": prac, "response": response, "responded_on": now_datetime()})

	adm = frappe.get_doc("HMIS Admission", r.admission)
	if not any(m.practitioner == prac and m.role == "Referred Specialist" and cint(m.active) for m in adm.care_team):
		adm.append("care_team", {"role": "Referred Specialist", "practitioner": prac, "from_datetime": now_datetime(), "active": 1, "reason": r.name})
		adm.flags.ignore_permissions = True
		adm.save()
	frappe.get_doc({"doctype": "HMIS Clinical Note", "note_type": "Referral", "patient": r.patient, "admission": r.admission,
		"practitioner": prac, "body": response}).insert(ignore_permissions=True)
	return r.status


@frappe.whitelist(methods=["POST"])
def close_referral(referral):
	r = frappe.get_doc("HMIS IP Referral", referral)
	r.db_set("status", "Closed")
	adm = frappe.get_doc("HMIS Admission", r.admission)
	for m in adm.care_team:
		if m.role == "Referred Specialist" and m.reason == r.name and cint(m.active):
			m.active, m.to_datetime = 0, now_datetime()
	adm.flags.ignore_permissions = True
	adm.save()


# ------------------------------------------------------------------ history timeline
DOC_TYPES = {
	"Encounter": ("Patient Encounter", "encounter_date", "practitioner", "Consultation"),
	"Note": ("HMIS Clinical Note", "creation", "author", None),
	"Form": ("HMIS Form Response", "recorded_on", "recorded_by", None),
	"Vitals": ("Vital Signs", "signs_date", "owner", "Vitals"),
	"Lab": ("Lab Test", "creation", "practitioner", "Lab result"),
	"Procedure": ("Clinical Procedure", "start_date", "practitioner", "Procedure"),
	"Radiology": ("Radiology Examination", "creation", "practitioner", "Radiology"),
	"Prescription": ("HMIS IP Medication Order", "creation", "prescriber", "Prescription"),
	"Dispense": ("HMIS Dispense", "creation", "owner", "Pharmacy dispense"),
	"Discharge Summary": ("HMIS Discharge Summary", "signed_on", "signed_by", "Discharge summary"),
	"Bedside Test": ("HMIS Bedside Test", "performed_on", "performed_by", "Bedside test"),
}


@frappe.whitelist()
def history(patient, doc_types=None, author=None, date_from=None, date_to=None, visit_types=None, limit=300):
	"""One-click patient history across visits. author: mine | team | all (or a user id)."""
	frappe.has_permission("Patient", "read", patient, throw=True)
	doc_types = frappe.parse_json(doc_types) if doc_types else list(DOC_TYPES)
	me = frappe.session.user
	my_prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": me}, "name")
	team = None
	if author == "team":
		adm = frappe.db.get_value("HMIS Admission", {"patient": patient, "status": ["not in", ["Cancelled"]]}, "name", order_by="creation desc")
		team = set()
		if adm:
			for m in frappe.get_all("HMIS Care Team Member", filters={"parent": adm}, fields=["practitioner", "user"]):
				team.update(x for x in (m.practitioner, m.user, m.practitioner and frappe.db.get_value("Healthcare Practitioner", m.practitioner, "user_id")) if x)
	out = []
	for key in doc_types:
		if key not in DOC_TYPES:
			continue
		dt, date_field, author_field, label = DOC_TYPES[key]
		if not frappe.db.exists("DocType", dt):
			continue
		meta = frappe.get_meta(dt)
		if not meta.has_field("patient") or not frappe.has_permission(dt, "read"):
			continue
		filters = {"patient": patient}
		if meta.is_submittable:
			filters["docstatus"] = ["<", 2]
		dfield = date_field if (date_field == "creation" or meta.has_field(date_field)) else "creation"
		if date_from:
			filters[dfield] = [">=", date_from]
		if date_to:
			filters[dfield] = ["<=", f"{date_to} 23:59:59" if len(str(date_to)) == 10 else date_to]
		afield = author_field if (author_field in ("owner",) or meta.has_field(author_field)) else "owner"
		fields = ["name", f"{dfield} as at", f"{afield} as author"]
		for extra in ("note_type", "template", "score", "band", "item_code", "lab_test_name", "procedure_template", "status", "admission", "restricted"):
			if meta.has_field(extra):
				fields.append(extra)
		for r in frappe.get_all(dt, filters=filters, fields=fields, order_by=f"{dfield} desc", limit=int(limit)):
			if cint(r.get("restricted")) and r.author not in (me, my_prac) and not frappe.has_permission(dt, "write", r.name):
				continue
			if author == "mine" and r.author not in (me, my_prac):
				continue
			if author == "team" and team is not None and r.author not in team:
				continue
			if author and author not in ("mine", "team", "all") and r.author != author:
				continue
			title = label or r.get("note_type") or r.get("template") or dt
			detail = r.get("lab_test_name") or r.get("procedure_template") or r.get("item_code") or (f"{r.get('score')} {r.get('band') or ''}".strip() if r.get("score") is not None else "")
			out.append({"type": key, "doctype": dt, "name": r.name, "at": str(r.at) if r.at else None, "author": r.author, "title": title,
				"detail": detail, "admission": r.get("admission"), "mine": r.author in (me, my_prac)})
	if visit_types:
		wanted = set(frappe.parse_json(visit_types)) if isinstance(visit_types, str) and visit_types.startswith("[") else set(str(visit_types).split(","))
		vt = {}
		for a in {x["admission"] for x in out if x["admission"]}:
			vt[a] = {"IP": "IP", "Daycare": "Daycare", "ER Observation": "ER"}.get(frappe.db.get_value("HMIS Admission", a, "visit_type"), "IP")
		out = [x for x in out if (vt.get(x["admission"]) if x["admission"] else "OP") in wanted]
	out.sort(key=lambda x: x["at"] or "", reverse=True)
	return out[: int(limit)]
