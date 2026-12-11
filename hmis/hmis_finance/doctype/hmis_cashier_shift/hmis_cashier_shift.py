# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class HMISCashierShift(Document):
	def validate(self):
		if self.is_new():
			self.user = self.user or frappe.session.user
			self.status = "Open"
			self.opened_on = self.opened_on or now_datetime()
			other = frappe.db.get_value("HMIS Cashier Shift", {"user": self.user, "company": self.company, "status": "Open", "name": ("!=", self.name)})
			if other:
				frappe.throw(_("{0} already has an open shift: {1}").format(self.user, other))
