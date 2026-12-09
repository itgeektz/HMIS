"""Load lab masters from spreadsheets: test specimen / container mapping and analysers.

Two steps for the test mapping, so nothing is guessed silently:
1. ``propose_rows`` normalises the hospital's sheet (Item code, Item name, Department, Sample type,
   Container, TAT, Collection qty) into proposed specimen and container, with a flag where a person
   should look;
2. ``import_mapping`` applies a reviewed sheet (same columns plus "Proposed specimen",
   "Proposed container", "Outsourced") to Lab Test Templates.
"""

import re

SPECIMEN_MAP = {
	"serum": "Serum", "blood": "Whole Blood", "whole blood": "Whole Blood", "edta": "Whole Blood", "blood edta": "Whole Blood",
	"fluoride plasma": "Plasma (Fluoride)", "urine": "Urine", "24hrs urine": "Urine (24 h)", "semen": "Semen", "seminal fluid": "Semen", "sperm": "Semen",
	"sperms": "Semen", "stool": "Stool", "csf (cerebrospinal fluid)": "CSF", "csf": "CSF", "sputum": "Sputum", "pus": "Pus", "swab samples": "Swab",
	"urethral swab": "Swab", "hvs": "Swab", "pus swab": "Swab", "tongue swab": "Swab", "small tissue biopsy": "Tissue", "medium tissue biopsy": "Tissue",
	"large tissue biopsy": "Tissue", "tissue": "Tissue",
}
CONTAINER_MAP = {"serum separator tube": "SST", "sst": "SST", "edta": "EDTA", "edtak2": "EDTA", "urine container": "Urine Container",
	"stool container": "Stool Container", "plain container": "Plain", "plain": "Plain"}
DEFAULT_CONTAINER = {"Serum": "SST", "Whole Blood": "EDTA", "Plasma (Fluoride)": "Fluoride", "Plasma (Citrate)": "Citrate", "Urine": "Urine Container",
	"Urine (24 h)": "Urine Container", "Stool": "Stool Container", "Semen": "Sterile Container", "CSF": "Sterile Container", "Sputum": "Sterile Container",
	"Pus": "Swab", "Swab": "Swab", "Tissue": "Sterile Container"}
URINE_LIKE = {"Urine", "Urine (24 h)"}


def _key(s):
	return re.sub(r"\s+", " ", str(s or "").strip().lower())


def propose(item_name, sample_type, container, department=None):
	"""(specimen, container, flags) for one row."""
	flags = []
	st, ct = _key(sample_type), _key(container)
	if not st:
		if (department or "").upper() == "OUTSIDE TEST":
			return None, None, ["outsourced test: specimen not given (needed only if the sample is collected here)"]
		return None, None, ["no sample type"]
	specimen = SPECIMEN_MAP.get(st)
	if st == "plasma":
		specimen = "Plasma (Fluoride)" if re.search(r"gluc|sugar|lactate", item_name or "", re.I) else "Plasma (Citrate)"
		flags.append(f"plasma: assumed {specimen}")
	if st in ("edta", "blood edta") or st == "fluoride plasma":
		flags.append(f"sample type '{sample_type}' names the tube; specimen set to {specimen}")
	if st == "rapid":
		return None, None, ["'rapid' is not a specimen"]
	if not specimen:
		specimen = " ".join(w.capitalize() if not w.isupper() else w for w in str(sample_type).strip().split())
		flags.append("new specimen type")
	cont = CONTAINER_MAP.get(ct)
	if ct and not cont:
		cont = str(container).strip()
		flags.append("new container")
	if specimen == "Whole Blood" and cont == "SST":
		specimen = "Serum"
		flags.append("blood in an SST tube: set as Serum")
	if cont == "Urine Container" and specimen not in URINE_LIKE:
		cont = "Sterile Container"
		flags.append(f"{specimen} in a urine container: set to Sterile Container")
	if not cont:
		cont = DEFAULT_CONTAINER.get(specimen)
		if cont:
			flags.append(f"container not given: {cont} (default for {specimen})")
		else:
			flags.append("container not given")
	if specimen == "Whole Blood" and re.search(r"\babg\b|blood gas", item_name or "", re.I):
		flags.append("blood gas: usually a heparinised syringe")
	return specimen, cont, flags


def propose_rows(rows):
	"""rows: dicts with Department, Item (L1 name), Sample type, Container, Item code, TAT (min), Collection qty."""
	out, seen = [], {}
	for r in rows:
		code = str(r.get("Item code") or "").strip()
		sp, ct, flags = propose(r.get("Item (L1 name)"), r.get("Sample type"), r.get("Container"), r.get("Department"))
		if code in seen:
			flags.append(f"duplicate item code (also row {seen[code]})")
		seen.setdefault(code, len(out) + 2)
		out.append({"Item code": code, "Item name": r.get("Item (L1 name)"), "Department": r.get("Department"), "Sample type (sheet)": r.get("Sample type"),
			"Container (sheet)": r.get("Container"), "Proposed specimen": sp, "Proposed container": ct,
			"Outsourced": 1 if str(r.get("Department") or "").upper() == "OUTSIDE TEST" else 0, "TAT (min)": r.get("TAT (min)"),
			"Collection qty": r.get("Collection qty"), "Flag": "; ".join(flags)})
	return out


# --------------------------------------------------------------------------- Frappe side


def _rows_from_file(file_url, sheet=None):
	import frappe
	from openpyxl import load_workbook

	path = frappe.get_doc("File", {"file_url": file_url}).get_full_path()
	wb = load_workbook(path, read_only=True, data_only=True)
	ws = wb[sheet] if sheet else wb.worksheets[0]
	it = ws.iter_rows(values_only=True)
	head = [str(h or "").strip() for h in next(it)]
	return [dict(zip(head, r)) for r in it if any(v not in (None, "") for v in r)]


def _ensure(doctype, field, value, **extra):
	import frappe

	if value and not frappe.db.exists(doctype, value):
		frappe.get_doc({"doctype": doctype, field: value, **extra}).insert(ignore_permissions=True)


def _whitelist(fn):
	try:
		import frappe
	except ImportError:  # unit tests run without Frappe
		return fn
	return frappe.whitelist(methods=["POST"])(fn)


@_whitelist
def import_mapping(file_url, sheet=None):
	"""Apply a reviewed mapping sheet to Lab Test Templates; returns counts and the codes not found."""
	import frappe
	from frappe.utils import cint, flt

	frappe.only_for(("System Manager", "HMIS Administrator", "HMIS Pathologist"))
	done, missing = 0, []
	for r in _rows_from_file(file_url, sheet):
		code = str(r.get("Item code") or "").strip()
		tpl = frappe.db.get_value("Lab Test Template", {"lab_test_code": code}) or frappe.db.get_value("Lab Test Template", {"item": code}) \
			or frappe.db.get_value("Lab Test Template", {"lab_test_name": r.get("Item name")})
		if not tpl:
			missing.append(code)
			continue
		sp, ct = r.get("Proposed specimen"), r.get("Proposed container")
		_ensure("HMIS Container", "container", ct)
		_ensure("HMIS Specimen Type", "specimen_type", sp, default_container=ct)
		values = {"hmis_specimen_type": sp or None, "hmis_container": ct or None, "hmis_outsourced": cint(r.get("Outsourced"))}
		if r.get("TAT (min)") not in (None, ""):
			values["hmis_tat_minutes"] = cint(r.get("TAT (min)"))
		if r.get("Collection qty") not in (None, ""):
			values["hmis_collection_qty"] = flt(r.get("Collection qty"))
		frappe.db.set_value("Lab Test Template", tpl, values)
		done += 1
	frappe.clear_cache(doctype="Lab Test Template")
	return {"updated": done, "not_found": missing}


@_whitelist
def import_analysers(file_url, sheet=None):
	"""Equipment sheet (Hospital / Center, Department, Equipment Type, Make / Manufacturer, Model, Interface / Connectivity)."""
	import frappe

	frappe.only_for(("System Manager", "HMIS Administrator", "HMIS Pathologist"))
	made = []
	for r in _rows_from_file(file_url, sheet):
		model = str(r.get("Model") or "").strip()
		if not model or str(r.get("Department") or "Laboratory").strip().lower() != "laboratory":
			continue
		centre = str(r.get("Hospital / Center") or "").strip()
		company = frappe.db.get_value("Company", {"company_name": centre}) or frappe.db.get_value("Company", {"company_name": ("like", centre.split(" ")[0] + "%")})
		short = "".join(w[0] for w in centre.split() if w[:1].isalpha())[:4].upper()
		name = f"{short} {r.get('Equipment Type') or ''} {model}".strip()
		iface = str(r.get("Interface / Connectivity") or "").upper()
		interface = "HL7" if "HL7" in iface else "ASTM" if "ASTM" in iface else "Serial" if ("RS" in iface or "SERIAL" in iface) else "Manual"
		if not frappe.db.exists("HMIS Analyser", name):
			frappe.get_doc({"doctype": "HMIS Analyser", "analyser": name, "make": r.get("Make / Manufacturer"), "model": model, "company": company,
				"interface": interface, "notes": "; ".join(str(x) for x in (centre, r.get("Remarks")) if x)}).insert(ignore_permissions=True)
			made.append(name)
	return made


@_whitelist
def setup_lab(company, branch_code, op_counters=None, wards=None):
	"""Quick start: the company's lab branch code and its collection points.

	op_counters: comma-separated names; wards: comma-separated HMIS Nursing Station names."""
	import frappe

	frappe.only_for(("System Manager", "HMIS Administrator", "HMIS Pathologist"))
	code = (branch_code or "").strip().upper()
	if not re.fullmatch(r"[A-Z0-9]{1,6}", code):
		frappe.throw("Branch code: 1 to 6 letters or digits, e.g. NWH")
	frappe.db.set_value("Company", company, "hmis_lab_branch_code", code)
	made = []
	for name in [x.strip() for x in (op_counters or "").split(",") if x.strip()]:
		if not frappe.db.exists("HMIS Collection Point", name):
			frappe.get_doc({"doctype": "HMIS Collection Point", "collection_point": name, "company": company, "kind": "OP Counter"}).insert()
			made.append(name)
	for station in [x.strip() for x in (wards or "").split(",") if x.strip()]:
		name = f"{station} (ward)"
		if not frappe.db.exists("HMIS Collection Point", name):
			frappe.get_doc({"doctype": "HMIS Collection Point", "collection_point": name, "company": company, "kind": "IPD Ward",
				"nursing_station": station if frappe.db.exists("HMIS Nursing Station", station) else None}).insert()
			made.append(name)
	return {"branch_code": code, "collection_points": made}
