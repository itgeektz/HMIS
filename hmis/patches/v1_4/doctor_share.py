"""Doctor share v2: seed policies and reason codes, and carry the old
HMIS Fee Share Rule / Entry records into HMIS Share Rule / Line."""

import frappe
from frappe.utils import flt

STATE = {"Accrued": "Payable", "Awaiting Payment": "Accrued", "Paid": "Paid", "Reversed": "Reversed"}


def execute():
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.setup.install import create_roles
	from hmis.share.policy import seed

	create_roles()
	install_custom_fields()
	seed()
	if frappe.db.table_exists("HMIS Fee Share Rule"):
		for r in frappe.get_all("HMIS Fee Share Rule", fields=["*"]):
			if frappe.db.exists("HMIS Share Rule", {"rule_name": r.rule_name, "company": r.company}):
				continue
			t = r.applies_to_type if r.applies_to_type in ("All", "Item", "Item Group", "Order Type") else "All"
			fixed = flt(r.fixed_amount) and not flt(r.share_pct)
			frappe.get_doc({"doctype": "HMIS Share Rule", "rule_name": r.rule_name, "company": r.company, "enabled": r.enabled, "priority": r.priority,
				"role": "Performing", "practitioner": r.practitioner, "medical_department": r.medical_department, "payer_type": "Any",
				"applies_to_type": t, "applies_to": r.applies_to, "value_type": "Fixed" if fixed else "Percent",
				"value": flt(r.fixed_amount) if fixed else flt(r.share_pct), "trigger": "Collection" if r.basis == "Collected" else "Billing",
				"valid_from": r.valid_from, "valid_till": r.valid_till}).insert(ignore_permissions=True)
	if frappe.db.table_exists("HMIS Fee Share Entry"):
		for e in frappe.get_all("HMIS Fee Share Entry", fields=["*"]):
			if frappe.db.exists("HMIS Share Line", {"source_doctype": "Sales Invoice", "source_name": e.sales_invoice, "item_code": e.item_code, "practitioner": e.practitioner}):
				continue
			st = STATE.get(e.status, "Accrued")
			frappe.get_doc({"doctype": "HMIS Share Line", "practitioner": e.practitioner, "role": "Performing", "company": e.company, "posting_date": e.posting_date,
				"source_doctype": "Sales Invoice", "source_name": e.sales_invoice, "item_code": e.item_code, "billed_amount": e.base_amount,
				"eligible_amount": e.base_amount, "gross_share": e.share_amount, "trigger": "Collection" if e.basis == "Collected" else "Billing",
				"realised_amount": e.share_amount if st in ("Payable", "Paid") else 0, "paid_amount": e.share_amount if st == "Paid" else 0,
				"state": st, "evidence_ok": 1, "is_adjustment": int(flt(e.share_amount) < 0), "payer_type": "Cash",
				"note": f"Migrated from {e.name}"}).insert(ignore_permissions=True)
