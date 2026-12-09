"""Settings, numbering, audit events and role checks for the lab workflow."""

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from hmis.engine import lab as L

ROLE_COLLECT = ("HMIS Phlebotomist", "HMIS Nurse", "HMIS Lab Reception", "HMIS Lab Technologist", "HMIS Pathologist")
ROLE_RECEIVE = ("HMIS Lab Reception", "HMIS Lab Technologist", "HMIS Pathologist")
ROLE_TECH = ("HMIS Lab Technologist", "HMIS Pathologist")
ROLE_RELEASE = ("HMIS Pathologist",)
ROLE_OUTSOURCE = ("HMIS Lab Technologist", "HMIS Pathologist", "HMIS Lab Reception")


def settings():
	return frappe.get_cached_doc("HMIS Lab Settings")


def enabled():
	try:
		return bool(cint(frappe.db.get_single_value("HMIS Lab Settings", "enabled")))
	except Exception:
		return False


def need(roles, what=None):
	if frappe.session.user == "Administrator":
		return
	if not set(frappe.get_roles()) & set(roles) and "System Manager" not in frappe.get_roles():
		frappe.throw(_("You are not allowed to {0}").format(what or _("do this")), frappe.PermissionError)


def guard(fn, *args, **kwargs):
	"""Turn engine refusals into Frappe validation errors."""
	try:
		return fn(*args, **kwargs)
	except L.LabRuleError as e:
		frappe.throw(str(e), title=_("Lab rule"))


def number_format(s=None):
	s = s or settings()
	return L.NumberFormat(s.sample_number_mode or "Default", bool(cint(s.include_branch)), s.date_format or "YYMMDD", s.letter or "",
		cint(s.seq_len) or 5)


def branch_code(company, collection_point=None):
	code = collection_point and frappe.db.get_value("HMIS Collection Point", collection_point, "branch_code")
	return (code or frappe.db.get_value("Company", company, "hmis_lab_branch_code") or "").strip().upper()


def _next(key):
	"""Atomic counter: Frappe's series table is read and bumped under a row lock."""
	from frappe.model.naming import getseries

	return int(getseries(key, 1))


def next_sample_no(company, collection_point=None, on=None):
	fmt = number_format()
	code = branch_code(company, collection_point)
	prefix = guard(L.number_prefix, fmt, code, getdate(on))
	key = "HMISLABS-" + (prefix or "GLOBAL")
	return guard(L.format_number, prefix, _next(key), fmt), code


def next_lab_test_no(on=None):
	s = settings()
	pattern = {"YYMMDD": "%y%m%d", "YYYYMMDD": "%Y%m%d", "None": ""}.get(s.lab_test_date_format or "YYMMDD", "%y%m%d")
	day = getdate(on).strftime(pattern) if pattern else ""
	prefix = (s.lab_test_prefix if s.lab_test_prefix is not None else "LT-") + (day + "-" if day else "")
	n = cint(s.lab_test_seq_len) or 5
	return f"{prefix}{_next('HMISLABT-' + prefix):0{n}d}"


def event(name, ref_doctype=None, ref_name=None, sample=None, lab_test=None, details=None):
	frappe.get_doc({"doctype": "HMIS Lab Event", "event": name, "reference_doctype": ref_doctype, "reference_name": ref_name, "sample": sample,
		"lab_test": lab_test, "details": details if isinstance(details, (str, type(None))) else frappe.as_json(details),
		"user": frappe.session.user, "at": now_datetime()}).insert(ignore_permissions=True)


def template_lab_info(template):
	t = frappe.get_cached_value("Lab Test Template", template, ["hmis_specimen_type", "hmis_container", "hmis_outsourced", "hmis_external_lab",
		"hmis_verify_levels", "department"], as_dict=True) or frappe._dict()
	if t.hmis_specimen_type and not t.hmis_container:
		t.hmis_container = frappe.get_cached_value("HMIS Specimen Type", t.hmis_specimen_type, "default_container")
	return t


def verify_levels(template):
	v = frappe.get_cached_value("Lab Test Template", template, "hmis_verify_levels")
	if v in (None, ""):
		v = settings().default_verify_levels
	return cint(v)


def validate_settings(doc, method=None):
	"""HMIS Lab Settings: preview the number and refuse a format a connected analyser cannot read."""
	fmt = number_format(doc)
	example_code = frappe.db.get_value("Company", {"hmis_lab_branch_code": ("is", "set")}, "hmis_lab_branch_code") or "NWH"
	doc.sample_preview = guard(L.format_number, guard(L.number_prefix, fmt, example_code, getdate()), 1, fmt)
	for company in frappe.get_all("Company", pluck="name"):
		analysers = [(a.analyser, cint(a.max_sample_id_length), bool(a.digits_only)) for a in frappe.get_all("HMIS Analyser",
			filters={"enabled": 1, "company": company, "interface": ("!=", "Manual")}, fields=["analyser", "max_sample_id_length", "digits_only"])]
		if not analysers:
			continue
		codes = {branch_code(company)} | {c for c in frappe.get_all("HMIS Collection Point", filters={"company": company}, pluck="branch_code") if c}
		for code in codes:
			if code or not fmt.include_branch or fmt.mode == "Default":
				guard(L.check_analysers, fmt, code or "XXX", analysers)
	if cint(doc.enabled) and frappe.db.exists("DocType", "Healthcare Settings"):
		# HMIS creates lab tests at sample receipt; Healthcare must not create them at billing too
		for f in ("create_lab_test_on_si_submit", "create_sample_collection_for_lab_test"):
			if frappe.get_meta("Healthcare Settings").has_field(f):
				frappe.db.set_single_value("Healthcare Settings", f, 0)
