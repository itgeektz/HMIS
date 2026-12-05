"""Self-contained fixtures for integration tests (no dependency on other apps' test records)."""

from __future__ import annotations

import frappe
from frappe.utils import add_years, nowdate

COMPANY = "HMIS Test Hospital"
BRANCH = "HMIS Test Branch"


def before_tests():
	"""Complete ERPNext setup on a fresh test site, then install HMIS defaults."""
	frappe.clear_cache()
	try:
		from erpnext.setup.utils import before_tests as erpnext_before_tests

		erpnext_before_tests()
	except Exception:
		frappe.log_error(title="erpnext before_tests failed (continuing)")
	ensure_selling_defaults()
	from hmis.setup.install import after_install

	after_install()
	frappe.db.commit()


def _leaf(doctype, name, parent_field, root):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc({"doctype": doctype, doctype.lower().replace(" ", "_") + "_name": name, parent_field: root, "is_group": 0}).insert(ignore_permissions=True)
	return name


def ensure_selling_defaults():
	"""Patient.on_update creates a Customer from Selling Settings defaults; they must be leaf nodes."""
	ss = frappe.get_single("Selling Settings")
	cg = ss.customer_group
	if not cg or frappe.db.get_value("Customer Group", cg, "is_group"):
		root = frappe.db.get_value("Customer Group", {"is_group": 1, "parent_customer_group": ("in", ["", None])}) or "All Customer Groups"
		ss.customer_group = _leaf("Customer Group", "HMIS Patients", "parent_customer_group", root)
	t = ss.territory
	if not t or frappe.db.get_value("Territory", t, "is_group"):
		root = frappe.db.get_value("Territory", {"is_group": 1, "parent_territory": ("in", ["", None])}) or "All Territories"
		ss.territory = _leaf("Territory", "HMIS Territory", "parent_territory", root)
	ss.flags.ignore_permissions = True
	ss.save()
	frappe.db.commit()


def uid(prefix="t"):
	return f"{prefix}-{frappe.generate_hash(length=6)}"


def company(name=COMPANY, abbr=None):
	if frappe.db.exists("Company", name):
		return name
	frappe.get_doc(
		{
			"doctype": "Company",
			"company_name": name,
			"abbr": abbr or "".join(w[0] for w in name.split())[:4] + frappe.generate_hash(length=2).upper(),
			"default_currency": frappe.db.get_default("currency") or "USD",
			"country": frappe.db.get_default("country") or "United States",
		}
	).insert(ignore_permissions=True)
	return name


def gender(g="Male"):
	if not frappe.db.exists("Gender", g):
		frappe.get_doc({"doctype": "Gender", "gender": g}).insert(ignore_permissions=True)
	return g


def department(name):
	if not frappe.db.exists("Medical Department", name):
		frappe.get_doc({"doctype": "Medical Department", "department": name}).insert(ignore_permissions=True)
	return name


def user(email=None, roles=("Physician",)):
	email = email or f"{uid('u')}@hmis.test"
	if not frappe.db.exists("User", email):
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0})
		for r in roles:
			if not frappe.db.exists("Role", r):
				frappe.get_doc({"doctype": "Role", "role_name": r, "desk_access": 1}).insert(ignore_permissions=True)
			u.append("roles", {"role": r})
		u.insert(ignore_permissions=True)
	return email


def practitioner(user_id, dept, companies=(COMPANY,)):
	name = frappe.db.get_value("Healthcare Practitioner", {"user_id": user_id})
	if not name:
		p = frappe.get_doc({"doctype": "Healthcare Practitioner", "first_name": user_id.split("@")[0], "user_id": user_id, "department": dept, "status": "Active"})
		p.insert(ignore_permissions=True)
		name = p.name
	staff(user_id, "Doctor", companies, [dept], name)
	return name


def staff(user_id, staff_type, companies, depts, practitioner_name=None):
	if frappe.db.exists("HMIS Clinical Staff", user_id):
		frappe.delete_doc("HMIS Clinical Staff", user_id, ignore_permissions=True, force=True)
	frappe.get_doc(
		{
			"doctype": "HMIS Clinical Staff",
			"user": user_id,
			"staff_type": staff_type,
			"practitioner": practitioner_name,
			"enabled": 1,
			"companies": [{"company": c} for c in companies],
			"departments": [{"medical_department": d} for d in depts],
		}
	).insert(ignore_permissions=True)
	from hmis.utils.context import clear_user_cache

	clear_user_cache()


def patient(first_name=None, restricted=False, dob="1980-01-01", sex="Male"):
	p = frappe.get_doc(
		{
			"doctype": "Patient",
			"first_name": first_name or uid("Pat"),
			"sex": gender(sex),
			"dob": dob,
			"hmis_restricted": 1 if restricted else 0,
			"hmis_restricted_reason": "VIP" if restricted else None,
		}
	)
	p.insert(ignore_permissions=True)
	return p.name


def encounter(patient_name, practitioner_name, dept, company_name=COMPANY, **extra):
	e = frappe.get_doc(
		{
			"doctype": "Patient Encounter",
			"patient": patient_name,
			"practitioner": practitioner_name,
			"medical_department": dept,
			"company": company_name,
			"encounter_date": nowdate(),
			**extra,
		}
	)
	e.flags.hmis_skip_checks = True
	e.insert(ignore_permissions=True)
	return e


def service_point(name=None, lat=-6.7924, lng=39.2083, radius=80, company_name=COMPANY):
	name = name or uid("SP")
	frappe.get_doc(
		{
			"doctype": "HMIS Service Point",
			"service_point_name": name,
			"company": company_name,
			"token_prefix": "OPD",
			"latitude": lat,
			"longitude": lng,
			"geofence_radius_m": radius,
			"avg_service_minutes": 10,
			"active_counters": 1,
			"enabled": 1,
			"allow_remote_tokens": 1,
		}
	).insert(ignore_permissions=True)
	return name


def stock_item(code=None, group=None):
	code = code or uid("ITEM")
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": group or frappe.db.get_value("Item Group", {"is_group": 0}) or "All Item Groups",
				"stock_uom": frappe.db.get_value("UOM", {}) or "Nos",
				"is_stock_item": 1,
			}
		).insert(ignore_permissions=True)
	return code


def payer(name=None):
	name = name or uid("Insurer")
	if not frappe.db.exists("Customer", name):
		frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": name,
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}) or "All Customer Groups",
				"territory": frappe.db.get_value("Territory", {"is_group": 0}) or "All Territories",
			}
		).insert(ignore_permissions=True)
	return name


def plan(rules=(), mode="Inclusion", **kw):
	p = frappe.get_doc({"doctype": "HMIS Payer Plan", "plan_name": uid("Plan"), "payer": payer(), "mode": mode, "default_coverage_pct": 100, "rules": list(rules), **kw})
	p.insert(ignore_permissions=True)
	return p.name


def policy(patient_name, plan_name):
	d = frappe.get_doc(
		{
			"doctype": "HMIS Patient Policy",
			"patient": patient_name,
			"payer_plan": plan_name,
			"member_number": uid("M"),
			"is_active": 1,
			"valid_from": add_years(nowdate(), -1),
			"valid_till": add_years(nowdate(), 1),
		}
	)
	d.insert(ignore_permissions=True)
	return d.name


def visit(patient_name, practitioner_name=None, dept=None, payer_type="Cash", policy_name=None, company_name=COMPANY, status="Registered"):
	v = frappe.get_doc(
		{
			"doctype": "Patient Visit",
			"patient": patient_name,
			"company": company_name,
			"visit_date": nowdate(),
			"practitioner": practitioner_name,
			"medical_department": dept,
			"payer_type": payer_type,
			"patient_policy": policy_name,
			"status": status,
		}
	)
	v.insert(ignore_permissions=True)
	return v.name


def protect(*doctypes):
	"""Make sure settings protect these doctypes with enforcement on."""
	from hmis.setup.install import seed_settings
	from hmis.utils.context import clear_policy_cache

	seed_settings(only_missing=True)
	s = frappe.get_single("HMIS Settings")
	s.enforce_record_access = 1
	s.allow_same_department = 1
	for row in s.protected_doctypes:
		if row.document_type in doctypes:
			row.enabled = 1
	s.flags.ignore_permissions = True
	s.save()
	clear_policy_cache()


def drug_row(item, qty=None):
	"""Drug Prescription row valid on v14-v17 (v15+ makes dosage_form mandatory)."""
	def first(dt, field, value):
		name = frappe.db.get_value(dt, {})
		if not name:
			name = frappe.get_doc({"doctype": dt, field: value}).insert(ignore_permissions=True).name
		return name

	row = {
		"drug_code": item,
		"drug_name": item,
		"dosage": first("Prescription Dosage", "dosage", "1-0-1"),
		"period": frappe.db.get_value("Prescription Duration", {}),
	}
	if frappe.get_meta("Drug Prescription").has_field("dosage_form"):
		row["dosage_form"] = first("Dosage Form", "dosage_form", "Tablet")
	if qty is not None:
		row["hmis_qty"] = qty
	return row


def appointment_type(name="HMIS Consultation"):
	if not frappe.db.exists("Appointment Type", name):
		frappe.get_doc({"doctype": "Appointment Type", "appointment_type": name, "default_duration": 15}).insert(ignore_permissions=True)
	return name
