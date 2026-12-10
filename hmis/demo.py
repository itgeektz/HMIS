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


# ============================================================================= entry points


def load(company=None, activity=1):
	"""Set up (or refresh) demo masters, then add today's activity once."""
	frappe.only_for(("System Manager", "Administrator"))
	ctx = _context(company)
	results = []
	for title, fn in (("Settings", _settings), ("Departments", _departments), ("Items and prices", _items), ("Opening stock", _stock),
		("Users and doctors", _people), ("Service units, wards, ER bays", _units), ("Laboratory", _lab), ("Patients", _patients)):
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
	parts = [_opd(ctx, P), _lab_today(ctx, P), _er(ctx, P), _ipd(ctx, P)]
	return "; ".join(p for p in parts if p)


def _opd(ctx, P):
	gp, peds = _doctor("General OPD"), _doctor("Paediatrics")
	rows = [(P[0], gp, "General OPD", "Registered"), (P[1], gp, "General OPD", "Awaiting Vitals"), (P[4], peds, "Paediatrics", "Registered"),
		(P[5], gp, "General OPD", "Registered"), (P[11], gp, "General OPD", "Registered")]
	visits = []
	for pat, doc, dept, status in rows:
		v = frappe.get_doc({"doctype": "Patient Visit", "patient": pat, "company": ctx.company, "visit_date": nowdate(), "practitioner": doc,
			"medical_department": dept, "payer_type": "Cash", "status": status})
		v.insert(ignore_permissions=True)
		visits.append(v.name)
	# vitals for one patient: the visit moves to Ready for Consultation
	vs = frappe.get_doc({"doctype": "Vital Signs", "patient": P[3], "company": ctx.company, "signs_date": nowdate(), "signs_time": "08:40:00",
		"temperature": "38.6", "pulse": "104", "respiratory_rate": "22", "bp_systolic": "128", "bp_diastolic": "84", "hmis_spo2": 96,
		"height": 1.62, "weight": 70})
	v = frappe.get_doc({"doctype": "Patient Visit", "patient": P[3], "company": ctx.company, "visit_date": nowdate(), "practitioner": gp,
		"medical_department": "General OPD", "payer_type": "Cash", "status": "Awaiting Vitals"}).insert(ignore_permissions=True)
	vs.hmis_visit = v.name
	vs.insert(ignore_permissions=True)
	vs.submit()
	return f"{len(visits) + 1} OPD visits (one with vitals and NEWS2)"


def _lab_today(ctx, P):
	from hmis.lab.collection import collect, generate
	from hmis.lab.requests import _make

	def t(code):
		return frappe.db.get_value("Lab Test Template", {"lab_test_code": code}) or frappe.db.get_value("Lab Test Template", {"name": code})

	orders = [(P[0], ["CBC", "MPS", "UREA", "CREAT"]), (P[3], ["CBC", "WIDAL", "VITD"]), (P[8], ["RBS", "HBA1C", "URINE"])]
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


def summary():
	"""What the demo has on this site."""
	return {dt: frappe.db.count(dt, flt) for dt, flt in (
		("Patient", {"email": ("like", f"%@patients.{DOMAIN}")}), ("Healthcare Practitioner", {"user_id": ("like", f"%@{DOMAIN}")}),
		("Patient Visit", {"visit_date": getdate()}), ("HMIS ER Case", {"chief_complaint": ("like", f"%{TAG}%")}),
		("HMIS Admission", {"status": "Admitted"}), ("HMIS Lab Request", {}), ("Lab Test Template", {}))}

