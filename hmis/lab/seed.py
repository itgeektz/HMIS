"""Starter lab masters: containers, specimen types, rejection reasons (edit freely)."""

import frappe

CONTAINERS = [("EDTA", "purple", "#7B3FA0", "K2/K3-EDTA"), ("Plain", "red", "#C0392B", "none"), ("SST", "gold", "#D4A017", "clot activator + gel"),
	("Fluoride", "grey", "#7F8C8D", "sodium fluoride / potassium oxalate"), ("Citrate", "light blue", "#5DADE2", "sodium citrate 3.2%"),
	("Heparin", "green", "#27AE60", "lithium heparin"), ("ESR", "black", "#222222", "sodium citrate 3.8%"), ("Urine Container", "yellow", "#F4D03F", ""),
	("Sterile Container", "white", "#FFFFFF", ""), ("Stool Container", "brown", "#8E5B3E", ""), ("Swab", "white", "#FFFFFF", "transport medium"),
	("Blood Culture Bottle", "blue / purple", "#2E4053", "culture medium")]
SPECIMENS = [("Whole Blood", "EDTA"), ("Serum", "SST"), ("Plasma (Fluoride)", "Fluoride"), ("Plasma (Citrate)", "Citrate"), ("Plasma (Heparin)", "Heparin"),
	("Urine", "Urine Container"), ("Stool", "Stool Container"), ("Sputum", "Sterile Container"), ("CSF", "Sterile Container"), ("Body Fluid", "Sterile Container"),
	("Pus", "Swab"), ("Swab", "Swab"), ("Semen", "Sterile Container"), ("Tissue", "Sterile Container"), ("Blood (Culture)", "Blood Culture Bottle")]
REJECTIONS = ["Haemolysed", "Clotted", "Wrong tube", "Insufficient", "Unlabelled", "Delayed"]


def seed():
	for name, colour, code, additive in CONTAINERS:
		if not frappe.db.exists("HMIS Container", name):
			frappe.get_doc({"doctype": "HMIS Container", "container": name, "colour": colour, "colour_code": code, "additive": additive}).insert(ignore_permissions=True)
	for name, cont in SPECIMENS:
		if not frappe.db.exists("HMIS Specimen Type", name):
			frappe.get_doc({"doctype": "HMIS Specimen Type", "specimen_type": name, "default_container": cont}).insert(ignore_permissions=True)
	for r in REJECTIONS:
		if not frappe.db.exists("HMIS Sample Rejection Reason", r):
			frappe.get_doc({"doctype": "HMIS Sample Rejection Reason", "reason": r}).insert(ignore_permissions=True)
