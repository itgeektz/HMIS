"""Pharmacy reorder: consumption-based suggestions -> draft Material Requests."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, nowdate

from hmis.engine.operations import ReorderInput, suggest_reorder
from hmis.utils.context import settings


def pharmacy_warehouses(company):
	if not frappe.db.exists("HMIS Company Settings", company):
		return []
	cs = frappe.get_cached_doc("HMIS Company Settings", company)
	return sorted({w for w in (cs.opd_cash_warehouse, cs.opd_insurance_warehouse, cs.ipd_warehouse) if w})


def suggestions(company, warehouses=None):
	s = settings()
	lookback = cint(s.get("reorder_lookback_days")) or 30
	since = add_days(nowdate(), -lookback)
	out = []
	for wh in warehouses or pharmacy_warehouses(company):
		consumed = {
			r.item_code: -flt(r.qty)
			for r in frappe.db.sql(
				"""select item_code, sum(actual_qty) qty from `tabStock Ledger Entry`
				where warehouse=%s and actual_qty < 0 and is_cancelled=0 and posting_date >= %s
				group by item_code""",
				(wh, since),
				as_dict=True,
			)
		}
		bins = {
			b.item_code: b
			for b in frappe.get_all("Bin", filters={"warehouse": wh}, fields=["item_code", "actual_qty", "ordered_qty", "indented_qty"])
		}
		levels = {
			r.parent: r
			for r in frappe.get_all(
				"Item Reorder", filters={"warehouse": wh}, fields=["parent", "warehouse_reorder_level", "warehouse_reorder_qty"]
			)
		}
		for item in set(consumed) | set(levels):
			b = bins.get(item) or frappe._dict(actual_qty=0, ordered_qty=0, indented_qty=0)
			lv = levels.get(item) or frappe._dict(warehouse_reorder_level=0, warehouse_reorder_qty=0)
			sug = suggest_reorder(
				ReorderInput(
					item,
					wh,
					flt(b.actual_qty),
					flt(b.ordered_qty) + flt(b.indented_qty),
					flt(consumed.get(item)),
					lookback,
					cint(s.get("reorder_lead_time_days")) or 7,
					cint(s.get("reorder_safety_days")) or 0,
					cint(s.get("reorder_cover_days")) or 30,
					flt(frappe.get_cached_value("Item", item, "min_order_qty")),
					flt(lv.warehouse_reorder_level),
					flt(lv.warehouse_reorder_qty),
				)
			)
			if sug:
				out.append(sug)
	return out


@frappe.whitelist(methods=["POST"])
def make_material_request(company, warehouses=None):
	frappe.has_permission("Material Request", "create", throw=True)
	sug = suggestions(company, frappe.parse_json(warehouses) if warehouses else None)
	if not sug:
		return None
	lead = cint(settings().get("reorder_lead_time_days")) or 7
	mr = frappe.get_doc(
		{
			"doctype": "Material Request",
			"material_request_type": "Purchase",
			"company": company,
			"transaction_date": nowdate(),
			"schedule_date": add_days(nowdate(), lead),
			"items": [
				{
					"item_code": x.item_code,
					"qty": x.qty,
					"warehouse": x.warehouse,
					"schedule_date": add_days(nowdate(), lead),
					"description": _("HMIS reorder: {0}").format(x.reason),
				}
				for x in sug
			],
		}
	)
	mr.flags.ignore_permissions = True
	mr.insert()
	return mr.name


def daily_reorder():
	if not cint(settings().get("auto_reorder")):
		return
	for company in frappe.get_all("HMIS Company Settings", pluck="name"):
		try:
			make_material_request(company)
		except Exception:
			frappe.log_error(title=f"HMIS reorder failed for {company}")
