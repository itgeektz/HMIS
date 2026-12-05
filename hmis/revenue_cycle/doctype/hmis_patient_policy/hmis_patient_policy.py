# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class HMISPatientPolicy(Document):
	def validate(self):
		if self.valid_from and self.valid_till and getdate(self.valid_till) < getdate(self.valid_from):
			frappe.throw(_("Valid Till cannot be before Valid From"))
		dup = frappe.db.exists(
			"HMIS Patient Policy",
			{"payer_plan": self.payer_plan, "member_number": self.member_number, "name": ("!=", self.name), "is_active": 1},
		)
		if dup and self.is_active:
			frappe.throw(_("Member number {0} is already active on policy {1}").format(self.member_number, dup))
