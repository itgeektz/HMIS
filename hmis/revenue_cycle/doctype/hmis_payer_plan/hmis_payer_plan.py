# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

ORDER_TYPES = ("Drug", "Lab", "Radiology", "Procedure", "Therapy", "Consultation")


class HMISPayerPlan(Document):
	def validate(self):
		for f in ("default_coverage_pct", "default_copay_pct"):
			if not 0 <= flt(self.get(f)) <= 100:
				frappe.throw(_("{0} must be between 0 and 100").format(self.meta.get_label(f)))
		seen = set()
		for r in self.rules:
			key = (r.applies_to_type, r.applies_to)
			if key in seen:
				frappe.throw(_("Rule row {0}: duplicate rule for {1} {2}").format(r.idx, *key))
			seen.add(key)
			if r.applies_to_type == "Order Type" and r.applies_to not in ORDER_TYPES:
				frappe.throw(_("Rule row {0}: Order Type must be one of {1}").format(r.idx, ", ".join(ORDER_TYPES)))
			if r.applies_to_type in ("Item", "Item Group") and not frappe.db.exists(r.applies_to_type, r.applies_to):
				frappe.throw(_("Rule row {0}: {1} {2} not found").format(r.idx, r.applies_to_type, r.applies_to))
			if r.min_age and r.max_age and flt(r.max_age) < flt(r.min_age):
				frappe.throw(_("Rule row {0}: Max Age is below Min Age").format(r.idx))
			if r.required_icd11_prefixes:
				from hmis.engine import icd11

				r.required_icd11_prefixes = ", ".join(icd11.split_prefixes(r.required_icd11_prefixes))
