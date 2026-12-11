"""OPD drugs billed on dispense (HMIS Finance Settings > OPD Drugs Billed = On dispense): the visit bill leaves the
drugs out and each submitted dispense is invoiced for the quantity actually given, split between payer and patient."""

import frappe
from frappe.utils import flt

from hmis.finance import common as C


def on_dispense():
	return (C.settings().get("opd_drug_billing") or "On prescription") == "On dispense"


def dispense_on_submit(doc, method=None):
	"""HMIS Dispense on_submit."""
	if not on_dispense() or not doc.encounter or frappe.db.get_value("Patient Encounter", doc.encounter, "inpatient_record"):
		return
	if frappe.db.exists("Sales Invoice", {"remarks": ("like", f"%{doc.name}%"), "docstatus": ("<", 2)}):
		return
	C.as_system(_bill, doc)


def _bill(doc):
	from hmis.api.billing import _make_invoice, _price_list, _remaining_limit
	from hmis.engine.billing import BillLine, split
	from hmis.engine.order_checks import check_orders, find_rule
	from hmis.utils.context import settings
	from hmis.utils.orders import build_context, build_lines, price_for

	enc = frappe.get_doc("Patient Encounter", doc.encounter)
	given = {}
	for it in doc.items:
		given[it.source_row or it.item_code] = given.get(it.source_row or it.item_code, 0) + flt(it.qty)
	lines = [ln for ln in build_lines(enc) if ln.kind == "Drug"]
	for ln in lines:
		ln.qty = given.get(ln.row_name, given.get(ln.item_code, 0))
	lines = [ln for ln in lines if ln.qty > 0]
	if not lines:
		return None
	ctx = build_context(enc, lines)
	result = check_orders(lines, ctx)
	plan_doc = frappe.get_cached_doc("HMIS Payer Plan", ctx.plan.name) if ctx.plan else None
	visit = frappe.get_doc("Patient Visit", doc.visit) if doc.visit else None
	price_list = _price_list(visit, plan_doc) if visit else frappe.db.get_single_value("Selling Settings", "selling_price_list")
	bl, kinds = [], {}
	for ln, res in zip(lines, result.lines):
		rule = find_rule(ctx.plan, ln) if ctx.plan else None
		bl.append(BillLine(item_code=ln.item_code, qty=ln.qty, rate=price_for(ln.item_code, price_list), payer=res.payer, coverage_pct=res.coverage_pct,
			copay_amount=res.copay_amount, max_qty=rule.max_qty_per_visit if rule else 0, reference=ln.row_name))
		kinds[ln.row_name] = "Drug"
	res = split(bl, _remaining_limit(visit, plan_doc) if visit else None, int(settings().preauth_missing_moves_to_patient or 0))
	out = []
	target = visit or frappe._dict(name=None, patient=doc.patient, company=doc.company, medical_department=enc.get("medical_department"),
		patient_policy=None, preauth_number=None)
	if res.payer_lines and plan_doc:
		out.append(_make_invoice(target, plan_doc.payer, "Payer", res.payer_lines, price_list, kinds, plan_doc))
	if res.patient_lines:
		out.append(_make_invoice(target, C.customer_for(doc.patient), "Patient", res.patient_lines, price_list, kinds))
	for name in out:
		frappe.db.set_value("Sales Invoice", name, "remarks", f"Pharmacy {doc.name}", update_modified=False)
	doc.add_comment("Info", "Billed on dispense: " + ", ".join(out))
	return out
