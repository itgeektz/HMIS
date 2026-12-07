# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class DHASettings(Document):
	def validate(self):
		if self.enabled and self.environment != "Mock":
			for f in ("client_id", "facility_code"):
				if not self.get(f):
					frappe.throw(_("{0} is required for {1}").format(self.meta.get_label(f), self.environment))
		for row in (self.allowed_combinations or "").splitlines():
			if row.strip() and "+" not in row:
				frappe.throw(_("Allowed combination '{0}' must look like SHA-07+SHA-19").format(row))

	def on_update(self):
		from hmis.dha.client import TOKEN_KEY

		frappe.cache().delete_value(TOKEN_KEY)
