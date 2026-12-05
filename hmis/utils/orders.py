"""Turns a Patient Encounter (any healthcare version, with or without hms_tz)
into engine inputs, and writes results back onto the order rows."""

from __future__ import annotations

import json
from typing import List, Optional

import frappe
from frappe.utils import cint, flt, getdate, nowdate

from hmis import compat
from hmis.constants import ORDER_TABLES
from hmis.engine import icd11
from hmis.engine.order_checks import (
	CheckContext,
	CheckResult,
	CoverageRule,
	OrderLine,
	PatientPolicy,
	Plan,
	check_orders,
)
from hmis.utils.context import patient_age_years, settings


# --------------------------------------------------------------------------- item resolution
def resolve_item(template_value: str, template_doctypes) -> Optional[str]:
	if not template_value:
		return None
	for dt in template_doctypes:
		if dt == "Item" and frappe.db.exists("Item", template_value):
			return template_value
		if dt != "Item" and compat.doctype_exists(dt) and frappe.db.exists(dt, template_value):
			field = compat.first_field(dt, "item", "item_code", "linked_item")
			if field:
				return frappe.db.get_value(dt, template_value, field)
	return None


def row_qty(row) -> float:
	"""Explicit quantity wins (HMIS override, hms_tz ``quantity``, therapy sessions);
	otherwise core healthcare's own calculation (dosage strength x duration / interval)."""
	for f in ("hmis_qty", "quantity", "qty", "prescribed_quantity", "no_of_sessions"):
		if row.get(f):
			return flt(row.get(f))
	if hasattr(row, "get_quantity"):
		try:
			return flt(row.get_quantity()) or 1.0
		except Exception:
			pass
	return 1.0


def warehouse_for(encounter) -> Optional[str]:
	if encounter.get("hmis_warehouse"):
		return encounter.get("hmis_warehouse")
	if not frappe.db.exists("HMIS Company Settings", encounter.company):
		return None
	cs = frappe.get_cached_doc("HMIS Company Settings", encounter.company)
	if encounter.get("inpatient_record"):
		return cs.ipd_warehouse
	payer_type = visit_payer_type(encounter)
	return cs.opd_insurance_warehouse if payer_type != "Cash" else cs.opd_cash_warehouse


def visit_for(encounter):
	name = encounter.get("hmis_visit")
	if not name and encounter.get("appointment"):
		name = frappe.db.get_value("Patient Visit", {"appointment": encounter.appointment, "docstatus": ("<", 2)}, "name")
	return frappe.get_doc("Patient Visit", name) if name else None


def visit_payer_type(encounter) -> str:
	v = visit_for(encounter)
	return v.payer_type if v else "Cash"


def price_for(item_code: str, price_list: Optional[str]) -> float:
	if not (item_code and price_list):
		return 0.0
	return flt(frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": price_list, "selling": 1}, "price_list_rate"))


def build_lines(encounter) -> List[OrderLine]:
	lines = []
	warehouse = warehouse_for(encounter)
	idx = 0
	for table, kind, fields, template_doctypes in ORDER_TABLES:
		if not encounter.meta.has_field(table):
			continue
		for row in encounter.get(table) or []:
			if cint(row.get("is_cancelled")) or cint(row.get("is_not_available_inhouse")):
				continue
			template = next((row.get(f) for f in fields if row.get(f)), None)
			item_code = resolve_item(template, template_doctypes)
			if not item_code:
				continue
			idx += 1
			item = frappe.get_cached_value("Item", item_code, ["item_group", "is_stock_item"], as_dict=True) or {}
			lines.append(
				OrderLine(
					idx=idx,
					kind=kind,
					item_code=item_code,
					qty=row_qty(row),
					item_group=item.get("item_group"),
					is_stock=bool(item.get("is_stock_item")) and kind == "Drug",
					warehouse=warehouse,
					generic=frappe.get_cached_value("Item", item_code, "hmis_generic_name")
					if compat.has_field("Item", "hmis_generic_name")
					else None,
					preauth_number=row.get("hmis_preauth_number"),
					override_reason=row.get("hmis_override_reason"),
					patient_pays=bool(cint(row.get("hmis_patient_pays")) or cint(row.get("prescribe"))),
					table=table,
					row_name=f"{table}:{row.idx}",
				)
			)
	return lines


# --------------------------------------------------------------------------- payer data
def load_plan(plan_name: str) -> Optional[Plan]:
	if not plan_name:
		return None
	p = frappe.get_cached_doc("HMIS Payer Plan", plan_name)
	if not cint(p.enabled):
		return None
	rules = [
		CoverageRule(
			applies_to_type=r.applies_to_type,
			applies_to=r.applies_to,
			excluded=bool(r.excluded),
			coverage_pct=flt(r.coverage_pct) if cint(r.override_coverage) else None,
			copay_amount=flt(r.copay_amount),
			copay_pct=flt(r.copay_pct) if r.copay_pct else None,
			max_qty_per_visit=flt(r.max_qty_per_visit),
			frequency_days=cint(r.frequency_days),
			max_claims_per_year=cint(r.max_claims_per_year),
			preauth_required=bool(r.preauth_required),
			min_age=flt(r.min_age) if r.min_age else None,
			max_age=flt(r.max_age) if r.max_age else None,
			gender=r.gender or None,
			required_icd_prefixes=icd11.split_prefixes(r.required_icd11_prefixes),
		)
		for r in p.rules
	]
	return Plan(p.name, p.payer, p.mode, flt(p.default_coverage_pct), flt(p.default_copay_pct), bool(p.preauth_all), rules)


def load_policy(policy_name: str) -> Optional[PatientPolicy]:
	if not policy_name:
		return None
	d = frappe.db.get_value(
		"HMIS Patient Policy", policy_name, ["name", "payer_plan", "valid_from", "valid_till", "is_active"], as_dict=True
	)
	if not d:
		return None
	return PatientPolicy(
		d.name, d.payer_plan, getdate(d.valid_from) if d.valid_from else None, getdate(d.valid_till) if d.valid_till else None, bool(d.is_active)
	)


def claim_history(patient: str, plan: str, item_codes):
	"""Last payer-billed date and count this year, per item."""
	if not item_codes or not compat.has_field("Sales Invoice", "hmis_payer_plan"):
		return {}, {}
	year_start = f"{getdate(nowdate()).year}-01-01"
	rows = frappe.db.sql(
		"""select sii.item_code, max(si.posting_date) as last_date,
			sum(case when si.posting_date >= %(ys)s then 1 else 0 end) as cnt
		from `tabSales Invoice Item` sii join `tabSales Invoice` si on si.name = sii.parent
		where si.docstatus = 1 and si.hmis_patient = %(p)s and si.hmis_payer_plan = %(plan)s
			and si.hmis_payer_role = 'Payer' and sii.item_code in %(items)s
		group by sii.item_code""",
		{"p": patient, "plan": plan, "items": tuple(item_codes), "ys": year_start},
		as_dict=True,
	)
	return {r.item_code: getdate(r.last_date) for r in rows}, {r.item_code: cint(r.cnt) for r in rows}


def allergies(patient: str) -> set:
	out = set()
	if compat.has_field("Patient", "hmis_allergies"):
		for r in frappe.get_all(
			"HMIS Patient Allergy", filters={"parent": patient, "parenttype": "Patient"}, pluck="allergen"
		):
			out.add((r or "").strip().upper())
	return {a for a in out if a}


def stock_map(lines: List[OrderLine]) -> dict:
	out = {}
	for line in lines:
		if line.is_stock and line.warehouse:
			out[(line.item_code, line.warehouse)] = flt(
				frappe.db.get_value("Bin", {"item_code": line.item_code, "warehouse": line.warehouse}, "actual_qty")
			)
	return out


def encounter_diagnoses(encounter) -> list:
	codes = [r.icd11_code for r in (encounter.get("hmis_icd11_diagnoses") or []) if r.icd11_code]
	# core "codification_table" (Medical Code) rows, when coded in ICD-11
	for r in encounter.get("codification_table") or []:
		code = r.get("code") or r.get("code_value") or r.get("medical_code")
		if code and icd11.is_valid(str(code).split(" ")[0]):
			codes.append(str(code).split(" ")[0])
	return codes


def build_context(encounter, lines: List[OrderLine]) -> CheckContext:
	s = settings()
	visit = visit_for(encounter)
	policy = load_policy(visit.patient_policy) if visit and visit.payer_type != "Cash" else None
	plan = load_plan(policy.plan) if policy else None
	last, counts = claim_history(encounter.patient, plan.name, [x.item_code for x in lines]) if plan else ({}, {})
	return CheckContext(
		today=getdate(encounter.get("encounter_date") or nowdate()),
		age_years=patient_age_years(encounter.patient),
		gender=frappe.db.get_value("Patient", encounter.patient, "sex"),
		diagnoses=encounter_diagnoses(encounter),
		allergies=allergies(encounter.patient),
		stock=stock_map(lines),
		last_claim_dates=last,
		claims_this_year=counts,
		policy=policy,
		plan=plan,
		stock_severity=s.stock_check_severity or "warn",
		coverage_severity=s.coverage_check_severity or "warn",
		allergy_severity=s.allergy_severity or "block",
	)


def run_checks(encounter) -> CheckResult:
	lines = build_lines(encounter)
	return check_orders(lines, build_context(encounter, lines))


def apply_results(encounter, result: CheckResult) -> None:
	by_row = {line.row_name: line for line in result.lines}
	for table, *_ in ORDER_TABLES:
		if not encounter.meta.has_field(table):
			continue
		for row in encounter.get(table) or []:
			res = by_row.get(f"{table}:{row.idx}")
			if not res or not hasattr(row, "hmis_payer"):
				continue
			row.hmis_payer = res.payer
			worst = "ok"
			for i in res.issues:
				if i.severity == "block":
					worst = "block"
				elif i.severity == "warn" and worst != "block":
					worst = "warn"
			row.hmis_check_status = worst
	if encounter.meta.has_field("hmis_order_checks"):
		encounter.hmis_order_checks = json.dumps(result.as_dict(), default=str)
