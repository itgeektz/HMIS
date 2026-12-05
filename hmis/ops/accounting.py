"""Department accounting: every HMIS-created invoice line, stock entry and
claim write-off carries the cost center (and optional income account) mapped
to its medical department in HMIS Company Settings."""

from __future__ import annotations

import frappe

from hmis.engine.operations import resolve_cost_center


def _company_settings(company):
	if company and frappe.db.exists("HMIS Company Settings", company):
		return frappe.get_cached_doc("HMIS Company Settings", company)
	return None


def department_map(company):
	cs = _company_settings(company)
	return {r.medical_department: r.cost_center for r in (cs.department_cost_centers if cs else [])}


def income_account_for(company, department):
	cs = _company_settings(company)
	if not cs or not department:
		return None
	return next((r.income_account for r in cs.department_cost_centers if r.medical_department == department and r.income_account), None)


def cost_center_for(company, department=None, service_unit=None):
	cs = _company_settings(company)
	su_cc = frappe.db.get_value("Healthcare Service Unit", service_unit, "cost_center") if service_unit and frappe.get_meta("Healthcare Service Unit").has_field("cost_center") else None
	default = (cs.default_cost_center if cs else None) or frappe.get_cached_value("Company", company, "cost_center")
	return resolve_cost_center(department, department_map(company), su_cc, default)
