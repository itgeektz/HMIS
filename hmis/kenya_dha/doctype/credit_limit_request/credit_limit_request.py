# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class CreditLimitRequest(Document):
	def validate(self):
		row = self._payer_row()
		if self.is_new():
			self.current_limit = flt(row.credit_limit)
		before = self.get_doc_before_save()
		if before and before.status == "Requested" and self.status in ("Approved", "Rejected"):
			if self.owner == frappe.session.user and "System Manager" not in frappe.get_roles():
				frappe.throw(_("Another user must decide this request (maker-checker)"))
			from hmis.engine.multipayer import CreditRequest, PayerSetupError, apply_credit_decision

			try:
				new_limit = apply_credit_decision(flt(row.credit_limit), CreditRequest(self.payer_plan, flt(self.requested_increase), flt(self.approved_increase), self.status, self.fallback or "", self.remarks or ""))
			except PayerSetupError as e:
				frappe.throw(str(e))
			frappe.db.set_value("Visit Payer", row.name, "credit_limit", new_limit)
			self.decided_by = frappe.session.user

	def _payer_row(self):
		row = frappe.db.get_value("Visit Payer", {"parent": self.visit, "parenttype": "Patient Visit", "payer_plan": self.payer_plan}, ["name", "credit_limit"], as_dict=True)
		if not row:
			frappe.throw(_("{0} is not a payer on visit {1}").format(self.payer_plan, self.visit))
		return row
