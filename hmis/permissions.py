"""Record-level access hooks for protected clinical doctypes.

* ``has_permission`` — single document checks (form, print, API get).
* ``query_conditions_<doctype>`` — list/report/link filtering in SQL.

Both delegate the decision to ``hmis.engine.access`` so the list view and the
form can never disagree about what a user may see.
"""

from __future__ import annotations

import sys

import frappe

from hmis import compat
from hmis.constants import PROTECTED_DOCTYPES
from hmis.engine.access import decide, visible_departments
from hmis.utils import context as C


def _skip(user: str) -> bool:
	if user == "Administrator" or getattr(frappe.flags, "hmis_bypass_access", False):
		return True
	if getattr(frappe.flags, "in_install", False) or getattr(frappe.flags, "in_migrate", False):
		return True
	return False


def has_permission(doc, ptype=None, user=None, debug=False, **kwargs):
	"""Return True/False explicitly — None is treated differently across majors."""
	user = user or frappe.session.user
	if _skip(user) or isinstance(doc, str):
		return True
	if ptype == "create" or doc.get("__islocal") or (hasattr(doc, "is_new") and doc.is_new()):
		return True  # creating a new record is governed by role permissions
	rec = C.record_context(doc)
	if rec is None:
		return True
	policy = C.get_policy()
	if not policy.enforce:
		return True
	ctx = C.get_user_context(user, patient=rec.patient)
	if ctx.roles & C.bypass_roles(doc.doctype) and (not rec.company or rec.company in ctx.companies):
		return True
	decision = decide(ctx, rec, policy, compat.now_datetime())
	if not decision.allowed:
		if debug:
			frappe.msgprint(f"HMIS access denied: {decision.reason}")
		return False
	return True


def _esc(v):
	return frappe.db.escape(v)


def _in(values):
	return ", ".join(_esc(v) for v in values)


def build_query_conditions(doctype: str, user: str | None = None) -> str:
	user = user or frappe.session.user
	if _skip(user):
		return ""
	cfg = C.protected_config().get(doctype)
	if not cfg:
		return ""
	policy = C.get_policy()
	if not policy.enforce:
		return ""
	ctx = C.get_user_context(user)
	if (ctx.roles & policy.superuser_roles) or (ctx.roles & policy.unrestricted_roles):
		return ""

	t = f"`tab{doctype}`"
	pf, cf, df, prf = cfg["patient"], cfg["company"], cfg["department"], cfg["practitioner"]
	if ctx.roles & C.bypass_roles(doctype):
		return f"{t}.`{cf}` in ({_in(ctx.companies)})" if (cf and ctx.companies) else ""
	now = compat.now_datetime()

	ors = []
	grant_sql = (
		"select g.patient from `tabMedical Record Access Grant` g where g.status='Approved' "
		f"and g.user={_esc(user)} and g.valid_from <= {_esc(str(now))} and g.valid_till >= {_esc(str(now))}"
	)

	# owner / author
	ors.append(f"{t}.owner = {_esc(user)}")
	if prf and ctx.practitioner:
		ors.append(f"{t}.`{prf}` = {_esc(ctx.practitioner)}")
	if cf and ctx.authority_companies:
		ors.append(f"{t}.`{cf}` in ({_in(ctx.authority_companies)})")
	if pf:
		ors.append(f"{t}.`{pf}` in ({grant_sql})")

	# relationship-based clauses never expose restricted patients
	rel = []
	if pf:
		cutoff = C.care_cutoff()
		if ctx.practitioner:
			rel.append(
				f"{t}.`{pf}` in (select v.patient from `tabPatient Visit` v where v.practitioner={_esc(ctx.practitioner)} "
				f"and v.visit_date >= {_esc(str(cutoff))} and v.docstatus < 2)"
			)
			rel.append(
				f"{t}.`{pf}` in (select a.patient from `tabPatient Appointment` a where a.practitioner={_esc(ctx.practitioner)} "
				f"and a.appointment_date >= {_esc(str(cutoff))} and a.status != 'Cancelled')"
			)
		if ctx.departments:
			rel.append(
				f"{t}.`{pf}` in (select v2.patient from `tabPatient Visit` v2 where v2.medical_department in ({_in(ctx.departments)}) "
				"and v2.status not in ('Completed', 'Cancelled'))"
			)
	if df:
		depts = visible_departments(ctx, policy, doctype)
		if depts:
			rel.append(f"{t}.`{df}` in ({_in(depts)})")
	if rel:
		restricted_filter = ""
		if pf and compat.has_field("Patient", "hmis_restricted"):
			restricted_filter = f" and {t}.`{pf}` not in (select p.name from `tabPatient` p where p.hmis_restricted = 1)"
		if compat.has_field(doctype, "hmis_restricted"):
			restricted_filter += f" and ifnull({t}.hmis_restricted, 0) = 0"
		elif compat.has_field(doctype, "restricted"):
			restricted_filter += f" and ifnull({t}.restricted, 0) = 0"
		ors.append("((" + " or ".join(rel) + ")" + restricted_filter + ")")

	condition = "(" + " or ".join(ors) + ")"
	if cf and ctx.companies:
		cross = (
			f" or {t}.`{pf}` in (select g2.patient from `tabMedical Record Access Grant` g2 where g2.status='Approved' "
			f"and g2.cross_company=1 and g2.user={_esc(user)} and g2.valid_till >= {_esc(str(now))})"
			if pf
			else ""
		)
		condition = f"(({t}.`{cf}` in ({_in(ctx.companies)}) and {condition}){cross})"
	elif cf:
		condition = "1=0"
	return condition


def _make_qc(doctype):
	def query_conditions(user=None, doctype_=None, **kwargs):
		return build_query_conditions(doctype, user)

	query_conditions.__name__ = "query_conditions_" + doctype.lower().replace(" ", "_")
	return query_conditions


_module = sys.modules[__name__]
for _dt in PROTECTED_DOCTYPES:
	_fn = _make_qc(_dt)
	setattr(_module, _fn.__name__, _fn)
