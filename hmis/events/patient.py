import frappe
from frappe import _


def validate(doc, method=None):
	seen = set()
	for row in doc.get("hmis_allergies") or []:
		row.allergen = (row.allergen or "").strip()
		key = (row.allergen_type, row.allergen.upper())
		if key in seen:
			frappe.throw(_("Allergy {0} is listed twice").format(row.allergen))
		seen.add(key)
	if doc.get("hmis_restricted") and not doc.get("hmis_restricted_reason"):
		frappe.throw(_("Enter the reason this patient's records are restricted"))
