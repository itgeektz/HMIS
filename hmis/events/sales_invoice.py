"""Payer correction at billing.

A *payer* invoice (customer = insurer, ``hmis_payer_role = Payer``) may only
carry what the patient's plan covers. On validate of a draft, every line is
re-checked against the plan; uncovered lines are moved to a draft *patient*
invoice when "Auto-correct payer" is on, otherwise the user is warned (and
blocked on submit).
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from hmis.engine.order_checks import PATIENT, CheckContext, OrderLine, check_orders
from hmis.utils.context import patient_age_years, settings
from hmis.utils.orders import claim_history, load_plan, load_policy


def _payer_issues(doc):
	if doc.get("hmis_payer_role") != "Payer" or not doc.get("hmis_patient_policy"):
		return []
	policy = load_policy(doc.hmis_patient_policy)
	plan = load_plan(policy.plan) if policy else None
	if not plan:
		return [(row, "No active payer plan") for row in doc.items]
	lines = [
		OrderLine(
			idx=row.idx,
			kind=row.get("hmis_order_kind") or "Consultation",
			item_code=row.item_code,
			qty=flt(row.qty),
			item_group=row.item_group,
			preauth_number=row.get("hmis_preauth_number") or doc.get("hmis_preauth_number"),
		)
		for row in doc.items
	]
	last, counts = claim_history(doc.hmis_patient, plan.name, [x.item_code for x in lines]) if doc.get("hmis_patient") else ({}, {})
	ctx = CheckContext(
		today=getdate(doc.posting_date or nowdate()),
		age_years=patient_age_years(doc.hmis_patient) if doc.get("hmis_patient") else None,
		gender=frappe.db.get_value("Patient", doc.hmis_patient, "sex") if doc.get("hmis_patient") else None,
		diagnoses=_visit_diagnoses(doc),
		last_claim_dates=last,
		claims_this_year=counts,
		policy=policy,
		plan=plan,
	)
	result = check_orders(lines, ctx)
	by_idx = {row.idx: row for row in doc.items}
	out = []
	for res in result.lines:
		if res.payer == PATIENT:
			reason = "; ".join(i.message for i in res.issues) or _("Not covered")
			out.append((by_idx[res.idx], reason))
	return out


def _visit_diagnoses(doc):
	if not doc.get("hmis_visit"):
		return []
	enc = frappe.db.get_value("Patient Visit", doc.hmis_visit, "encounter")
	if not enc:
		return []
	return frappe.get_all("HMIS Encounter Diagnosis", filters={"parent": enc, "parenttype": "Patient Encounter"}, pluck="icd11_code")


def validate(doc, method=None):
	if doc.docstatus != 0 or getattr(doc.flags, "hmis_payer_checked", False):
		return
	issues = _payer_issues(doc)
	doc.flags.hmis_payer_checked = True
	if not issues:
		return
	if cint(settings().auto_correct_payer) and len(issues) < len(doc.items):
		moved = _move_to_patient_invoice(doc, issues)
		frappe.msgprint(
			_("Moved {0} uncovered line(s) to patient invoice {1}").format(len(issues), moved),
			indicator="blue",
			alert=True,
		)
	else:
		doc.flags.hmis_payer_issues = issues
		frappe.msgprint(
			"<br>".join(f"Row {row.idx} <b>{row.item_code}</b>: {reason}" for row, reason in issues),
			title=_("Lines not covered by the payer"),
			indicator="orange",
		)


def _move_to_patient_invoice(doc, issues):
	customer = frappe.db.get_value("Patient", doc.hmis_patient, "customer") if doc.get("hmis_patient") else None
	if not customer:
		frappe.throw(_("Patient {0} has no linked Customer; cannot move uncovered lines").format(doc.get("hmis_patient")))
	pinv = frappe.new_doc("Sales Invoice")
	pinv.update(
		{
			"customer": customer,
			"company": doc.company,
			"posting_date": doc.posting_date,
			"due_date": doc.get("due_date") or doc.posting_date,
			"hmis_patient": doc.get("hmis_patient"),
			"hmis_visit": doc.get("hmis_visit"),
			"hmis_payer_role": "Patient",
			"currency": doc.currency,
			"selling_price_list": doc.selling_price_list,
			"ignore_pricing_rule": 1,
		}
	)
	if doc.meta.has_field("patient") and doc.get("patient"):
		pinv.patient = doc.patient
	move = {row.name for row, _reason in issues}
	reasons = {row.name: reason for row, reason in issues}
	keep = []
	for row in doc.items:
		if row.name in move:
			pinv.append(
				"items",
				{
					"item_code": row.item_code,
					"qty": row.qty,
					"rate": row.rate,
					"uom": row.uom,
					"warehouse": row.get("warehouse"),
					"cost_center": row.get("cost_center"),
					"income_account": row.get("income_account"),
					"hmis_payer_share_reason": reasons[row.name][:140],
				},
			)
		else:
			keep.append(row)
	doc.set("items", keep)
	for i, row in enumerate(doc.items, 1):
		row.idx = i
	doc.calculate_taxes_and_totals()
	pinv.flags.hmis_payer_checked = True
	pinv.flags.ignore_permissions = True
	pinv.set_missing_values()
	pinv.insert()
	if doc.get("hmis_visit"):
		frappe.db.set_value("Patient Visit", doc.hmis_visit, "patient_invoice", pinv.name)
	return pinv.name


def before_submit(doc, method=None):
	if doc.get("hmis_payer_role") != "Payer":
		return
	issues = _payer_issues(doc)
	if issues:
		frappe.throw(
			_("This payer invoice contains lines the plan does not cover. Move them to the patient invoice first:")
			+ "<br>"
			+ "<br>".join(f"Row {row.idx} {row.item_code}: {reason}" for row, reason in issues)
		)
