"""One-off migration of payer data from hms_tz (Aakvatech) into HMIS.

Run on a site that has both apps installed:

    bench --site <site> execute hmis.setup.migrate_hms_tz.run --kwargs "{'dry_run': 1}"
    bench --site <site> execute hmis.setup.migrate_hms_tz.run

Maps:
  Healthcare Insurance Coverage Plan  -> HMIS Payer Plan  (is_exclusions -> Exclusion mode)
  Healthcare Service Insurance Coverage -> HMIS Coverage Rule (per item of the template)
  Healthcare Insurance Subscription   -> HMIS Patient Policy
  HMS TZ Allergy text on Patient       -> left as-is (review manually)
Idempotent: existing HMIS records with the same name/member number are skipped.
"""

from __future__ import annotations

import frappe
from frappe.utils import cint, flt

from hmis import compat
from hmis.utils.orders import resolve_item

TEMPLATE_DOCTYPES = ("Item", "Medication", "Lab Test Template", "Radiology Examination Template", "Clinical Procedure Template", "Therapy Type", "Appointment Type")


def run(dry_run=0):
	if not compat.doctype_exists("Healthcare Insurance Coverage Plan"):
		print("hms_tz insurance doctypes not found; nothing to migrate")
		return {}
	stats = {"plans": 0, "rules": 0, "policies": 0, "skipped_rules": 0}
	for p in frappe.get_all("Healthcare Insurance Coverage Plan", fields=["name", "coverage_plan_name", "insurance_company", "is_active", "price_list", "is_exclusions", "company"]):
		if frappe.db.exists("HMIS Payer Plan", p.coverage_plan_name or p.name):
			continue
		payer = frappe.db.get_value("Healthcare Insurance Company", p.insurance_company, "customer")
		if not payer:
			print(f"skip plan {p.name}: insurer has no customer")
			continue
		plan = frappe.get_doc(
			{
				"doctype": "HMIS Payer Plan",
				"plan_name": p.coverage_plan_name or p.name,
				"payer": payer,
				"company": p.company,
				"enabled": cint(p.is_active),
				"mode": "Exclusion" if cint(p.is_exclusions) else "Inclusion",
				"price_list": p.price_list,
				"default_coverage_pct": 100,
			}
		)
		for c in frappe.get_all(
			"Healthcare Service Insurance Coverage",
			filters={"healthcare_insurance_coverage_plan": p.name, "is_active": 1},
			fields=["healthcare_service", "healthcare_service_template", "coverage", "maximum_number_of_claims", "approval_mandatory_for_claim"],
		):
			doctypes = [c.healthcare_service] if c.healthcare_service else TEMPLATE_DOCTYPES
			item = resolve_item(c.healthcare_service_template, doctypes)
			if not item or any(r.applies_to == item for r in plan.rules):
				stats["skipped_rules"] += 1
				continue
			plan.append(
				"rules",
				{
					"applies_to_type": "Item",
					"applies_to": item,
					"excluded": 1 if cint(p.is_exclusions) else 0,
					"override_coverage": 1 if flt(c.coverage) else 0,
					"coverage_pct": flt(c.coverage) or 100,
					"max_claims_per_year": cint(c.maximum_number_of_claims),
					"preauth_required": cint(c.approval_mandatory_for_claim),
				},
			)
			stats["rules"] += 1
		stats["plans"] += 1
		if not cint(dry_run):
			plan.insert(ignore_permissions=True)

	for s in frappe.get_all(
		"Healthcare Insurance Subscription",
		filters={"docstatus": 1},
		fields=["name", "patient", "healthcare_insurance_coverage_plan", "is_active", "subscription_end_date", "coverage_plan_card_number"]
		if compat.has_field("Healthcare Insurance Subscription", "coverage_plan_card_number")
		else ["name", "patient", "healthcare_insurance_coverage_plan", "is_active", "subscription_end_date"],
	):
		plan_name = frappe.db.get_value("Healthcare Insurance Coverage Plan", s.healthcare_insurance_coverage_plan, "coverage_plan_name") or s.healthcare_insurance_coverage_plan
		if not frappe.db.exists("HMIS Payer Plan", plan_name) and not cint(dry_run):
			continue
		member = s.get("coverage_plan_card_number") or s.name
		if frappe.db.exists("HMIS Patient Policy", {"payer_plan": plan_name, "member_number": member}):
			continue
		stats["policies"] += 1
		if not cint(dry_run):
			frappe.get_doc(
				{
					"doctype": "HMIS Patient Policy",
					"patient": s.patient,
					"payer_plan": plan_name,
					"member_number": member,
					"is_active": cint(s.is_active),
					"valid_till": s.subscription_end_date,
					"notes": f"Migrated from {s.name}",
				}
			).insert(ignore_permissions=True)
	if not cint(dry_run):
		frappe.db.commit()
	print(stats)
	return stats
