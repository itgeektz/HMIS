# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from hmis.ops import dispense as D
from hmis.utils.context import settings


class HMISDispense(Document):
	def validate(self):
		if self.docstatus == 0 and any(cint(frappe.get_cached_value("Item", r.item_code, "has_batch_no")) and not r.batch_no and flt(r.qty) > 0 for r in self.items):
			notes = D.allocate(self)
			if notes:
				frappe.msgprint("<br>".join(notes), title=_("Batch allocation"), indicator="orange")
		for r in self.items:
			if flt(r.qty) < 0:
				frappe.throw(_("Row {0}: quantity cannot be negative").format(r.idx))

	def before_submit(self):
		if not any(flt(r.qty) > 0 for r in self.items):
			frappe.throw(_("Nothing to dispense"))
		short = D.check_stock(self)
		if short:
			frappe.throw(
				_("Insufficient stock in {0}:").format(self.warehouse)
				+ "<br>"
				+ "<br>".join(f"{r.item_code} {r.batch_no or ''}: need {flt(r.qty):g}, have {flt(a):g}" for r, a in short),
				title=_("Stock shortage"),
			)
		prescribed = sum(flt(r.prescribed_qty) for r in self.items)
		dispensed = sum(flt(r.qty) for r in self.items)
		if dispensed + 1e-9 < prescribed and not cint(settings().get("allow_partial_dispense")):
			frappe.throw(_("Partial dispensing is not allowed"))
		self.status = "Partly Dispensed" if dispensed + 1e-9 < prescribed else "Dispensed"

	def on_submit(self):
		self.db_set("stock_entry", D.make_stock_entry(self))

	def on_cancel(self):
		for field in ("return_stock_entry", "stock_entry"):
			name = self.get(field)
			if name and frappe.db.get_value("Stock Entry", name, "docstatus") == 1:
				frappe.get_doc("Stock Entry", name).cancel()
		self.db_set("status", "Cancelled")
