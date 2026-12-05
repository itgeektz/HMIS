# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from hmis.ops import claims


class HMISClaimBatch(Document):
	def validate(self):
		if getdate(self.to_date) < getdate(self.from_date):
			frappe.throw(_("To Date cannot be before From Date"))
		seen = set()
		for r in self.lines:
			if r.sales_invoice in seen:
				frappe.throw(_("Invoice {0} is listed twice").format(r.sales_invoice))
			seen.add(r.sales_invoice)
			cust, role = frappe.db.get_value("Sales Invoice", r.sales_invoice, ["customer", "hmis_payer_role"]) or (None, None)
			if cust != self.payer or role != "Payer":
				frappe.throw(_("Invoice {0} is not a payer invoice of {1}").format(r.sales_invoice, self.payer))
		claims.evaluate(self)

	def on_trash(self):
		if any(r.settled_amount or r.settled_rejection for r in self.lines):
			frappe.throw(_("A claim batch with posted remittance cannot be deleted"))
