# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate

ORDER_TYPES = ("Drug", "Lab", "Radiology", "Procedure", "Therapy", "Consultation")


class HMISFeeShareRule(Document):
	def validate(self):
		if not 0 <= flt(self.share_pct) <= 100:
			frappe.throw(_("Share % must be between 0 and 100"))
		if not flt(self.share_pct) and not flt(self.fixed_amount):
			frappe.throw(_("Set a Share % or a Fixed Amount"))
		if self.applies_to_type == "All":
			self.applies_to = None
		elif not self.applies_to:
			frappe.throw(_("Applies To is required"))
		elif self.applies_to_type == "Order Type" and self.applies_to not in ORDER_TYPES:
			frappe.throw(_("Order Type must be one of {0}").format(", ".join(ORDER_TYPES)))
		elif self.applies_to_type in ("Item", "Item Group") and not frappe.db.exists(self.applies_to_type, self.applies_to):
			frappe.throw(_("{0} {1} not found").format(self.applies_to_type, self.applies_to))
		if self.valid_from and self.valid_till and getdate(self.valid_till) < getdate(self.valid_from):
			frappe.throw(_("Valid Till is before Valid From"))
