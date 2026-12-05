import frappe
from frappe import _
from frappe.utils import getdate


def validate_employee(doc, method=None):
	if doc.meta.has_field("hmis_practitioner") and not doc.is_new():
		doc.hmis_practitioner = frappe.db.get_value("Healthcare Practitioner", {"employee": doc.name}, "name")
	for r in doc.get("hmis_credentials") or []:
		if r.valid_from and r.valid_till and getdate(r.valid_till) < getdate(r.valid_from):
			frappe.throw(_("Credential row {0}: Valid Till is before Valid From").format(r.idx))
	if doc.get("hmis_staff_type") and doc.get("status") == "Active" and not doc.get("user_id"):
		frappe.msgprint(_("Link a User to give {0} clinical access in HMIS").format(doc.employee_name), alert=True)
