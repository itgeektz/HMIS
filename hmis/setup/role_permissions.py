"""Role permissions for HMIS roles on doctypes that come from Frappe Health and ERPNext.

The absorbed healthcare doctypes only grant Physician, Nursing User, Laboratory User and similar
roles; HMIS staff roles need these so front desk, nurses, lab and cashiers can work without
System Manager. Added as Custom DocPerm on install and every migrate; existing rights are kept.
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

R, W, C, S, X = "read", "write", "create", "submit", "cancel"

PERMS = {
	"HMIS Front Desk": {
		"Patient": (R, W, C), "Patient Appointment": (R, W, C), "Healthcare Practitioner": (R,), "Appointment Type": (R,),
		"Healthcare Service Unit": (R,), "Medical Department": (R,), "Vital Signs": (R,), "Sales Invoice": (R,), "Customer": (R,),
	},
	"HMIS Nurse": {
		"Patient": (R, W), "Vital Signs": (R, W, C, S), "Patient Appointment": (R,), "Patient Encounter": (R,), "Healthcare Practitioner": (R,),
		"Healthcare Service Unit": (R,), "Medical Department": (R,), "Lab Test": (R,),
	},
	"HMIS Billing": {
		"Patient": (R,), "Sales Invoice": (R, W, C, S, X), "Payment Entry": (R, W, C, S, X), "Customer": (R, W, C), "Patient Encounter": (R,),
		"Patient Appointment": (R,), "Healthcare Practitioner": (R,), "Mode of Payment": (R,),
	},
	"HMIS Lab Technologist": {"Patient": (R,), "Lab Test": (R, W, C), "Lab Test Template": (R,), "Healthcare Practitioner": (R,)},
	"HMIS Lab Reception": {"Patient": (R,), "Lab Test": (R,), "Lab Test Template": (R,)},
	"HMIS Pathologist": {"Patient": (R,), "Lab Test": (R, W, C, S), "Lab Test Template": (R, W)},
	"Physician": {"Lab Test": (R,), "Sales Invoice": (R,)},
}


def ensure():
	for role, doctypes in PERMS.items():
		if not frappe.db.exists("Role", role):
			continue
		for doctype, rights in doctypes.items():
			if not frappe.db.exists("DocType", doctype):
				continue
			meta = frappe.get_meta(doctype)
			current = frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0}, list(rights), as_dict=True)
			if current and all(current.get(r) for r in rights):
				continue
			if not current:
				add_permission(doctype, role, 0)
			for r in rights:
				if r in (S, X) and not meta.is_submittable:
					continue
				update_permission_property(doctype, role, 0, r, 1, validate=False)
	frappe.clear_cache()
