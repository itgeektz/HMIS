"""Demo data for a test site (e.g. hmis.local). Not for live sites.

	bench --site hmis.local execute hmis.demo.load              # set-up + today's activity
	bench --site hmis.local execute hmis.demo.load --kwargs "{'activity': 0}"   # set-up only
	bench --site hmis.local execute hmis.demo.today             # add today's activity again (next day)

Safe to run again: set-up records are matched by name and updated, never duplicated; today's
activity (OPD queue, lab samples, ER board, admissions) is added once per day.
Every demo user has the password DEMO_PASSWORD and an e-mail ending in @demo.hmis.
"""

import traceback

import frappe
from frappe.utils import getdate, now_datetime, nowdate

DEMO_PASSWORD = "Demo@2026"
DOMAIN = "demo.hmis"
TAG = "[demo]"

DEPARTMENTS = ["General OPD", "Internal Medicine", "Paediatrics", "Obstetrics and Gynaecology", "General Surgery", "Emergency Medicine",
	"Anaesthesia", "Laboratory", "Radiology"]

# (first, last, department, consultation fee, gender)
DOCTORS = [
	("Wanjiku", "Mwangi", "General OPD", 1500, "Female"),
	("Otieno", "Odhiambo", "Internal Medicine", 3000, "Male"),
	("Amina", "Hassan", "Paediatrics", 2500, "Female"),
	("Baraka", "Kiprotich", "Obstetrics and Gynaecology", 3500, "Male"),
	("Juma", "Mohamed", "General Surgery", 4000, "Male"),
	("Grace", "Achieng", "Emergency Medicine", 2000, "Female"),
	("Peter", "Njoroge", "Anaesthesia", 3000, "Male"),
]
# (first, last, roles, staff type)
STAFF = [
	("Mercy", "Wambui", ["HMIS Nurse"], "Nurse"),
	("Faith", "Chebet", ["HMIS Nurse"], "Nurse"),
	("Halima", "Abdi", ["HMIS Nurse"], "Nurse"),
	("Kevin", "Mutua", ["HMIS Lab Technologist", "HMIS Lab Reception"], "Laboratory"),
	("Lucy", "Nyambura", ["HMIS Pathologist", "HMIS Lab Technologist"], "Laboratory"),
	("Brian", "Ouma", ["HMIS Front Desk"], "Front Desk"),
	("Esther", "Akinyi", ["HMIS Billing"], "Other"),
	("Samuel", "Kariuki", ["HMIS Medical Superintendent", "HMIS Administrator"], "Doctor"),
]
# (first, last, sex, dob, mobile)
PATIENTS = [
	("John", "Kamau", "Male", "1978-03-14", "+254712000101"), ("Mary", "Wanjiru", "Female", "1985-07-22", "+254712000102"),
	("Ali", "Omar", "Male", "1992-11-02", "+254712000103"), ("Fatuma", "Said", "Female", "1969-01-30", "+254712000104"),
	("Daniel", "Kipchoge", "Male", "2015-05-18", "+254712000105"), ("Agnes", "Atieno", "Female", "1998-09-09", "+254712000106"),
	("Joseph", "Mutiso", "Male", "1955-12-01", "+254712000107"), ("Rose", "Njeri", "Female", "1990-04-27", "+254712000108"),
	("Hassan", "Abdullahi", "Male", "1983-08-15", "+254712000109"), ("Esther", "Wairimu", "Female", "2019-02-11", "+254712000110"),
	("Paul", "Onyango", "Male", "1974-06-06", "+254712000111"), ("Zawadi", "Mwakio", "Female", "2001-10-19", "+254712000112"),
	("George", "Macharia", "Male", "1965-03-03", "+254712000113"), ("Neema", "Mollel", "Female", "1994-12-24", "+254712000114"),
	("Isaac", "Langat", "Male", "1988-01-08", "+254712000115"), ("Halima", "Juma", "Female", "1979-05-05", "+254712000116"),
	("Victor", "Wekesa", "Male", "2010-07-31", "+254712000117"), ("Catherine", "Moraa", "Female", "1996-03-17", "+254712000118"),
	("Moses", "Kiplagat", "Male", "1950-09-25", "+254712000119"), ("Salma", "Ali", "Female", "1987-11-11", "+254712000120"),
]
# lab: code, name, specimen, container, rate, uom, normal range, outsourced
LAB_TESTS = [
	("CBC", "Complete Blood Count", "Whole Blood", "EDTA", 1200, "g/dL", "12-16", 0),
	("HB", "Haemoglobin", "Whole Blood", "EDTA", 400, "g/dL", "12-16", 0),
	("HBA1C", "HbA1c", "Whole Blood", "EDTA", 2500, "%", "4-5.6", 0),
	("MPS", "Malaria Parasites (BS for MPS)", "Whole Blood", "EDTA", 300, "", "Not seen", 0),
	("RBS", "Random Blood Sugar", "Whole Blood", "Fluoride", 300, "mmol/L", "3.9-7.8", 0),
	("UREA", "Urea", "Serum", "SST", 800, "mmol/L", "2.5-7.1", 0),
	("CREAT", "Creatinine", "Serum", "SST", 800, "umol/L", "60-110", 0),
	("ALT", "ALT (SGPT)", "Serum", "SST", 700, "U/L", "7-56", 0),
	("WIDAL", "Widal Test", "Serum", "Plain", 600, "", "< 1:80", 0),
	("URINE", "Urinalysis", "Urine", "Urine Container", 500, "", "Normal", 0),
	("VITD", "Vitamin D (25-OH)", "Serum", "SST", 4500, "ng/mL", "30-100", 1),
]
# drugs and consumables: code, name, rate, cost, opening qty, uom
DRUGS = [
	("PCM500", "Paracetamol 500mg Tablet", 10, 2, 5000, "Nos"), ("AMOX500", "Amoxicillin 500mg Capsule", 25, 8, 3000, "Nos"),
	("CEF1G", "Ceftriaxone 1g Injection", 450, 150, 400, "Nos"), ("NS500", "Normal Saline 0.9% 500ml", 250, 90, 500, "Nos"),
	("RL500", "Ringer's Lactate 500ml", 280, 100, 300, "Nos"), ("MET500", "Metformin 500mg Tablet", 15, 4, 3000, "Nos"),
	("ORS", "ORS Sachet", 50, 15, 1000, "Nos"), ("AL20", "Artemether/Lumefantrine 20/120 Tablet", 60, 20, 2000, "Nos"),
	("IVSET", "IV Giving Set", 150, 50, 500, "Nos"), ("CANN20", "IV Cannula 20G", 120, 40, 500, "Nos"),
	("GLOVE", "Examination Gloves (pair)", 30, 10, 5000, "Nos"),
]
# services: code, name, rate
SERVICES = [
	("ER-FEE", "Emergency Attendance Fee", 2000), ("ER-OBS", "Emergency Observation (per 6 h)", 1500),
	("BED-GEN", "General Ward Bed Day", 3000), ("BED-MAT", "Maternity Ward Bed Day", 3500), ("BED-ICU", "ICU Bed Day", 20000),
	("NURS-DAY", "Nursing Care per Day", 1000), ("ADM-KIT", "Admission Kit", 500), ("XR-CHEST", "Chest X-Ray", 2500),
	("US-ABD", "Abdominal Ultrasound", 3500), ("DRESS", "Wound Dressing", 800), ("SUTURE", "Suturing (minor)", 2500),
]
WARDS = [  # name, unit type, beds, charge item, station
	("General Ward A", "General Ward", 6, "BED-GEN", "Station Ward A"),
	("Maternity Ward", "Maternity", 4, "BED-MAT", "Station Maternity"),
	("ICU", "ICU", 2, "BED-ICU", "Station ICU"),
]
ER_GROUP, ER_BAYS = "Emergency Department", 4
OPD_POINT = "OPD Reception"


# ============================================================================= entry points


def load(company=None, activity=1):
	"""Set up (or refresh) demo masters, then add today's activity once."""
	frappe.only_for(("System Manager", "Administrator"))
	ctx = _context(company)
	results = []
	for title, fn in (("Settings", _settings), ("Departments", _departments), ("Items and prices", _items), ("Opening stock", _stock),
		("Users and doctors", _people), ("Service units, wards, ER bays", _units), ("OPD set-up", _opd_setup), ("Money and approvals", _finance_setup), ("Laboratory", _lab), ("Patients", _patients)):
		results.append(_run(title, fn, ctx))
	if int(activity):
		results.append(_run("Today's activity", _activity, ctx))
	return _report(ctx, results)


def today(company=None, force=0):
	"""Add today's activity (OPD queue, lab samples, ER board, admissions)."""
	frappe.only_for(("System Manager", "Administrator"))
	ctx = _context(company)
	ctx.force = int(force)
	return _report(ctx, [_run("Today's activity", _activity, ctx)])


# ============================================================================= helpers


def _context(company):
	if not frappe.db.get_single_value("System Settings", "setup_complete"):
		frappe.throw("Finish the setup wizard on this site first (open the site in the browser and log in as Administrator).")
	company = company or frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
	if not company:
		frappe.throw("No company on this site")
	abbr = frappe.db.get_value("Company", company, "abbr")
	return frappe._dict(company=company, abbr=abbr, currency=frappe.db.get_value("Company", company, "default_currency"), force=0, notes=[])


def _run(title, fn, ctx):
	frappe.db.savepoint("hmis_demo")
	try:
		out = fn(ctx)
		frappe.db.commit()
		print(f"  ok   {title}{': ' + out if out else ''}")
		return (title, "ok", out or "")
	except Exception as e:
		frappe.db.rollback(save_point="hmis_demo")
		print(f"  FAIL {title}: {e}")
		frappe.log_error(traceback.format_exc(), f"HMIS demo: {title}")
		return (title, "failed", str(e))


def _report(ctx, results):
	failed = [r for r in results if r[1] != "ok"]
	print(f"\nCompany {ctx.company}. Demo users log in as <first.last>@{DOMAIN} with password {DEMO_PASSWORD}.")
	for n in ctx.notes:
		print("  - " + n)
	if failed:
		print("Some steps failed; details are in Error Log (titles start with 'HMIS demo'). Fix and run again.")
	return {"company": ctx.company, "steps": results}


def _upsert(doctype, name, values, key=None):
	"""Create or update one record found by name (or by a filter dict in key)."""
	existing = frappe.db.get_value(doctype, key) if key else (name if name and frappe.db.exists(doctype, name) else None)
	if existing:
		doc = frappe.get_doc(doctype, existing)
		doc.update({k: v for k, v in values.items() if not isinstance(v, list)})
		doc.flags.ignore_permissions = True
		doc.save()
		return doc
	doc = frappe.get_doc(dict({"doctype": doctype}, **values))
	doc.insert(ignore_permissions=True)
	return doc


def _set_single(doctype, **values):
	doc = frappe.get_single(doctype)
	doc.update(values)
	doc.flags.ignore_permissions = True
	doc.save()


def _group(doctype, name, parent_field):
	if not frappe.db.exists(doctype, name):
		root = frappe.db.get_value(doctype, {"is_group": 1, parent_field: ("is", "not set")})
		frappe.get_doc({"doctype": doctype, doctype.lower().replace(" ", "_") + "_name": name, parent_field: root, "is_group": 0}).insert(ignore_permissions=True)
	return name


def _price(item, rate):
	pl = frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling"
	name = frappe.db.get_value("Item Price", {"item_code": item, "price_list": pl})
	if name:
		frappe.db.set_value("Item Price", name, "price_list_rate", rate)
	else:
		frappe.get_doc({"doctype": "Item Price", "item_code": item, "price_list": pl, "price_list_rate": rate}).insert(ignore_permissions=True)


def _item(code, name, group, stock, rate, uom="Nos", cost=None):
	_upsert("Item", code, {"item_code": code, "item_name": name, "item_group": group, "stock_uom": uom, "is_stock_item": stock, "include_item_in_manufacturing": 0,
		"valuation_rate": cost or 0, "description": name})
	_price(code, rate)
	return code


def _warehouse(ctx, label):
	name = f"{label} - {ctx.abbr}"
	if not frappe.db.exists("Warehouse", name):
		parent = frappe.db.get_value("Warehouse", {"company": ctx.company, "is_group": 1}, "name")
		frappe.get_doc({"doctype": "Warehouse", "warehouse_name": label, "company": ctx.company, "parent_warehouse": parent}).insert(ignore_permissions=True)
	return name


def _role(r):
	if not frappe.db.exists("Role", r):
		frappe.get_doc({"doctype": "Role", "role_name": r, "desk_access": 1}).insert(ignore_permissions=True)
	return r


def _user(first, last, roles):
	email = f"{first.lower()}.{last.lower()}@{DOMAIN}"
	if frappe.db.exists("User", email):
		u = frappe.get_doc("User", email)
	else:
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": first, "last_name": last, "send_welcome_email": 0, "user_type": "System User"})
	have = {r.role for r in u.roles}
	for r in roles:
		if r not in have:
			u.append("roles", {"role": _role(r)})
	u.new_password = DEMO_PASSWORD
	u.flags.ignore_permissions = True
	u.flags.ignore_password_policy = True
	u.save() if not u.is_new() else u.insert()
	return email


def _staff(ctx, user, staff_type, depts, practitioner=None):
	_upsert("HMIS Clinical Staff", user, {"user": user, "staff_type": staff_type, "practitioner": practitioner, "enabled": 1,
		"companies": [{"company": ctx.company}], "departments": [{"medical_department": d} for d in depts]})


def _patient(first, last):
	return frappe.db.get_value("Patient", {"first_name": first, "last_name": last, "email": f"{first.lower()}.{last.lower()}@patients.{DOMAIN}"})


def _doctor(dept):
	return frappe.db.get_value("Healthcare Practitioner", {"department": dept, "user_id": ("like", f"%@{DOMAIN}")})


# ============================================================================= set-up steps


def _settings(ctx):
	from hmis.tests.fixtures import ensure_selling_defaults

	ensure_selling_defaults()  # patients become customers: group and territory must be leaf nodes
	frappe.db.set_value("Company", ctx.company, "hmis_lab_branch_code", frappe.db.get_value("Company", ctx.company, "hmis_lab_branch_code") or ctx.abbr[:4].upper())
	_set_single("HMIS IP Settings", communication_dry_run=1)  # no real SMS or e-mail from the demo
	return "selling defaults, lab branch code, messages in dry-run"


def _departments(ctx):
	for d in DEPARTMENTS:
		_upsert("Medical Department", d, {"department": d})
	return f"{len(DEPARTMENTS)} departments"


def _items(ctx):
	services = _group("Item Group", "Hospital Services", "parent_item_group")
	drugs = _group("Item Group", "Drugs and Consumables", "parent_item_group")
	for code, name, rate in SERVICES:
		_item(code, name, services, 0, rate)
	for code, name, rate, cost, _qty, uom in DRUGS:
		_item(code, name, drugs, 1, rate, uom, cost)
	for d in DOCTORS:
		_item(f"CONS-{d[2][:12].upper().replace(' ', '')}", f"Consultation - {d[2]}", services, 0, d[3])
	return f"{len(SERVICES)} services, {len(DRUGS)} drugs/consumables, consultation items, selling prices"


def _stock(ctx):
	wh = _warehouse(ctx, "Main Pharmacy")
	_warehouse(ctx, "Ward Stock")
	rows = []
	for code, _n, _r, cost, qty, _u in DRUGS:
		have = frappe.db.get_value("Bin", {"item_code": code, "warehouse": wh}, "actual_qty") or 0
		if have < qty / 5:
			rows.append({"item_code": code, "qty": qty - have, "t_warehouse": wh, "basic_rate": cost, "allow_zero_valuation_rate": 0})
	if not rows:
		return "stock already present"
	se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": ctx.company, "items": rows,
		"remarks": f"{TAG} opening stock"})
	se.insert(ignore_permissions=True)
	se.submit()
	return f"{len(rows)} items received into {wh} ({se.name})"


def _people(ctx):
	for first, last, dept, fee, g in DOCTORS:
		email = _user(first, last, ["Physician"])
		item = f"CONS-{dept[:12].upper().replace(' ', '')}"
		values = {"first_name": first, "last_name": last, "user_id": email, "department": dept, "status": "Active", "gender": g,
			"op_consulting_charge_item": item, "op_consulting_charge": fee, "inpatient_visit_charge_item": item, "inpatient_visit_charge": fee}
		meta = frappe.get_meta("Healthcare Practitioner")
		values = {k: v for k, v in values.items() if meta.has_field(k)}
		doc = _upsert("Healthcare Practitioner", None, values, key={"user_id": email})
		_staff(ctx, email, "Doctor", [dept], doc.name)
	for first, last, roles, kind in STAFF:
		email = _user(first, last, roles)
		_staff(ctx, email, kind, DEPARTMENTS)
	from hmis.utils.context import clear_user_cache

	clear_user_cache()
	return f"{len(DOCTORS)} doctors, {len(STAFF)} staff"


def _unit_type(name, inpatient):
	if not frappe.db.exists("Healthcare Service Unit Type", name):
		frappe.get_doc({"doctype": "Healthcare Service Unit Type", "service_unit_type": name, "inpatient_occupancy": inpatient,
			"allow_appointments": 0 if inpatient else 1, "is_billable": 0}).insert(ignore_permissions=True)
	return name


def _unit(ctx, name, parent, is_group, unit_type=None, inpatient=0):
	full = frappe.db.get_value("Healthcare Service Unit", {"healthcare_service_unit_name": name, "company": ctx.company})
	if full:
		return full
	d = frappe.get_doc({"doctype": "Healthcare Service Unit", "healthcare_service_unit_name": name, "is_group": is_group, "company": ctx.company,
		"parent_healthcare_service_unit": parent, "service_unit_type": unit_type, "inpatient_occupancy": inpatient})
	d.insert(ignore_permissions=True)
	return d.name


def _units(ctx):
	root = frappe.db.get_value("Healthcare Service Unit", {"is_group": 1, "parent_healthcare_service_unit": ("is", "not set"), "company": ctx.company}) \
		or frappe.db.get_value("Healthcare Service Unit", {"is_group": 1, "parent_healthcare_service_unit": ("is", "not set")})
	if not root:
		root = frappe.get_doc({"doctype": "Healthcare Service Unit", "healthcare_service_unit_name": "All Healthcare Service Units", "is_group": 1}).insert(ignore_permissions=True).name
	opd = _unit(ctx, "Outpatient Department", root, 1)
	for i in range(1, 4):
		_unit(ctx, f"OPD Room {i}", opd, 0, _unit_type("Consultation Room", 0))
	ward_wh, pharm_wh = _warehouse(ctx, "Ward Stock"), _warehouse(ctx, "Main Pharmacy")
	nurses = [f"{f.lower()}.{l.lower()}@{DOMAIN}" for f, l, r, _k in STAFF if "HMIS Nurse" in r]
	beds_total = 0
	for ward, utype, n, item, station in WARDS:
		_unit_type(utype, 1)
		g = _unit(ctx, ward, root, 1)
		beds = []
		for i in range(1, n + 1):
			b = _unit(ctx, f"{ward} Bed {i}", g, 0, utype, 1)
			if not frappe.db.get_value("Healthcare Service Unit", b, "hmis_bed_status"):
				frappe.db.set_value("Healthcare Service Unit", b, "hmis_bed_status", "Vacant Clean")
			beds.append(b)
		beds_total += n
		if not frappe.db.exists("HMIS Nursing Station", station):
			frappe.get_doc({"doctype": "HMIS Nursing Station", "station_name": station, "company": ctx.company, "warehouse": ward_wh, "pharmacy_warehouse": pharm_wh,
				"beds": [{"service_unit": b} for b in beds], "nurses": [{"user": u} for u in nurses]}).insert(ignore_permissions=True)
		pol = {"room_type": utype, "company": ctx.company, "room_item": item, "room_rate": frappe.db.get_value("Item Price", {"item_code": item}, "price_list_rate"),
			"enabled": 1}
		if not frappe.db.exists("HMIS Room Charge Policy", utype):
			pol["auto_charges"] = [{"item_code": "ADM-KIT", "charge_mode": "Once per admission", "qty": 1, "rate": 500},
				{"item_code": "NURS-DAY", "charge_mode": "Every day", "qty": 1, "rate": 1000}]
		_upsert("HMIS Room Charge Policy", utype, pol)
	if not frappe.db.exists("HMIS Advance Rule", {"visit_type": "IP", "company": ctx.company, "room_type": ("in", ["", None])}):
		frappe.get_doc({"doctype": "HMIS Advance Rule", "visit_type": "IP", "company": ctx.company, "amount": 20000, "enabled": 1}).insert(ignore_permissions=True)
	er = _unit(ctx, ER_GROUP, root, 1)
	for i in range(1, ER_BAYS + 1):
		_unit(ctx, f"ER Bay {i}", er, 0, _unit_type("ER Bay", 0))
	_unit(ctx, "ER Resuscitation", er, 0, _unit_type("ER Bay", 0))
	_set_single("HMIS ER Settings", triage_scale="SATS", door_to_triage_minutes=10, bay_group=er, observation_max_hours=24, observation_block_hours=6,
		observation_item="ER-OBS", er_fee_item="ER-FEE", invoice_on_disposition=1)
	return f"3 OPD rooms, {beds_total} beds in {len(WARDS)} wards with nursing stations and room charges, {ER_BAYS + 1} ER bays"


def _opd_setup(ctx):
	"""Service point and token queue, appointment types, doctor schedules, pharmacy stores, payment modes, OPD rules."""
	pharm = _warehouse(ctx, "Main Pharmacy")
	cs = {"company": ctx.company, "opd_cash_warehouse": pharm, "opd_insurance_warehouse": pharm, "ipd_warehouse": _warehouse(ctx, "Ward Stock")}
	_upsert("HMIS Company Settings", ctx.company, cs)
	_set_single("HMIS Settings", require_vitals_before_consultation=1, auto_create_dispense=1, opd_consultation_billing="At registration",
		free_follow_up_days=7, auto_close_opd_visits=1, require_icd11_on_submit=0)
	room1 = frappe.db.get_value("Healthcare Service Unit", {"healthcare_service_unit_name": "OPD Room 1", "company": ctx.company})
	sp = _upsert("HMIS Service Point", OPD_POINT, {"service_point_name": OPD_POINT, "company": ctx.company, "medical_department": "General OPD",
		"healthcare_service_unit": room1, "token_prefix": "OP", "enabled": 1, "avg_service_minutes": 12, "active_counters": 2})
	for name, minutes in (("Consultation", 15), ("Follow-up", 10), ("Antenatal Visit", 20)):
		_upsert("Appointment Type", name, {"appointment_type": name, "default_duration": minutes, "allow_booking_for": "Practitioner"})
	rooms = frappe.get_all("Healthcare Service Unit", filters={"healthcare_service_unit_name": ("like", "OPD Room %"), "company": ctx.company}, pluck="name",
		order_by="name")
	days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
	for i, (first, last, dept, _fee, _g) in enumerate(DOCTORS):
		sched = f"Dr {first} {last} - OPD"
		if not frappe.db.exists("Practitioner Schedule", sched):
			frappe.get_doc({"doctype": "Practitioner Schedule", "schedule_name": sched, "time_slots": [
				{"day": d, "from_time": f"{h:02d}:{m:02d}:00", "to_time": f"{h + (m + 15) // 60:02d}:{(m + 15) % 60:02d}:00"}
				for d in days for h in range(8, 17) for m in (0, 15, 30, 45) if not (d == "Saturday" and h >= 13)]}).insert(ignore_permissions=True)
		prac = frappe.get_doc("Healthcare Practitioner", {"user_id": f"{first.lower()}.{last.lower()}@{DOMAIN}"})
		if not any(r.schedule == sched for r in prac.get("practitioner_schedules") or []):
			prac.append("practitioner_schedules", {"schedule": sched, "service_unit": rooms[i % len(rooms)] if rooms else None})
			prac.flags.ignore_permissions = True
			prac.save()
	cash = frappe.db.get_value("Company", ctx.company, "default_cash_account")
	for mop, kind in (("Cash", "Cash"), ("M-Pesa", "Phone"), ("Card", "Bank")):
		if not frappe.db.exists("Mode of Payment", mop):
			frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": mop, "type": kind, "enabled": 1}).insert(ignore_permissions=True)
		m = frappe.get_doc("Mode of Payment", mop)
		if cash and not any(a.company == ctx.company for a in m.accounts):
			m.append("accounts", {"company": ctx.company, "default_account": cash})
			m.flags.ignore_permissions = True
			m.save()
	return f"service point {sp.name} (tokens OP-), 3 appointment types, schedules for {len(DOCTORS)} doctors (Mon-Sat), Cash / M-Pesa / Card, fee at registration, 7-day free follow-up"


def _finance_setup(ctx):
	"""M-Pesa and WhatsApp in dry run, approver rules with WhatsApp polls, auto-approval and escalation."""
	_set_single("HMIS Finance Settings", whatsapp_enabled=1, whatsapp_dry_run=1, wa_send_receipts=1, wa_send_payment_requests=1, mpesa_enabled=1,
		mpesa_dry_run=1, mpesa_environment="Sandbox", mpesa_shortcode="174379", b2c_enabled=1, refund_approval_above=0, return_approval_required=1,
		return_approval_above=5000, return_window_days=30, opd_drug_billing="On prescription", submit_ip_invoices=1, require_open_shift=0)
	billing, ms = f"esther.akinyi@{DOMAIN}", f"samuel.kariuki@{DOMAIN}"
	for u, mobile in ((billing, "+254700100201"), (ms, "+254700100202")):
		if frappe.db.exists("User", u) and not frappe.db.get_value("User", u, "mobile_no"):
			if not frappe.db.exists("User", {"mobile_no": mobile}):
				frappe.db.set_value("User", u, "mobile_no", mobile)
	poll = [{"label": "Approve", "action": "Approve"}, {"label": "Reject", "action": "Reject"},
		{"label": "Approve 50%", "action": "Approve Partial", "percent": 50}, {"label": "Need info", "action": "Need Info"}]
	rules = {  # type: (approvers, auto below, timeout min, on timeout, escalate, poll)
		"Refund": ([billing], 2000, 60, "Escalate", [ms], 1),
		"Return": ([billing], 0, 60, "Escalate", [ms], 1),
		"Discount": ([billing, ms], 500, 120, "Escalate", [ms], 1),
		"Credit Limit": ([ms], 0, 240, "Wait", [], 1),
		"Reversal": ([ms], 0, 0, "Wait", [], 1),
		"Fee Waiver": ([billing], 0, 30, "Reject", [], 1),
		"Write Off": ([ms], 0, 0, "Wait", [], 1),
	}
	for rtype, (appr, auto, tmo, on_t, esc, wa) in rules.items():
		appr = [u for u in appr if frappe.db.exists("User", u)]
		name = frappe.db.get_value("HMIS Approver Rule", {"request_type": rtype, "company": ctx.company, "min_amount": 0})
		vals = {"request_type": rtype, "company": ctx.company, "min_amount": 0, "max_amount": 0, "enabled": 1, "auto_approve_below": auto, "timeout_minutes": tmo,
			"on_timeout": on_t, "whatsapp_poll": wa}
		if name:
			doc = frappe.get_doc("HMIS Approver Rule", name)
			doc.update(vals)
		else:
			doc = frappe.get_doc(dict({"doctype": "HMIS Approver Rule"}, **vals))
		doc.set("approvers", [{"user": u} for u in appr])
		doc.set("escalate_to", [{"user": u} for u in esc if frappe.db.exists("User", u)])
		doc.set("options", poll if rtype != "Reversal" else poll[:2])
		doc.flags.ignore_permissions = True
		doc.save()
	return "M-Pesa STK + B2C and WhatsApp in dry run; 7 approver rules (WhatsApp polls with Approve / Reject / Approve 50% / Need info, auto-approve small refunds, escalation to the medical superintendent)"


def _lab(ctx):
	from hmis.lab.seed import seed

	seed()
	grp = _group("Item Group", "Laboratory", "parent_item_group")
	for code, name, specimen, container, rate, uom, rng, outsourced in LAB_TESTS:
		if uom and not frappe.db.exists("Lab Test UOM", uom):
			frappe.get_doc({"doctype": "Lab Test UOM", "lab_test_uom": uom, "uom_description": uom}).insert(ignore_permissions=True)
		vals = {"hmis_specimen_type": specimen, "hmis_container": container, "hmis_outsourced": outsourced, "hmis_verify_levels": "1", "department": "Laboratory"}
		if frappe.db.exists("Lab Test Template", name):
			frappe.db.set_value("Lab Test Template", name, vals)
			continue
		t = frappe.get_doc(dict({"doctype": "Lab Test Template", "lab_test_name": name, "lab_test_code": code, "lab_test_group": grp,
			"lab_test_template_type": "Single", "is_billable": 1, "lab_test_rate": rate, "lab_test_uom": uom or None,
			"lab_test_normal_range": rng, "lab_test_description": name}, **vals))
		for f, kind in (("hmis_specimen_type", "HMIS Specimen Type"), ("hmis_container", "HMIS Container")):
			if t.meta.get_field(f) and t.meta.get_field(f).fieldtype == "Link" and not frappe.db.exists(t.meta.get_field(f).options, t.get(f)):
				t.set(f, None)
		t.insert(ignore_permissions=True)
	for cp, kind in (("OP Lab Counter", "OP Counter"), ("Ward A Collection", "IPD Ward")):
		if not frappe.db.exists("HMIS Collection Point", cp):
			d = {"doctype": "HMIS Collection Point", "collection_point": cp, "company": ctx.company, "kind": kind, "enabled": 1}
			if kind == "IPD Ward":
				d["nursing_station"] = "Station Ward A"
			frappe.get_doc(d).insert(ignore_permissions=True)
	if not frappe.db.exists("HMIS External Lab", "Lancet Reference Lab"):
		frappe.get_doc({"doctype": "HMIS External Lab", "external_lab": "Lancet Reference Lab"}).insert(ignore_permissions=True)
	_set_single("HMIS Lab Settings", enabled=1, sample_number_mode="Default", lab_test_prefix="LT-", lab_test_date_format="YYMMDD", lab_test_seq_len=5,
		default_verify_levels="1", amend_cosign_role="HMIS Medical Superintendent")
	return f"{len(LAB_TESTS)} tests with specimen and container, 2 collection points, 1 reference lab, HMIS lab workflow on"


def _patients(ctx):
	made = 0
	for first, last, sex, dob, mobile in PATIENTS:
		email = f"{first.lower()}.{last.lower()}@patients.{DOMAIN}"
		if _patient(first, last):
			continue
		frappe.get_doc({"doctype": "Patient", "first_name": first, "last_name": last, "sex": sex, "dob": dob, "mobile": mobile, "email": email,
			"invite_user": 0}).insert(ignore_permissions=True)
		made += 1
	return f"{len(PATIENTS)} patients ({made} new)"


# ============================================================================= today's activity


def _activity(ctx):
	start = nowdate()
	done = frappe.db.exists("HMIS ER Case", {"chief_complaint": ("like", f"%{TAG}%"), "arrived_on": (">=", start)})
	if done and not ctx.force:
		return "already added today (pass force=1 to add more)"
	P = [_patient(f, l) for f, l, *_ in PATIENTS]
	if not all(P):
		frappe.throw("Load the demo patients first: bench --site <site> execute hmis.demo.load")
	parts = [_opd(ctx, P), _lab_today(ctx, P), _er(ctx, P), _ipd(ctx, P), _ipd_money(ctx, P), _opd_return(ctx, P)]
	return "; ".join(p for p in parts if p)


def _opd(ctx, P):
	"""Walk-ins and appointments at every OPD step; one patient goes all the way to a closed visit."""
	from hmis.api import opd
	from hmis.api.visit import book_appointment_with_registration, check_in_appointment, start_encounter

	gp, peds, obs = _doctor("General OPD"), _doctor("Paediatrics"), _doctor("Obstetrics and Gynaecology")

	def busy(pat):
		return frappe.db.exists("Patient Visit", {"patient": pat, "visit_date": nowdate(), "status": ("in", opd.OPEN)})

	if any(busy(P[i]) for i in (0, 1, 5, 11, 3)):
		return "OPD: demo patients already have open visits today"

	def walk_in(pat, doc=gp, fee=1, mop="Cash"):
		return opd.register_walk_in(ctx.company, practitioner=doc, patient=pat, service_point=OPD_POINT, collect_fee=fee, mode_of_payment=mop)["visit"]

	def vitals(pat, visit, temp="36.8", pulse="78", rr="16", sbp="122", dbp="78", spo2=98):
		vs = frappe.get_doc({"doctype": "Vital Signs", "patient": pat, "company": ctx.company, "signs_date": nowdate(), "signs_time": now_datetime().strftime("%H:%M:%S"),
			"temperature": temp, "pulse": pulse, "respiratory_rate": rr, "bp_systolic": sbp, "bp_diastolic": dbp, "hmis_spo2": spo2, "height": 1.65, "weight": 68,
			"hmis_visit": visit})
		vs.insert(ignore_permissions=True)
		vs.submit()

	steps = []
	walk_in(P[0])  # paid, awaiting vitals
	steps.append("John Kamau awaiting vitals")
	v = walk_in(P[1], mop="M-Pesa")
	vitals(P[1], v)
	steps.append("Mary Wanjiru ready for the doctor")
	v = walk_in(P[5])
	vitals(P[5], v, temp="37.4")
	start_encounter(v)
	steps.append("Agnes Atieno with the doctor")
	walk_in(P[11], fee=0)  # fee still to collect
	steps.append("Zawadi Mwakio registered, fee to collect")

	# appointments: one booked for later today, one checked in, one tomorrow
	t = now_datetime()
	for i in (4, 8, 13):
		if busy(P[i]):
			frappe.db.set_value("Patient Visit", busy(P[i]), "status", "Cancelled")
	book_appointment_with_registration(P[4], peds, nowdate(), f"{min(t.hour + 2, 16):02d}:00:00", ctx.company, appointment_type="Consultation")
	a = book_appointment_with_registration(P[8], gp, nowdate(), f"{max(min(t.hour, 16), 8):02d}:30:00", ctx.company, appointment_type="Follow-up")
	check_in_appointment(a["appointment"], OPD_POINT)
	book_appointment_with_registration(P[13], obs, frappe.utils.add_days(nowdate(), 1), "10:00:00", ctx.company, appointment_type="Antenatal Visit")
	steps.append("3 appointments (later today, checked in, tomorrow)")

	steps.append(_opd_full_journey(ctx, P[3], gp))
	return "OPD: " + "; ".join(steps)


def _opd_full_journey(ctx, pat, doc):
	"""Fatuma Said: walk-in → fee paid → vitals → consultation (malaria) → bill paid by M-Pesa → lab result released
	→ drugs dispensed → visit closed."""
	from hmis.api import opd
	from hmis.api.visit import start_encounter
	from hmis.lab import tests as LT
	from hmis.lab.collection import collect, dispatch, generate
	from hmis.lab.reception import receive
	from hmis.tests.fixtures import drug_row

	v = opd.register_walk_in(ctx.company, practitioner=doc, patient=pat, service_point=OPD_POINT, collect_fee=1, mode_of_payment="Cash")["visit"]
	vs = frappe.get_doc({"doctype": "Vital Signs", "patient": pat, "company": ctx.company, "signs_date": nowdate(), "signs_time": now_datetime().strftime("%H:%M:%S"),
		"temperature": "38.9", "pulse": "108", "respiratory_rate": "21", "bp_systolic": "112", "bp_diastolic": "70", "hmis_spo2": 96, "hmis_visit": v})
	vs.insert(ignore_permissions=True)
	vs.submit()
	enc = frappe.get_doc("Patient Encounter", start_encounter(v))
	enc.append("hmis_icd11_diagnoses", {"icd11_code": "1F4Z", "diagnosis_title": "Malaria, unspecified"})
	for code in ("MPS", "CBC"):
		tmpl = frappe.db.get_value("Lab Test Template", {"lab_test_code": code})
		if tmpl:
			enc.append("lab_test_prescription", {"lab_test_code": tmpl})
	for item, qty in (("AL20", 24), ("PCM500", 18)):
		row = drug_row(item, qty=qty)
		row["drug_name"] = frappe.db.get_value("Item", item, "item_name")
		enc.append("drug_prescription", row)
	enc.flags.hmis_skip_checks = True
	enc.save(ignore_permissions=True)
	enc.submit()
	bills = opd.bill_visit(v)
	opd.collect_payment(bills["patient_invoice"], "M-Pesa", reference_no="SJK4T7Q2LM")
	reqs = frappe.get_all("HMIS Lab Request", filters={"bill": bills["patient_invoice"]}, pluck="name")
	samples = generate(reqs, "OP Lab Counter")
	collect(samples)
	dispatch(reqs, 0)
	for smp in samples:
		receive(smp)
	tests = [frappe.db.get_value("HMIS Lab Request", r, "lab_test") for r in reqs]
	tests = [x for x in tests if x]
	LT.load(tests, "")
	results = {"MPS": "Seen: P. falciparum ++", "CBC": "11.2"}
	for lt in tests:
		doc_lt = frappe.get_doc("Lab Test", lt)
		code = frappe.db.get_value("Lab Test Template", doc_lt.template, "lab_test_code")
		for row in doc_lt.get("normal_test_items") or []:
			row.result_value = results.get(code, "Normal")
		doc_lt.save(ignore_permissions=True)
	LT.verify(tests)
	LT.release(tests)
	d = frappe.db.get_value("HMIS Dispense", {"encounter": enc.name, "docstatus": 0})
	if d:
		frappe.get_doc("HMIS Dispense", d).submit()
	opd.complete_visit(v, note="Malaria treated: AL for 3 days; review if fever persists")
	return f"Fatuma Said walked through to a closed visit ({v}: bill paid by M-Pesa, {len(tests)} lab results released, drugs dispensed)"


def _lab_today(ctx, P):
	from hmis.lab.collection import collect, generate
	from hmis.lab.requests import _make

	def t(code):
		return frappe.db.get_value("Lab Test Template", {"lab_test_code": code}) or frappe.db.get_value("Lab Test Template", {"name": code})

	orders = [(P[0], ["CBC", "MPS", "UREA", "CREAT"]), (P[19], ["CBC", "WIDAL", "VITD"]), (P[8], ["RBS", "HBA1C", "URINE"])]
	reqs_all = []
	for pat, codes in orders:
		reqs = [_make(t(c), pat, ctx.company, order_doctype="Patient", order_name=pat) for c in codes if t(c)]
		reqs_all.append(reqs)
	samples = generate(reqs_all[0], "OP Lab Counter")
	collect(samples)
	return f"lab orders for 3 patients ({sum(len(r) for r in reqs_all)} tests), {len(samples)} samples collected for one"


def _er(ctx, P):
	from hmis.er import case as C

	doc = _doctor("Emergency Medicine")
	bays = frappe.get_all("Healthcare Service Unit", filters={"parent_healthcare_service_unit": frappe.db.get_value("HMIS ER Settings", None, "bay_group")},
		pluck="name", order_by="name")
	from hmis.engine.er import OPEN as ER_OPEN

	bays = [b for b in bays if not frappe.db.exists("HMIS ER Case", {"bay": b, "status": ("in", ER_OPEN)})]

	def arrive(pat=None, level=None, complaint="", mode="Walk-in", minutes_ago=0, **kw):
		reg = {"doctype": "HMIS Emergency Registration", "company": ctx.company, "arrival_mode": mode, "chief_complaint": f"{complaint} {TAG}",
			"triage_level": level}
		if pat:
			reg.update({"patient": pat, "sex": frappe.db.get_value("Patient", pat, "sex")})
		else:
			reg.update({"unknown_patient": 1, "sex": "Male", "approx_age": 35})
		reg.update(kw)
		r = frappe.get_doc(reg).insert(ignore_permissions=True)
		name = frappe.db.get_value("HMIS ER Case", {"registration": r.name})
		if minutes_ago:
			t0 = frappe.utils.add_to_date(now_datetime(), minutes=-minutes_ago)
			frappe.db.set_value("HMIS ER Case", name, "arrived_on", t0)
			if level:
				frappe.db.set_value("HMIS ER Case", name, "triaged_on", frappe.utils.add_to_date(t0, minutes=4))
		return name

	red = arrive(P[6], "Red - Immediate", "Chest pain, sweating, BP 80/50", "Ambulance", 25)
	C.assign(red, bays[0] if bays else None, doc)
	C.start_treatment(red, doc)
	C.add_charge(red, "NS500", 2)
	C.add_charge(red, "IVSET", 1)
	orange = arrive(P[12], None, "Shortness of breath, known asthmatic", minutes_ago=18)
	C.triage(orange, mobility="With help", rr=28, hr=118, sbp=105, temp=37.2, avpu="Alert", spo2=89)
	C.assign(orange, bays[1] if len(bays) > 1 else None, doc)
	arrive(P[9], None, "Fever and vomiting since morning (child)", minutes_ago=14)  # waiting triage, over 10 min: flagged
	unknown = arrive(None, None, "Road traffic accident, laceration left arm", "Police", 6, medico_legal=1, police_ob_number="OB/45/12/2026")
	C.triage(unknown, mobility="Walking", rr=18, hr=96, sbp=130, temp=36.8, avpu="Alert", trauma=1)
	obs = arrive(P[14], "Yellow - Urgent", "Abdominal pain, vomiting", minutes_ago=200)
	C.start_treatment(obs, doc)
	C.add_charge(obs, "CEF1G", 1)
	C.start_observation(obs)
	home = arrive(P[16], "Green - Standard", "Cut finger while cooking", minutes_ago=90)
	C.start_treatment(home, doc)
	C.add_charge(home, "SUTURE", 1)
	C.add_charge(home, "DRESS", 1)
	res = C.dispose(home, "Discharged", note="Sutured, review in 7 days")
	return f"6 ER cases on the board (Red, Orange, waiting triage, medico-legal unknown, observation) and one discharged to draft invoice {res.get('invoice')}"


def _ipd(ctx, P):
	from hmis.ip import admission as A

	made = []
	plan = [(P[2], "General Ward A", "Internal Medicine", "Severe malaria"), (P[18], "General Ward A", "Internal Medicine", "Community-acquired pneumonia"),
		(P[7], "Maternity Ward", "Obstetrics and Gynaecology", "Labour, 38 weeks")]
	for pat, ward, dept, reason in plan:
		if A.active_admission(pat):
			continue
		bed = frappe.db.get_value("Healthcare Service Unit", {"parent_healthcare_service_unit": frappe.db.get_value("Healthcare Service Unit",
			{"healthcare_service_unit_name": ward, "company": ctx.company}), "hmis_bed_status": "Vacant Clean"}, "name", order_by="name")
		if not bed:
			ctx.notes.append(f"No free bed in {ward}; discharge someone to admit more")
			continue
		doc = _doctor(dept)
		adm = A.request_admission(pat, reason, company=ctx.company, admitting_practitioner=doc, consultant=doc, medical_department=dept)
		A.reserve_bed(adm, bed)
		A.receive_at_ward(adm, scan=pat)
		made.append(adm)
	return f"{len(made)} patients admitted" if made else "admitted patients already in bed"


def _ipd_money(ctx, P):
	"""Catherine Moraa: admitted, deposit by M-Pesa, a day of charges, discharged, final bill with the deposit applied,
	the unused deposit refunded by cheque, gate pass."""
	from hmis.ip import admission as A
	from hmis.ip import billing as BL
	from hmis.ip import discharge as D

	pat = P[17]
	if A.active_admission(pat):
		return "inpatient billing journey already done"
	ward = frappe.db.get_value("Healthcare Service Unit", {"healthcare_service_unit_name": "General Ward A", "company": ctx.company})
	bed = frappe.db.get_value("Healthcare Service Unit", {"parent_healthcare_service_unit": ward, "hmis_bed_status": "Vacant Clean"}, "name", order_by="name")
	if not bed:
		return "no free bed for the billing journey"
	doc = _doctor("Internal Medicine")
	adm = A.request_admission(pat, "Acute gastroenteritis with dehydration", company=ctx.company, admitting_practitioner=doc, consultant=doc,
		medical_department="Internal Medicine")
	A.reserve_bed(adm, bed)
	A.receive_at_ward(adm, scan=pat)
	from hmis.finance import mpesa

	mpesa.request_payment(pat, 20000, "Deposit", phone=frappe.db.get_value("Patient", pat, "mobile"), company=ctx.company, admission=adm)
	a = frappe.get_doc("HMIS Admission", adm)
	for item, qty in (("CEF1G", 3), ("NS500", 4), ("IVSET", 1), ("CANN20", 1), ("XR-CHEST", 1)):
		BL.post_charge(a, item, qty, None, "Order", gated=False)
	st = D.initiate(adm)
	ds = frappe.get_doc("HMIS Discharge Summary", st["summary"])
	for sec in ds.sections:
		sec.content = sec.content or f"<p>{sec.title}: recovered, tolerating oral fluids.</p>"
	ds.save(ignore_permissions=True)
	D.sign_summary(ds.name)
	for c in st["clearances"]:
		if frappe.db.get_value("HMIS Discharge Clearance", c.name, "status") == "Pending":
			D.clear(c.name, "Cleared", waive=0 if c.mandatory else 1)
	D.lock_bill(adm)
	a.reload()
	refund = BL.raise_refund(adm, reason="Deposit more than the final bill", payout_method="Cheque", cheque_no="004512", cheque_date=nowdate())
	step = f"refund {refund['refund']} {refund['status']}"
	if refund.get("approval") and refund["status"] == "Awaiting Approval":
		from hmis.finance import approvals

		appr = (frappe.db.get_value("HMIS Approval Request", refund["approval"], "approvers") or "").split("\n")[0]
		if appr:
			approvals.decide_option(refund["approval"], 0, appr, "WhatsApp")  # as if the approver tapped Approve
			step = f"refund {refund['refund']} approved on WhatsApp and paid by cheque 004512"
	if not BL.refund_pending(adm):
		D.scan_gate_pass(D.issue_gate_pass(adm, 1))
	return (f"Catherine Moraa: M-Pesa deposit 20,000, final bill {a.patient_invoice} "
		f"({frappe.format_value(frappe.db.get_value('Sales Invoice', a.patient_invoice, 'grand_total'), {'fieldtype': 'Currency'})}) paid from the deposit, {step}, discharged")


def _opd_return(ctx, P):
	"""Fatuma Said brings back 6 paracetamol tablets: partial return, stock back to the pharmacy, cash refunded."""
	pat = P[3]
	found = frappe.db.sql("""select si.name from `tabSales Invoice` si join `tabSales Invoice Item` i on i.parent=si.name
		where si.hmis_patient=%s and si.docstatus=1 and si.is_return=0 and si.outstanding_amount<=0 and i.item_code='PCM500'
		order by si.creation desc limit 1""", pat)
	if not found:
		return None
	inv = found[0][0]
	row = frappe.db.get_value("Sales Invoice Item", {"parent": inv, "item_code": "PCM500"}, ["name", "qty"], as_dict=True)
	if not row or frappe.db.exists("HMIS Return", {"sales_invoice": inv, "docstatus": 1}):
		return None
	ret = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": inv, "reason": "Fever settled, unused tablets returned", "refund_now": 1,
		"payout_method": "Cash", "items": [{"invoice_item": row.name, "item_code": "PCM500", "qty": 6}]})
	ret.insert(ignore_permissions=True)
	ret.submit()
	ret.reload()
	return f"Fatuma Said returned 6 paracetamol ({ret.name}: credit note {ret.credit_note}, back to stock, {ret.status.lower()}, refund {ret.refund})"


def summary():
	"""What the demo has on this site."""
	return {dt: frappe.db.count(dt, flt) for dt, flt in (
		("Patient", {"email": ("like", f"%@patients.{DOMAIN}")}), ("Healthcare Practitioner", {"user_id": ("like", f"%@{DOMAIN}")}),
		("Patient Visit", {"visit_date": getdate()}), ("HMIS ER Case", {"chief_complaint": ("like", f"%{TAG}%")}),
		("HMIS Admission", {"status": "Admitted"}), ("HMIS Lab Request", {}), ("Lab Test Template", {}))}

