"""Employee (HRMS) is the source of truth for clinical staff.

* Employee save -> HMIS Clinical Staff upserted (user, company, medical
  department, staff type) and the linked Healthcare Practitioner kept in step.
* Employee Left / Inactive -> clinical staff disabled, practitioner inactive,
  open record-access grants revoked.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint

from hmis import compat
from hmis.utils.context import clear_user_cache, settings


def employee_for_practitioner(practitioner: str):
	if not practitioner:
		return None
	return frappe.db.get_value("Healthcare Practitioner", practitioner, "employee")


def practitioner_for_employee(employee: str):
	return frappe.db.get_value("Healthcare Practitioner", {"employee": employee}, "name")


def medical_department_for(emp) -> str | None:
	if emp.get("hmis_medical_department"):
		return emp.hmis_medical_department
	if emp.get("department") and compat.has_field("Department", "hmis_medical_department"):
		return frappe.db.get_value("Department", emp.department, "hmis_medical_department")
	return None


def on_update(doc, method=None):
	if not cint(settings().get("sync_employees")):
		return
	sync_employee(doc)


def sync_employee(emp):
	staff_type = emp.get("hmis_staff_type")
	practitioner = practitioner_for_employee(emp.name)
	active = emp.status == "Active"

	if practitioner:
		target = "Active" if active else "Inactive"
		if frappe.db.get_value("Healthcare Practitioner", practitioner, "status") != target:
			frappe.db.set_value("Healthcare Practitioner", practitioner, "status", target)
		if emp.user_id and not frappe.db.get_value("Healthcare Practitioner", practitioner, "user_id"):
			frappe.db.set_value("Healthcare Practitioner", practitioner, "user_id", emp.user_id)
		if emp.meta.has_field("hmis_practitioner") and emp.get("hmis_practitioner") != practitioner:
			emp.hmis_practitioner = practitioner
			emp.db_set("hmis_practitioner", practitioner, update_modified=False)

	if not emp.user_id or not (staff_type or practitioner):
		return
	dept = medical_department_for(emp)
	if frappe.db.exists("HMIS Clinical Staff", emp.user_id):
		staff = frappe.get_doc("HMIS Clinical Staff", emp.user_id)
	else:
		staff = frappe.new_doc("HMIS Clinical Staff")
		staff.user = emp.user_id
	staff.staff_type = staff_type or "Doctor"
	staff.practitioner = practitioner or staff.practitioner
	staff.enabled = 1 if active else 0
	if emp.company not in [r.company for r in staff.companies]:
		staff.append("companies", {"company": emp.company})
	if dept and dept not in [r.medical_department for r in staff.departments]:
		staff.append("departments", {"medical_department": dept})
	staff.flags.ignore_permissions = True
	staff.save()

	if not active:
		for g in frappe.get_all("Medical Record Access Grant", filters={"user": emp.user_id, "status": ("in", ["Approved", "Requested"])}, pluck="name"):
			frappe.db.set_value("Medical Record Access Grant", g, "status", "Revoked")
	clear_user_cache()


def sync_all():
	n = 0
	for name in frappe.get_all("Employee", filters={"user_id": ("is", "set")}, pluck="name"):
		sync_employee(frappe.get_doc("Employee", name))
		n += 1
	return n
