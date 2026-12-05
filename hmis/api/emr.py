"""Doctor's single view of a patient: history + current visit + vitals trend,
filtered record by record through the access engine and audited."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from hmis import compat
from hmis.engine.access import RecordContext, decide
from hmis.events.audit import log_access
from hmis.utils import context as C

MAX_ROWS = 200


def _allowed(doctype, row, ctx, policy, now, patient_restricted):
	cfg = C.protected_config().get(doctype)
	if not cfg:
		return True, "unprotected"
	if ctx.roles & C.bypass_roles(doctype):
		return True, "bypass_role"
	rec = RecordContext(
		doctype=doctype,
		patient=row.get(cfg["patient"]) if cfg["patient"] else None,
		company=row.get(cfg["company"]) if cfg["company"] else None,
		department=row.get(cfg["department"]) if cfg["department"] else None,
		practitioner=row.get(cfg["practitioner"]) if cfg["practitioner"] else None,
		owner=row.get("owner"),
		restricted=bool(row.get("hmis_restricted") or row.get("restricted")) or patient_restricted,
	)
	d = decide(ctx, rec, policy, now)
	return d.allowed, d.rule


def _fetch(doctype, patient, fields, order_by, limit=MAX_ROWS, extra_filters=None):
	if not compat.doctype_exists(doctype):
		return []
	meta = frappe.get_meta(doctype)
	cfg = C.protected_config().get(doctype) or {}
	wanted = set(fields) | {"name", "owner", "docstatus"}
	for k in ("company", "department", "practitioner"):
		if cfg.get(k):
			wanted.add(cfg[k])
	for f in ("hmis_restricted", "restricted"):
		if meta.has_field(f):
			wanted.add(f)
	fields = [f for f in wanted if f in ("name", "owner", "docstatus", "creation") or meta.has_field(f)]
	filters = {"patient": patient, "docstatus": ("<", 2)}
	filters.update(extra_filters or {})
	# bypass list-level conditions; every row is checked individually below
	return frappe.get_all(doctype, filters=filters, fields=fields, order_by=order_by, limit_page_length=limit, ignore_permissions=True)


@frappe.whitelist()
def get_patient_emr(patient, company=None):
	frappe.has_permission("Patient", "read", patient, throw=True)
	ctx = C.get_user_context(patient=patient)
	policy = C.get_policy()
	now = compat.now_datetime()
	p_restricted = C.patient_restricted(patient)
	hidden = {}

	def visible(doctype, rows):
		out = []
		for r in rows:
			ok, rule = _allowed(doctype, r, ctx, policy, now, p_restricted)
			if ok:
				r["_access"] = rule
				out.append(r)
			else:
				hidden[doctype] = hidden.get(doctype, 0) + 1
		return out

	pdoc = frappe.get_doc("Patient", patient)
	summary = {
		"name": pdoc.name,
		"patient_name": pdoc.patient_name,
		"sex": pdoc.get("sex"),
		"dob": pdoc.get("dob"),
		"age": C.patient_age_years(patient),
		"blood_group": pdoc.get("blood_group"),
		"mobile": pdoc.get("mobile"),
		"restricted": p_restricted,
		"allergies": [
			{"allergen": a.allergen, "type": a.allergen_type, "severity": a.severity, "reaction": a.reaction}
			for a in (pdoc.get("hmis_allergies") or [])
		],
		"allergy_text": pdoc.get("allergies"),
		"medical_history": pdoc.get("medical_history"),
		"surgical_history": pdoc.get("surgical_history"),
	}

	encounters = visible(
		"Patient Encounter",
		_fetch(
			"Patient Encounter",
			patient,
			["encounter_date", "practitioner", "practitioner_name", "medical_department", "company", "hmis_visit", "encounter_comment", "symptoms_in_print"],
			"encounter_date desc",
		),
	)
	enc_names = [e["name"] for e in encounters]

	def child(doctype, fields):
		if not enc_names or not compat.doctype_exists(doctype):
			return []
		meta = frappe.get_meta(doctype)
		fields = [f for f in fields if meta.has_field(f)] + ["parent"]
		return frappe.get_all(doctype, filters={"parent": ("in", enc_names), "parenttype": "Patient Encounter"}, fields=fields, ignore_permissions=True)

	diagnoses = child("HMIS Encounter Diagnosis", ["icd11_code", "diagnosis_title", "diagnosis_type", "is_primary", "chapter"])
	drugs = child("Drug Prescription", ["drug_code", "drug_name", "medication", "dosage", "period", "dosage_form", "quantity", "comment", "hmis_payer"])
	labs = child("Lab Prescription", ["lab_test_code", "lab_test_name", "lab_test_comment", "hmis_payer"])
	procs = child("Procedure Prescription", ["procedure", "procedure_name", "comments", "hmis_payer"])

	by_enc = {}
	for kind, rows in (("diagnoses", diagnoses), ("drugs", drugs), ("labs", labs), ("procedures", procs)):
		for r in rows:
			by_enc.setdefault(r["parent"], {}).setdefault(kind, []).append(r)
	for e in encounters:
		e.update(by_enc.get(e["name"], {}))

	vitals = visible(
		"Vital Signs",
		_fetch(
			"Vital Signs",
			patient,
			["signs_date", "signs_time", "temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic", "height", "weight", "bmi", "hmis_spo2", "hmis_news2_score", "hmis_news2_risk", "hmis_vital_flags", "company"],
			"signs_date desc, signs_time desc",
			limit=100,
		),
	)
	lab_tests = visible(
		"Lab Test",
		_fetch("Lab Test", patient, ["lab_test_name", "template", "result_date", "status", "company", "department", "practitioner"], "creation desc", limit=100),
	)
	if lab_tests:
		names = [lt["name"] for lt in lab_tests]
		results = frappe.get_all(
			"Normal Test Result",
			filters={"parent": ("in", names)},
			fields=["parent", "lab_test_name", "lab_test_event", "result_value", "lab_test_uom", "normal_range"],
			ignore_permissions=True,
		) if compat.doctype_exists("Normal Test Result") else []
		res_by = {}
		for r in results:
			res_by.setdefault(r["parent"], []).append(r)
		for lt in lab_tests:
			lt["results"] = res_by.get(lt["name"], [])

	visits = visible(
		"Patient Visit",
		_fetch("Patient Visit", patient, ["visit_date", "status", "visit_type", "practitioner", "medical_department", "company", "payer_type", "payer_plan", "news2_score", "news2_risk", "encounter", "vital_signs"], "visit_date desc", limit=50),
	)
	current = next((v for v in visits if v["status"] not in ("Completed", "Cancelled")), None)

	problems = {}
	for d in diagnoses:
		if d["diagnosis_type"] != "Differential":
			problems.setdefault(d["icd11_code"], d)

	log_access(patient, company, "EMR View", "Patient", patient, "emr", dedupe_minutes=5)
	return {
		"patient": summary,
		"current_visit": current,
		"problems": list(problems.values()),
		"encounters": encounters,
		"vitals": vitals,
		"lab_tests": lab_tests,
		"visits": visits,
		"hidden": hidden,
		"can_break_glass": bool(hidden),
	}


# --------------------------------------------------------------------------- access requests
def _authority_users(company):
	if not frappe.db.exists("HMIS Company Settings", company):
		return []
	return [r.user for r in frappe.get_cached_doc("HMIS Company Settings", company).authority_users]


@frappe.whitelist(methods=["POST"])
def request_break_glass(patient, reason, company=None):
	"""Emergency access: granted immediately for a short window, always audited
	and notified to the company's record authority."""
	if not reason or len(reason.strip()) < 15:
		frappe.throw(_("Give a clinical reason of at least 15 characters"))
	ctx = C.get_user_context()
	if not (ctx.practitioner or ctx.departments):
		frappe.throw(_("Only registered clinical staff can use emergency access"), frappe.PermissionError)
	company = company or frappe.defaults.get_user_default("Company") or next(iter(ctx.companies), None)
	if company not in ctx.companies:
		frappe.throw(_("You are not authorised for company {0}").format(company), frappe.PermissionError)
	hours = cint(C.settings().break_glass_hours or 4)
	now = now_datetime()
	g = frappe.get_doc(
		{
			"doctype": "Medical Record Access Grant",
			"user": frappe.session.user,
			"patient": patient,
			"company": company,
			"grant_type": "Emergency",
			"status": "Approved",
			"valid_from": now,
			"valid_till": add_to_date(now, hours=hours),
			"reason": reason,
			"approved_by": frappe.session.user,
			"approved_on": now,
		}
	)
	g.flags.ignore_permissions = True
	g.flags.hmis_break_glass = True
	g.insert()
	log_access(patient, company, "Break Glass", "Medical Record Access Grant", g.name, "break_glass", dedupe_minutes=0)
	if cint(C.settings().notify_authority_on_break_glass):
		recipients = _authority_users(company)
		if recipients:
			frappe.sendmail(
				recipients=recipients,
				subject=_("Emergency record access: {0}").format(patient),
				message=_("{0} used emergency access to {1} for {2} hours.<br>Reason: {3}<br>Review: {4}").format(
					frappe.session.user, patient, hours, frappe.utils.escape_html(reason), frappe.utils.get_url_to_form(g.doctype, g.name)
				),
				now=False,
			)
	C.clear_user_cache()
	return g.name


@frappe.whitelist(methods=["POST"])
def request_access(patient, reason, company, hours=24, document_types=None):
	g = frappe.get_doc(
		{
			"doctype": "Medical Record Access Grant",
			"user": frappe.session.user,
			"patient": patient,
			"company": company,
			"grant_type": "Standard",
			"status": "Requested",
			"valid_from": now_datetime(),
			"valid_till": add_to_date(now_datetime(), hours=cint(hours) or 24),
			"reason": reason,
			"document_types": [{"document_type": d} for d in (frappe.parse_json(document_types) or [])],
		}
	)
	g.flags.ignore_permissions = True
	g.insert()
	for user in _authority_users(company):
		frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": user,
				"reference_type": g.doctype,
				"reference_name": g.name,
				"description": _("Record access request for {0} by {1}").format(patient, frappe.session.user),
			}
		).insert(ignore_permissions=True)
	return g.name


@frappe.whitelist(methods=["POST"])
def decide_access(grant, approve=1):
	g = frappe.get_doc("Medical Record Access Grant", grant)
	if g.company not in _authority_users_companies(frappe.session.user) and "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only the record authority of {0} can decide").format(g.company), frappe.PermissionError)
	g.status = "Approved" if cint(approve) else "Rejected"
	g.approved_by = frappe.session.user
	g.approved_on = now_datetime()
	if cint(approve) and get_datetime(g.valid_till) < now_datetime():
		g.valid_till = add_to_date(now_datetime(), hours=24)
	g.flags.ignore_permissions = True
	g.save()
	C.clear_user_cache()
	return g.status


def _authority_users_companies(user):
	return set(frappe.get_all("HMIS User Link", filters={"parenttype": "HMIS Company Settings", "user": user}, pluck="parent"))


def expire_grants():
	now = now_datetime()
	for name in frappe.get_all("Medical Record Access Grant", filters={"status": "Approved", "valid_till": ("<", now)}, pluck="name"):
		frappe.db.set_value("Medical Record Access Grant", name, "status", "Expired", update_modified=False)
	C.clear_user_cache()

