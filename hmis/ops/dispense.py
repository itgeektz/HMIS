"""Pharmacy dispensing through ERPNext stock.

Encounter submit -> HMIS Dispense (worklist) -> pharmacist confirms qty/batches
-> submit posts a Stock Entry (Material Issue) from the dispensing warehouse,
charged to the department cost center. Returns post a Material Receipt.
Billing stays on the payer/patient invoices (non-stock), so stock and revenue
are never double counted.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from hmis import compat
from hmis.engine.operations import BatchStock, plan_fefo
from hmis.ops.accounting import cost_center_for
from hmis.utils.context import settings


def batch_stock(item_code, warehouse):
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	rows = get_batch_qty(warehouse=warehouse, item_code=item_code) or []
	out = []
	for r in rows:
		r = frappe._dict(r)
		if flt(r.qty) <= 0 or not r.batch_no:
			continue
		exp = frappe.db.get_value("Batch", r.batch_no, "expiry_date")
		out.append(BatchStock(r.batch_no, flt(r.qty), getdate(exp) if exp else None))
	return out


def bin_qty(item_code, warehouse):
	return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))


def from_encounter(encounter, method=None):
	"""Patient Encounter on_submit: one dispense per encounter for its drug lines."""
	if not cint(settings().get("auto_create_dispense")) or not encounter.meta.has_field("drug_prescription"):
		return
	if frappe.db.exists("HMIS Dispense", {"encounter": encounter.name, "docstatus": ("<", 2)}):
		return
	from hmis.utils.orders import build_lines, visit_for, warehouse_for

	lines = [x for x in build_lines(encounter) if x.kind == "Drug" and x.is_stock]
	if not lines:
		return
	warehouse = warehouse_for(encounter)
	if not warehouse:
		frappe.msgprint(_("No pharmacy warehouse configured for {0}; dispense not created").format(encounter.company), alert=True)
		return
	visit = visit_for(encounter)
	payer_by_row = {f"drug_prescription:{r.idx}": r.get("hmis_payer") for r in encounter.drug_prescription}
	d = frappe.get_doc(
		{
			"doctype": "HMIS Dispense",
			"patient": encounter.patient,
			"company": encounter.company,
			"posting_date": nowdate(),
			"warehouse": warehouse,
			"cost_center": cost_center_for(encounter.company, encounter.get("medical_department")),
			"encounter": encounter.name,
			"visit": visit.name if visit else None,
			"practitioner": encounter.practitioner,
			"items": [
				{"item_code": x.item_code, "prescribed_qty": x.qty, "qty": x.qty, "payer": payer_by_row.get(x.row_name), "source_row": x.row_name}
				for x in lines
			],
		}
	)
	d.flags.ignore_permissions = True
	d.insert()
	return d.name


def allocate(doc):
	"""Split rows of batch items across batches, FEFO; set expiry; flag shortages."""
	min_days = cint(settings().get("min_shelf_days"))
	new_rows, notes = [], []
	for row in doc.items:
		has_batch = cint(frappe.get_cached_value("Item", row.item_code, "has_batch_no"))
		if not has_batch or row.batch_no:
			if row.batch_no:
				row.expiry_date = frappe.db.get_value("Batch", row.batch_no, "expiry_date")
			new_rows.append(row.as_dict())
			continue
		plan = plan_fefo(flt(row.qty), batch_stock(row.item_code, doc.warehouse), getdate(doc.posting_date), min_days)
		if not plan.allocations:
			new_rows.append(dict(row.as_dict(), qty=0, note=_("No usable batch")))
			notes.append(f"{row.item_code}: no usable batch")
			continue
		for i, a in enumerate(plan.allocations):
			r = row.as_dict()
			r.update({"qty": a.qty, "batch_no": a.batch_no, "expiry_date": a.expiry, "prescribed_qty": row.prescribed_qty if i == 0 else 0, "name": None})
			new_rows.append(r)
		if plan.shortfall:
			notes.append(f"{row.item_code}: short by {plan.shortfall:g}")
	doc.set("items", [])
	for r in new_rows:
		for k in ("name", "idx", "parent", "parentfield", "parenttype", "doctype"):
			r.pop(k, None)
		doc.append("items", r)
	return notes


def check_stock(doc):
	shortages = []
	for row in doc.items:
		if flt(row.qty) <= 0:
			continue
		if row.batch_no:
			avail = next((b.qty for b in batch_stock(row.item_code, doc.warehouse) if b.batch_no == row.batch_no), 0)
		else:
			avail = bin_qty(row.item_code, doc.warehouse)
		if flt(row.qty) > flt(avail) + 1e-9:
			shortages.append((row, avail))
	return shortages


def make_stock_entry(doc, purpose="Material Issue", rows=None):
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = purpose
	se.purpose = purpose
	se.company = doc.company
	se.posting_date = nowdate()
	se.set_posting_time = 1
	if se.meta.has_field("remarks"):
		se.remarks = _("HMIS {0} for patient {1}").format(doc.name, doc.patient)
	for row in rows if rows is not None else doc.items:
		if flt(row.qty) <= 0:
			continue
		item = {
			"item_code": row.item_code,
			"qty": flt(row.qty),
			"uom": row.uom or frappe.get_cached_value("Item", row.item_code, "stock_uom"),
			"conversion_factor": 1,
			"cost_center": doc.cost_center,
		}
		if purpose == "Material Issue":
			item["s_warehouse"] = doc.warehouse
		else:
			item["t_warehouse"] = doc.warehouse
			item["allow_zero_valuation_rate"] = 1
		if row.batch_no:
			item["batch_no"] = row.batch_no
			if compat.has_field("Stock Entry Detail", "use_serial_batch_fields"):
				item["use_serial_batch_fields"] = 1  # v15+: batch field instead of a bundle
		se.append("items", item)
	if not se.items:
		frappe.throw(_("Nothing to dispense"))
	se.flags.ignore_permissions = True
	se.insert()
	se.submit()
	return se.name


@frappe.whitelist(methods=["POST"])
def make_return(dispense, items=None):
	"""Return dispensed medicine: items = [{"item_code", "batch_no", "qty"}] (default: everything)."""
	doc = frappe.get_doc("HMIS Dispense", dispense)
	doc.check_permission("write")
	if doc.docstatus != 1 or doc.return_stock_entry:
		frappe.throw(_("Only a dispensed, not yet returned dispense can be returned"))
	wanted = frappe.parse_json(items) if items else None
	rows = []
	for row in doc.items:
		qty = flt(row.qty)
		if wanted is not None:
			m = next((w for w in wanted if w.get("item_code") == row.item_code and (w.get("batch_no") or None) == (row.batch_no or None)), None)
			qty = min(flt(m.get("qty")), qty) if m else 0
		if qty > 0:
			rows.append(frappe._dict(item_code=row.item_code, qty=qty, uom=row.uom, batch_no=row.batch_no))
	name = make_stock_entry(doc, "Material Receipt", rows)
	doc.db_set({"return_stock_entry": name, "status": "Returned"})
	return name
