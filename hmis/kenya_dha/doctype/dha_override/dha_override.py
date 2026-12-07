# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class DHAOverride(Document):
	def validate(self):
		if self.is_new():
			self.requested_by = frappe.session.user
			self.status = "Requested"
		before = self.get_doc_before_save()
		if before and before.status != self.status:
			if before.status != "Requested":
				frappe.throw(_("A decided override cannot be changed"))
			if self.requested_by == frappe.session.user:
				frappe.throw(_("The requester cannot approve their own override (maker-checker)"))
			self.approved_by, self.decided_on = frappe.session.user, now_datetime()
