"""Create payer + patient invoices for a visit, split by the plan."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from hmis.engine.billing import BillLine, split
from hmis.engine.order_checks import check_orders, find_rule
from hmis.utils.context import settings
from hmis.utils.orders import build_context, build_lines, price_for


def _price_list(visit, plan_doc):
	if plan_doc and plan_doc.price_list:
		return plan_doc.price_list
	if frappe.db.exists("HMIS Company Settings", visit.company):
		pl = frappe.get_cached_value("HMIS Company Settings", visit.company, "default_price_list")
		if pl:
			return pl
	return frappe.db.get_single_value("Selling Settings", "selling_price_list")


def _bill_lines(visit):
	if not visit.encounter:
		frappe.throw(_("Visit {0} has no encounter yet").format(visit.name))
	enc = frappe.get_doc("Patient Encounter", visit.encounter)
	lines = build_lines(enc)
	ctx = build_context(enc, lines)
	result = check_orders(lines, ctx)
	plan_doc = frappe.get_cached_doc("HMIS Payer Plan", ctx.plan.name) if ctx.plan else None
	price_list = _price_list(visit, plan_doc)
	rules = {}
	bl = []
	from hmis.finance.opd_drugs import on_dispense

	drugs_later = on_dispense() and not enc.get("inpatient_record")
	for line, res in zip(lines, result.lines):
		if drugs_later and line.kind == "Drug":
			continue  # billed when the pharmacy dispenses
		rule = find_rule(ctx.plan, line) if ctx.plan else None
		bl.append(
			BillLine(
				item_code=line.item_code,
				qty=line.qty,
				rate=price_for(line.item_code, price_list),
				payer=res.payer,
				coverage_pct=res.coverage_pct,
				copay_amount=res.copay_amount,
				max_qty=rule.max_qty_per_visit if rule else 0,
				preauth_required=bool((rule and rule.preauth_required) or (ctx.plan and ctx.plan.preauth_all)),
				preauth_number=line.preauth_number or visit.get("preauth_number"),
				reference=line.row_name,
			)
		)
		rules[line.row_name] = line.kind
	fee = _consultation_line(visit, ctx, price_list)
	if fee:
		bl.insert(0, fee)
		rules[fee.reference] = "Consultation"
	return bl, ctx, plan_doc, price_list, rules


def _consultation_line(visit, ctx, price_list):
	"""The doctor's fee goes on the visit bill unless it was collected at registration, waived or free."""
	if visit.get("consultation_invoice") or visit.get("consultation_fee_status") not in ("On Visit Bill", "To Collect"):
		return None
	from hmis.api.opd import consultation_charge

	item, rate = consultation_charge(visit)
	if not item:
		return None
	covered = bool(ctx.plan)
	return BillLine(item_code=item, qty=1, rate=rate or price_for(item, price_list), payer="Insurance" if covered else "Patient",
		coverage_pct=100 if covered else 0, reference="consultation")


@frappe.whitelist()
def preview_split(visit):
	v = frappe.get_doc("Patient Visit", visit)
	v.check_permission("read")
	bl, ctx, plan_doc, _pl, _k = _bill_lines(v)
	res = split(bl, _remaining_limit(v, plan_doc), cint(settings().preauth_missing_moves_to_patient))
	return {
		"payer": plan_doc.payer if plan_doc else None,
		"payer_total": float(res.payer_total),
		"patient_total": float(res.patient_total),
		"payer_lines": [vars(x) | {"rate": float(x.rate), "amount": float(x.amount)} for x in res.payer_lines],
		"patient_lines": [vars(x) | {"rate": float(x.rate), "amount": float(x.amount)} for x in res.patient_lines],
	}


def _remaining_limit(visit, plan_doc):
	if not plan_doc:
		return None
	limits = []
	if flt(plan_doc.visit_limit_amount):
		limits.append(flt(plan_doc.visit_limit_amount))
	if flt(plan_doc.annual_limit_amount):
		used = frappe.db.sql(
			"""select coalesce(sum(grand_total), 0) from `tabSales Invoice`
			where docstatus = 1 and hmis_patient = %s and hmis_payer_plan = %s and hmis_payer_role = 'Payer'
			and year(posting_date) = year(%s)""",
			(visit.patient, plan_doc.name, nowdate()),
		)[0][0]
		limits.append(max(flt(plan_doc.annual_limit_amount) - flt(used), 0))
	return min(limits) if limits else None


def _make_invoice(visit, customer, role, lines, price_list, kinds, plan_doc=None):
	si = frappe.new_doc("Sales Invoice")
	si.update(
		{
			"customer": customer,
			"company": visit.company,
			"posting_date": nowdate(),
			"due_date": nowdate(),
			"selling_price_list": price_list,
			"ignore_pricing_rule": 1,
			"hmis_patient": visit.patient,
			"hmis_visit": visit.name,
			"hmis_payer_role": role,
			"hmis_patient_policy": visit.patient_policy if role == "Payer" else None,
			"hmis_payer_plan": plan_doc.name if (plan_doc and role == "Payer") else None,
			"hmis_preauth_number": visit.get("preauth_number"),
		}
	)
	if si.meta.has_field("patient"):
		si.patient = visit.patient
	from hmis.ops.accounting import cost_center_for, income_account_for

	cc = cost_center_for(visit.company, visit.medical_department)
	income = income_account_for(visit.company, visit.medical_department)
	if cc:
		si.cost_center = cc
	for line in lines:
		si.append(
			"items",
			{
				"item_code": line.item_code,
				"qty": line.qty,
				"rate": float(line.rate),
				"hmis_payer_share_reason": (line.reason or "")[:140],
				"hmis_order_kind": kinds.get(line.reference),
			},
		)
	si.flags.hmis_payer_checked = True
	si.set_missing_values()
	for row, line in zip(si.items, lines):
		row.rate = float(line.rate)
		row.amount = float(line.amount)
		if cc:
			row.cost_center = cc
		if income:
			row.income_account = income
	si.calculate_taxes_and_totals()
	si.insert()
	return si.name


@frappe.whitelist(methods=["POST"])
def make_split_invoices(visit):
	v = frappe.get_doc("Patient Visit", visit)
	v.check_permission("write")
	frappe.has_permission("Sales Invoice", "create", throw=True)
	if v.payer_invoice or v.patient_invoice:
		frappe.throw(_("Invoices already exist for visit {0}").format(v.name))
	bl, ctx, plan_doc, price_list, kinds = _bill_lines(v)
	if not bl:
		frappe.throw(_("Nothing to bill on visit {0}").format(v.name))
	res = split(bl, _remaining_limit(v, plan_doc), cint(settings().preauth_missing_moves_to_patient))
	out = {}
	if res.payer_lines:
		out["payer_invoice"] = _make_invoice(v, plan_doc.payer, "Payer", res.payer_lines, price_list, kinds, plan_doc)
	if res.patient_lines:
		customer = frappe.db.get_value("Patient", v.patient, "customer")
		if not customer:
			frappe.throw(_("Link a Customer to patient {0} before billing").format(v.patient))
		out["patient_invoice"] = _make_invoice(v, customer, "Patient", res.patient_lines, price_list, kinds)
	if v.consultation_fee_status == "To Collect" and not v.consultation_invoice and any(x.reference == "consultation" for x in bl):
		out["consultation_fee_status"] = "On Visit Bill"
	v.db_set(out)
	out.pop("consultation_fee_status", None)
	return out

