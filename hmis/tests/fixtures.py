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
		from erpnext.setup.utils import before_tests as erpnext_before_tests  # v14 / v15

		erpnext_before_tests()
	except Exception:
		frappe.db.rollback()
	if not frappe.db.get_single_value("System Settings", "setup_complete"):
		complete_setup_wizard()  # v16+: ERPNext no longer ships before_tests
	ensure_selling_defaults()
	if frappe.get_meta("Stock Settings").has_field("enable_serial_and_batch_no_for_item"):
		frappe.db.set_single_value("Stock Settings", "enable_serial_and_batch_no_for_item", 1)  # v16
	from hmis.setup.install import after_install

	after_install()
	frappe.db.commit()


def complete_setup_wizard():
	from frappe.desk.page.setup_wizard.setup_wizard import setup_complete
	from frappe.utils import now_datetime

	year = now_datetime().year
	setup_complete(
		{
			"currency": "USD",
			"full_name": "Test User",
			"company_name": "Wind Power LLC",
			"timezone": "America/New_York",
			"company_abbr": "WP",
			"industry": "Healthcare",
			"country": "United States",
			"fy_start_date": f"{year}-01-01",
			"fy_end_date": f"{year}-12-31",
			"language": "english",
			"company_tagline": "Testing",
			"email": "test@erpnext.com",
			"password": "test",
			"chart_of_accounts": "Standard",
		}
	)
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
	if e.meta.has_field("appointment_type") and not e.get("appointment_type"):
		e.appointment_type = appointment_type()  # mandatory on Healthcare v16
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


# --------------------------------------------------------------------------- HRMS / ERPNext helpers
def holiday_list(company=COMPANY, holidays=()):
	from frappe.utils import add_years, getdate

	name = f"HMIS HL {company}"[:140]
	if not frappe.db.exists("Holiday List", name):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": add_years(nowdate(), -1),
				"to_date": add_years(nowdate(), 1),
				"holidays": [{"holiday_date": d, "description": "Holiday"} for d in holidays],
			}
		).insert(ignore_permissions=True)
	else:
		hl = frappe.get_doc("Holiday List", name)
		have = {getdate(h.holiday_date) for h in hl.holidays}
		for d in holidays:
			if getdate(d) not in have:
				hl.append("holidays", {"holiday_date": d, "description": "Holiday"})
		hl.save(ignore_permissions=True)
	if frappe.get_meta("Company").has_field("default_holiday_list"):
		frappe.db.set_value("Company", company, "default_holiday_list", name)
	if frappe.db.exists("DocType", "Holiday List Assignment") and not frappe.db.exists(
		"Holiday List Assignment", {"assigned_to": company, "holiday_list": name, "docstatus": 1}
	):
		hla = frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Company",
				"assigned_to": company,
				"holiday_list": name,
				"from_date": add_years(nowdate(), -1),
			}
		)
		hla.insert(ignore_permissions=True)
		hla.submit()  # HRMS v16 replaces Employee/Company holiday list fields with assignments
	return name


def employee(user_id=None, staff_type="Doctor", dept=None, company=COMPANY, credentials=()):
	e = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": uid("Emp"),
			"gender": gender("Male"),
			"date_of_birth": "1985-01-01",
			"date_of_joining": "2020-01-01",
			"company": company,
			"status": "Active",
			"user_id": user_id,
			"holiday_list": holiday_list(company) if frappe.get_meta("Employee").has_field("holiday_list") else None,
			"hmis_staff_type": staff_type,
			"hmis_medical_department": dept,
			"hmis_credentials": list(credentials),
		}
	)
	e.insert(ignore_permissions=True)
	return e


def link_practitioner(practitioner_name, employee_name):
	frappe.db.set_value("Healthcare Practitioner", practitioner_name, "employee", employee_name)
	frappe.get_doc("Employee", employee_name).save(ignore_permissions=True)  # triggers sync


def shift(employee_name, start="08:00:00", end="16:00:00", company=COMPANY, start_date=None):
	st_name = f"HMIS {start[:5]}-{end[:5]}"
	if not frappe.db.exists("Shift Type", st_name):
		st = frappe.new_doc("Shift Type")
		st.name = st_name
		st.update({"start_time": start, "end_time": end})
		for f in ("begin_check_in_before_shift_start_time", "allow_check_out_after_shift_end_time"):
			if st.meta.has_field(f):
				st.set(f, 0)
		st.flags.name_set = True
		st.insert(ignore_permissions=True, set_name=st_name)
	sa = frappe.get_doc({"doctype": "Shift Assignment", "employee": employee_name, "shift_type": st_name, "company": company, "start_date": start_date or nowdate(), "status": "Active"})
	sa.insert(ignore_permissions=True)
	sa.submit()
	return sa.name


def lwp_leave_type():
	if not frappe.db.exists("Leave Type", "HMIS Unpaid"):
		frappe.get_doc({"doctype": "Leave Type", "leave_type_name": "HMIS Unpaid", "is_lwp": 1, "allow_negative": 1}).insert(ignore_permissions=True)
	return "HMIS Unpaid"


def approved_leave(employee_name, from_date, to_date, company=COMPANY):
	la = frappe.get_doc(
		{
			"doctype": "Leave Application",
			"employee": employee_name,
			"leave_type": lwp_leave_type(),
			"from_date": from_date,
			"to_date": to_date,
			"company": company,
			"status": "Approved",
			"posting_date": nowdate(),
		}
	)
	la.flags.ignore_permissions = True
	la.insert()
	la.submit()
	return la


def warehouse(company=COMPANY):
	return frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "warehouse_name": ("like", "Stores%")}) or frappe.db.get_value(
		"Warehouse", {"company": company, "is_group": 0}
	)


def company_settings(company=COMPANY, **values):
	if frappe.db.exists("HMIS Company Settings", company):
		cs = frappe.get_doc("HMIS Company Settings", company)
	else:
		cs = frappe.get_doc({"doctype": "HMIS Company Settings", "company": company})
	cs.update(values)
	cs.save(ignore_permissions=True) if not cs.is_new() else cs.insert(ignore_permissions=True)
	return cs


def receive(item_code, qty, wh, rate=100, batch_no=None, company=COMPANY):
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Receipt"
	se.purpose = "Material Receipt"
	se.company = company
	row = {"item_code": item_code, "qty": qty, "t_warehouse": wh, "basic_rate": rate, "conversion_factor": 1, "uom": frappe.db.get_value("Item", item_code, "stock_uom")}
	if batch_no:
		row["batch_no"] = batch_no
		if frappe.get_meta("Stock Entry Detail").has_field("use_serial_batch_fields"):
			row["use_serial_batch_fields"] = 1
	se.append("items", row)
	se.insert(ignore_permissions=True)
	se.submit()
	return se.name


def batch(item_code, expiry, name=None):
	name = name or uid("BT")
	frappe.get_doc({"doctype": "Batch", "batch_id": name, "item": item_code, "expiry_date": expiry}).insert(ignore_permissions=True)
	return name


def settings_set(**values):
	s = frappe.get_single("HMIS Settings")
	s.update(values)
	s.flags.ignore_permissions = True
	s.save()
	from hmis.utils.context import clear_policy_cache

	clear_policy_cache()
