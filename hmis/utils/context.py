"""Builds engine inputs (UserContext / Policy / RecordContext) from the database.

Results are cached per request in ``frappe.local`` and the expensive parts
(policy, staff scope) in redis, invalidated by doc events.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

import frappe
from frappe.utils import add_days, cint, get_datetime, getdate, nowdate

from hmis import compat
from hmis.constants import COMPANY_FIELDS, DEPARTMENT_FIELDS, PATIENT_FIELDS, PRACTITIONER_FIELDS
from hmis.engine import icd11
from hmis.engine.access import Grant, Policy, RecordContext, SharingGroup, UserContext

POLICY_KEY = "hmis:access_policy"
USER_KEY = "hmis:user_scope"
PROTECTED_KEY = "hmis:protected_doctypes"


# --------------------------------------------------------------------------- settings
def settings():
	return frappe.get_cached_doc("HMIS Settings")


def lines(text) -> list:
	return [x.strip() for x in (text or "").splitlines() if x.strip()]


def clear_policy_cache(doc=None, method=None):
	frappe.cache().delete_value(POLICY_KEY)
	frappe.cache().delete_value(PROTECTED_KEY)
	frappe.cache().delete_value(USER_KEY)  # authority lists live in company settings
	if hasattr(frappe.local, "hmis_ctx"):
		frappe.local.hmis_ctx = {}


def clear_user_cache(doc=None, method=None):
	frappe.cache().delete_value(USER_KEY)
	if hasattr(frappe.local, "hmis_ctx"):
		frappe.local.hmis_ctx = {}


def _local():
	if not hasattr(frappe.local, "hmis_ctx") or frappe.local.hmis_ctx is None:
		frappe.local.hmis_ctx = {}
	return frappe.local.hmis_ctx


# --------------------------------------------------------------------------- protected doctypes
def protected_config() -> dict:
	"""{doctype: {"patient": f, "company": f, "department": f, "practitioner": f}} for enabled rows."""
	cached = frappe.cache().get_value(PROTECTED_KEY)
	if cached is not None:
		return cached
	out = {}
	for row in settings().get("protected_doctypes") or []:
		if not cint(row.enabled) or not compat.doctype_exists(row.document_type):
			continue
		dt = row.document_type
		out[dt] = {
			"patient": row.patient_field if compat.has_field(dt, row.patient_field) else None,
			"company": row.company_field if compat.has_field(dt, row.company_field) else None,
			"department": row.department_field if compat.has_field(dt, row.department_field) else None,
			"practitioner": row.practitioner_field if compat.has_field(dt, row.practitioner_field) else None,
			"bypass_roles": lines(row.get("bypass_roles")),
		}
	frappe.cache().set_value(PROTECTED_KEY, out)
	return out


def bypass_roles(doctype: str) -> set:
	"""Roles that see every record of this doctype in their companies (e.g. front desk on Patient Visit)."""
	return set((protected_config().get(doctype) or {}).get("bypass_roles") or [])


def detect_fields(doctype: str) -> dict:
	"""Default field mapping for a doctype, used to seed settings."""
	return {
		"patient_field": compat.first_field(doctype, *PATIENT_FIELDS) or "",
		"company_field": compat.first_field(doctype, *COMPANY_FIELDS) or "",
		"department_field": compat.first_field(doctype, *DEPARTMENT_FIELDS) or "",
		"practitioner_field": compat.first_field(doctype, *PRACTITIONER_FIELDS) or "",
	}


# --------------------------------------------------------------------------- policy
def get_policy() -> Policy:
	loc = _local()
	if "policy" in loc:
		return loc["policy"]
	data = frappe.cache().get_value(POLICY_KEY)
	if data is None:
		s = settings()
		groups = []
		for name in frappe.get_all("Specialty Sharing Group", filters={"enabled": 1}, pluck="name"):
			g = frappe.get_cached_doc("Specialty Sharing Group", name)
			groups.append(
				{
					"name": g.name,
					"departments": [r.medical_department for r in g.departments],
					"doctypes": [r.document_type for r in g.document_types],
					"companies": [r.company for r in g.companies],
					"include_restricted": cint(g.include_restricted),
					"visit_types": [k for k, f in (("OP", "see_op"), ("IP", "see_ip"), ("Daycare", "see_daycare"), ("ER", "see_er"))
						if cint(g.get(f) if g.get(f) is not None else 1)],
				}
			)
		data = {
			"enforce": cint(s.enforce_record_access),
			"allow_same_department": cint(s.allow_same_department),
			"unrestricted_roles": lines(s.unrestricted_roles),
			"groups": groups,
		}
		frappe.cache().set_value(POLICY_KEY, data)
	policy = Policy(
		enforce=bool(data["enforce"]),
		allow_same_department=bool(data["allow_same_department"]),
		unrestricted_roles=set(data["unrestricted_roles"]),
		sharing_groups=[
			SharingGroup(
				g["name"], set(g["departments"]), set(g["doctypes"]), set(g["companies"]), bool(g["include_restricted"]),
				visit_types=set(g.get("visit_types") or []) if len(g.get("visit_types") or []) < 4 else set(),
			)
			for g in data["groups"]
		],
	)
	loc["policy"] = policy
	return policy


# --------------------------------------------------------------------------- user
def _user_scope(user: str) -> dict:
	all_scopes = frappe.cache().get_value(USER_KEY) or {}
	if user in all_scopes:
		return all_scopes[user]
	scope = {"companies": [], "departments": [], "practitioner": None, "authority": [], "staff_type": None, "employee": None}
	if compat.doctype_exists("HMIS Clinical Staff") and frappe.db.exists("HMIS Clinical Staff", user):
		staff = frappe.get_doc("HMIS Clinical Staff", user)
		if cint(staff.enabled):
			scope["companies"] = [r.company for r in staff.companies]
			scope["departments"] = [r.medical_department for r in staff.departments]
			scope["practitioner"] = staff.practitioner
			scope["staff_type"] = staff.staff_type
	scope["employee"] = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name") if compat.doctype_exists("Employee") else None
	if not scope["practitioner"]:
		scope["practitioner"] = frappe.db.get_value("Healthcare Practitioner", {"user_id": user}, "name")
	if scope["practitioner"]:
		dept = frappe.db.get_value("Healthcare Practitioner", scope["practitioner"], "department")
		if dept and dept not in scope["departments"]:
			scope["departments"].append(dept)
	if not scope["companies"]:
		# fall back to User Permissions on Company, then to every company
		allowed = frappe.get_all(
			"User Permission", filters={"user": user, "allow": "Company"}, pluck="for_value"
		)
		scope["companies"] = allowed or frappe.get_all("Company", pluck="name")
	scope["authority"] = frappe.get_all(
		"HMIS User Link",
		filters={"parenttype": "HMIS Company Settings", "user": user},
		pluck="parent",
	)
	all_scopes[user] = scope
	frappe.cache().set_value(USER_KEY, all_scopes, expires_in_sec=3600)
	return scope


def active_grants(user: str, now=None) -> list:
	now = now or compat.now_datetime()
	rows = frappe.get_all(
		"Medical Record Access Grant",
		filters={"user": user, "status": "Approved", "valid_from": ("<=", now), "valid_till": (">=", now)},
		fields=["name", "patient", "company", "cross_company", "grant_type", "valid_from", "valid_till"],
	)
	grants = []
	for r in rows:
		doctypes = set(
			frappe.get_all(
				"HMIS DocType Link",
				filters={"parenttype": "Medical Record Access Grant", "parent": r.name},
				pluck="document_type",
			)
		)
		grants.append(
			Grant(
				r.patient,
				get_datetime(r.valid_from),
				get_datetime(r.valid_till),
				r.company,
				bool(r.cross_company),
				doctypes,
				r.grant_type,
			)
		)
	return grants


def get_user_context(user: Optional[str] = None, patient: Optional[str] = None) -> UserContext:
	user = user or frappe.session.user
	loc = _local()
	key = ("user", user)
	if key not in loc:
		scope = _workforce_gate(_user_scope(user))
		loc[key] = UserContext(
			user=user,
			roles=compat.get_roles(user),
			companies=set(scope["companies"]),
			departments=set(scope["departments"]),
			practitioner=scope["practitioner"],
			authority_companies=set(scope["authority"]),
			grants=active_grants(user),
		)
	ctx = loc[key]
	if patient and patient not in ctx.care_patients and has_care_relationship(ctx, patient):
		ctx.care_patients.add(patient)
	return ctx


def _workforce_gate(scope: dict) -> dict:
	"""HRMS-driven narrowing: expired 'Record Access' credentials remove clinical
	scope; shift-bound staff keep department access only while on duty."""
	emp = scope.get("employee")
	if not emp:
		return scope
	scope = dict(scope)
	from hmis.hr.credentials import blocked

	if "Record Access" in blocked(emp):
		scope["practitioner"] = None
		scope["departments"] = []
		return scope
	if cint(settings().get("shift_bound_department_access")) and scope.get("staff_type") not in (None, "Doctor"):
		from hmis.hr.roster import on_duty

		if not on_duty(emp):
			scope["departments"] = []
	return scope


def care_cutoff():
	return add_days(nowdate(), -cint(settings().care_relationship_days or 30))


def has_care_relationship(ctx: UserContext, patient: str) -> bool:
	key = ("care", ctx.user, patient)
	loc = _local()
	if key in loc:
		return loc[key]
	cutoff = care_cutoff()
	found = False
	if ctx.practitioner:
		found = bool(
			frappe.db.exists(
				"Patient Visit",
				{"patient": patient, "practitioner": ctx.practitioner, "visit_date": (">=", cutoff), "docstatus": ("<", 2)},
			)
			or frappe.db.exists(
				"Patient Appointment",
				{"patient": patient, "practitioner": ctx.practitioner, "appointment_date": (">=", cutoff), "status": ("!=", "Cancelled")},
			)
		)
	if not found and compat.doctype_exists("HMIS Admission"):
		# inpatient care team (admitting, consultant, assistant, ward doctor, referred, nurse)
		open_adm = frappe.get_all("HMIS Admission", filters={"patient": patient, "status": ("not in", ["Cancelled", "Discharged"])}, pluck="name")
		if open_adm:
			conds = {"parent": ("in", open_adm), "parenttype": "HMIS Admission", "active": 1}
			found = bool((ctx.practitioner and frappe.db.exists("HMIS Care Team Member", {**conds, "practitioner": ctx.practitioner}))
				or frappe.db.exists("HMIS Care Team Member", {**conds, "user": ctx.user}))
			if not found:
				st = frappe.get_all("HMIS Admission", filters={"name": ("in", open_adm)}, pluck="nursing_station")
				found = bool([x for x in st if x] and frappe.db.exists("HMIS User Link", {"parent": ("in", [x for x in st if x]), "parenttype": "HMIS Nursing Station", "user": ctx.user}))
	if not found and ctx.departments:
		# nurses / allied staff: patient currently in an open visit of their department
		found = bool(
			frappe.db.exists(
				"Patient Visit",
				{
					"patient": patient,
					"medical_department": ("in", list(ctx.departments)),
					"status": ("not in", ["Completed", "Cancelled"]),
					"visit_date": (">=", add_days(nowdate(), -1)),
				},
			)
		)
	if not found:
		# inpatients: admitted to a ward/department the user covers, or under their care
		if compat.doctype_exists("Inpatient Record"):
			filters = {"patient": patient, "status": ("in", ["Admission Scheduled", "Admitted", "Discharge Scheduled"])}
			if ctx.practitioner and compat.has_field("Inpatient Record", "primary_practitioner"):
				found = bool(frappe.db.exists("Inpatient Record", dict(filters, primary_practitioner=ctx.practitioner)))
			if not found and ctx.departments and compat.has_field("Inpatient Record", "medical_department"):
				found = bool(
					frappe.db.exists("Inpatient Record", dict(filters, medical_department=("in", list(ctx.departments))))
				)
	loc[key] = found
	return found


# --------------------------------------------------------------------------- records
def patient_restricted(patient: Optional[str]) -> bool:
	if not patient or not compat.has_field("Patient", "hmis_restricted"):
		return False
	return bool(frappe.get_cached_value("Patient", patient, "hmis_restricted"))


def record_context(doc) -> Optional[RecordContext]:
	cfg = protected_config().get(doc.doctype)
	if not cfg:
		return None
	patient = doc.get(cfg["patient"]) if cfg["patient"] else None
	restricted = bool(doc.get("hmis_restricted") or doc.get("restricted")) or patient_restricted(patient)
	return RecordContext(
		doctype=doc.doctype,
		patient=patient,
		company=doc.get(cfg["company"]) if cfg["company"] else None,
		department=doc.get(cfg["department"]) if cfg["department"] else None,
		practitioner=doc.get(cfg["practitioner"]) if cfg["practitioner"] else None,
		owner=doc.get("owner"),
		restricted=restricted,
		visit_type=visit_type_of(doc),
	)


VISIT_TYPE_MAP = {"Emergency": "ER", "Day Care": "Daycare", "IP": "IP", "Daycare": "Daycare", "ER Observation": "ER"}


def visit_type_of(doc) -> Optional[str]:
	"""OP / IP / Daycare / ER for sharing-group visibility."""
	if doc.doctype == "HMIS Admission":
		return VISIT_TYPE_MAP.get(doc.get("visit_type"), "IP")
	if doc.doctype == "Patient Visit":
		return VISIT_TYPE_MAP.get(doc.get("visit_type"), "OP")
	adm = doc.get("admission") if doc.meta.has_field("admission") else None
	if adm:
		return VISIT_TYPE_MAP.get(frappe.db.get_value("HMIS Admission", adm, "visit_type"), "IP")
	if doc.meta.has_field("inpatient_record") and doc.get("inpatient_record"):
		return "IP"
	return None


def sensitive_prefixes() -> list:
	return icd11.split_prefixes(settings().sensitive_icd11_prefixes)


def patient_age_years(patient: str, on=None) -> Optional[float]:
	dob = frappe.db.get_value("Patient", patient, "dob")
	if not dob:
		return None
	on = getdate(on or nowdate())
	return round((on - getdate(dob)).days / 365.25, 2)


def to_timedelta_minutes(m) -> timedelta:
	return timedelta(minutes=cint(m))
