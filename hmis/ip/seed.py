"""Starter data for the inpatient module: bed statuses, clearances, a default
discharge summary template and standard nursing forms (editable after setup)."""

import frappe


def _sel(*pairs):
	return "\n".join(f"{label}|{score}" for label, score in pairs)


FORMS = [
	{
		"template_name": "Morse Fall Scale", "form_type": "Risk Score", "standard": "Local",
		"description": "Fall risk on admission, after a fall, on transfer and when the condition changes.",
		"fields": [
			("History of falling (3 months)", "history", "Select", _sel(("No", 0), ("Yes", 25))),
			("Secondary diagnosis", "secondary", "Select", _sel(("No", 0), ("Yes", 15))),
			("Ambulatory aid", "aid", "Select", _sel(("None / bed rest / nurse assist", 0), ("Crutches / cane / walker", 15), ("Furniture", 30))),
			("IV line or heparin lock", "iv", "Select", _sel(("No", 0), ("Yes", 20))),
			("Gait", "gait", "Select", _sel(("Normal / bed rest / wheelchair", 0), ("Weak", 10), ("Impaired", 20))),
			("Mental status", "mental", "Select", _sel(("Oriented to own ability", 0), ("Overestimates or forgets limits", 15))),
		],
		"bands": [(0, 24, "Low risk", "Standard fall precautions", 0), (25, 44, "Moderate risk", "Fall prevention plan", 0),
			(45, 200, "High risk", "High-risk fall plan, yellow band, bed alarm", 1)],
		"screens": [("Nursing Station", "IP", 18, None, 1)],
	},
	{
		"template_name": "Braden Scale", "form_type": "Risk Score", "standard": "Local",
		"description": "Pressure injury risk; lower scores mean higher risk.",
		"fields": [
			("Sensory perception", "sensory", "Select", _sel(("Completely limited", 1), ("Very limited", 2), ("Slightly limited", 3), ("No impairment", 4))),
			("Moisture", "moisture", "Select", _sel(("Constantly moist", 1), ("Very moist", 2), ("Occasionally moist", 3), ("Rarely moist", 4))),
			("Activity", "activity", "Select", _sel(("Bedfast", 1), ("Chairfast", 2), ("Walks occasionally", 3), ("Walks frequently", 4))),
			("Mobility", "mobility", "Select", _sel(("Completely immobile", 1), ("Very limited", 2), ("Slightly limited", 3), ("No limitation", 4))),
			("Nutrition", "nutrition", "Select", _sel(("Very poor", 1), ("Probably inadequate", 2), ("Adequate", 3), ("Excellent", 4))),
			("Friction and shear", "friction", "Select", _sel(("Problem", 1), ("Potential problem", 2), ("No apparent problem", 3))),
		],
		"bands": [(6, 9, "Very high risk", "2-hourly turning, pressure-relieving mattress", 1), (10, 12, "High risk", "Turning schedule, mattress", 1),
			(13, 14, "Moderate risk", "Turning schedule", 0), (15, 18, "Mild risk", "Skin checks each shift", 0), (19, 23, "No risk", "", 0)],
		"screens": [("Nursing Station", "IP", 0, None, 1)],
	},
	{
		"template_name": "MUST Nutrition Screen", "form_type": "Risk Score", "standard": "Local",
		"description": "Malnutrition Universal Screening Tool.",
		"fields": [
			("BMI", "bmi", "Select", _sel(("Above 20", 0), ("18.5 to 20", 1), ("Below 18.5", 2))),
			("Unplanned weight loss (3 to 6 months)", "loss", "Select", _sel(("Below 5%", 0), ("5 to 10%", 1), ("Above 10%", 2))),
			("Acutely ill and no intake for 5 days or more", "acute", "Select", _sel(("No", 0), ("Yes", 2))),
		],
		"bands": [(0, 0, "Low risk", "Routine care, rescreen weekly", 0), (1, 1, "Medium risk", "Observe, record intake for 3 days", 0),
			(2, 10, "High risk", "Refer to dietitian", 1)],
		"screens": [("Nursing Station", "IP", 18, None, 1)],
	},
	{
		"template_name": "Pain Score (Numeric)", "form_type": "Assessment", "standard": "WHO",
		"fields": [
			("Pain score 0 to 10", "pain", "Select", _sel(*[(str(i), i) for i in range(11)])),
			("Site", "site", "Data", None),
			("Action taken", "action", "Small Text", None),
		],
		"bands": [(0, 0, "No pain", "", 0), (1, 3, "Mild", "Reassess next round", 0), (4, 6, "Moderate", "Analgesia per chart", 0), (7, 10, "Severe", "Inform doctor", 1)],
		"screens": [("Nursing Station", None, 5, None, 0), ("Doctor EMR", None, 5, None, 0)],
	},
	{
		"template_name": "Admission Nursing Assessment", "form_type": "Assessment", "standard": "Kenya MOH",
		"fields": [
			("Allergies confirmed with patient", "allergies_confirmed", "Check", None),
			("Home medicines brought", "home_meds", "Check", None),
			("Mobility", "mobility", "Select", "Independent\nWith aid\nAssisted\nBedbound"),
			("Skin integrity", "skin", "Select", "Intact\nPressure area\nWound\nOther"),
			("Continence", "continence", "Select", "Continent\nUrinary incontinence\nFaecal incontinence\nCatheter"),
			("Diet", "diet", "Select", "Normal\nSoft\nNil by mouth\nTube feeding\nSpecial"),
			("Isolation needed", "isolation", "Check", None),
			("Valuables handed to", "valuables", "Data", None),
			("Notes", "notes", "Small Text", None),
		],
		"bands": [],
		"screens": [("Nursing Station", "IP", 0, None, 1), ("Admission", None, 0, None, 0)],
	},
	{
		"template_name": "SBAR Handover", "form_type": "Handover", "standard": "WHO",
		"fields": [
			("Situation", "situation", "Small Text", None), ("Background", "background", "Small Text", None),
			("Assessment", "assessment", "Small Text", None), ("Recommendation", "recommendation", "Small Text", None),
		],
		"bands": [],
		"screens": [("Nursing Station", None, 0, None, 0)],
	},
]


def seed_forms():
	for f in FORMS:
		if frappe.db.exists("HMIS Form Template", f["template_name"]):
			continue
		doc = frappe.get_doc({
			"doctype": "HMIS Form Template", "template_name": f["template_name"], "form_type": f["form_type"], "standard": f.get("standard"),
			"description": f.get("description"), "enabled": 1,
			"fields": [{"label": l, "fieldname": fn, "fieldtype": ft, "options": o} for l, fn, ft, o in f["fields"]],
			"bands": [{"min_score": a, "max_score": b, "band": n, "action": act, "alert": al} for a, b, n, act, al in f["bands"]],
			"screens": [{"screen": s, "visit_type": vt, "min_age": mn, "max_age": mx, "mandatory_on_admission": m} for s, vt, mn, mx, m in f["screens"]],
		})
		doc.insert(ignore_permissions=True)


def seed_all():
	from hmis.ip.beds import seed_statuses
	from hmis.ip.discharge import seed_clearances, seed_summary_template

	seed_statuses()
	seed_clearances()
	seed_summary_template()
	seed_forms()
	s = frappe.get_single("HMIS IP Settings")
	if not s.charge_day_boundary:
		meta = frappe.get_meta("HMIS IP Settings")
		for f in meta.fields:
			if f.default not in (None, "") and s.get(f.fieldname) in (None, "", 0):
				s.set(f.fieldname, f.default)
		s.flags.ignore_permissions = True
		s.save()
