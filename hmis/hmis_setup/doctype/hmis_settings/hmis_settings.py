# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from hmis.constants import PROTECTED_DOCTYPES


class HMISSettings(Document):
	def validate(self):
		for row in self.protected_doctypes:
			if row.document_type not in PROTECTED_DOCTYPES:
				frappe.throw(
					_("Row {0}: {1} has no permission hook. Add it to hmis.constants.PROTECTED_DOCTYPES first.").format(row.idx, row.document_type)
				)
		for row in self.vital_ranges:
			if row.max_age and row.min_age and row.max_age <= row.min_age:
				frappe.throw(_("Vital range row {0}: Max Age must exceed Min Age").format(row.idx))
		from hmis.engine import icd11

		for p in icd11.split_prefixes(self.sensitive_icd11_prefixes):
			if not p[:1].isalnum():
				frappe.throw(_("Invalid ICD-11 prefix {0}").format(p))
