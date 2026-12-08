"""Policy layers (Global → Country → Facility → Contract) and doctor contracts."""

import json

import frappe
from frappe.utils import getdate

from hmis.engine import doctor_share as S

SWITCH_FIELDS = list(S.NEUTRAL) + ["tax_rule"]


def _values(doc):
	out = {}
	for k in SWITCH_FIELDS:
		if not doc.meta.has_field(k):
			continue
		v = doc.get(k)
		if v in (None, ""):
			continue
		if k in ("evidence_required", "clawback_enabled"):
			v = int(v)
		out[k] = v
	return out


def _locked(doc):
	return {x.strip() for x in (doc.get("locked_switches") or "").splitlines() if x.strip()}


def contract_for(practitioner, company, on=None):
	on = getdate(on)
	for c in frappe.get_all("HMIS Doctor Contract", filters={"practitioner": practitioner, "company": company},
		fields=["name", "effective_from", "effective_till"], order_by="effective_from desc"):
		if getdate(c.effective_from) <= on and (not c.effective_till or getdate(c.effective_till) >= on):
			return frappe.get_doc("HMIS Doctor Contract", c.name)
	return None


def resolve(company, practitioner=None, on=None):
	"""Merged switches for a doctor at a facility on a date, with provenance."""
	on = getdate(on)
	country = frappe.get_cached_value("Company", company, "country")
	layers = []
	for p in frappe.get_all("HMIS Share Policy", filters={"enabled": 1}, fields=["name", "layer", "country", "company", "effective_from"]):
		if p.layer == "Country" and p.country != country:
			continue
		if p.layer == "Facility" and p.company != company:
			continue
		d = frappe.get_cached_doc("HMIS Share Policy", p.name)
		layers.append(S.Layer(p.layer, _values(d), _locked(d), getdate(p.effective_from), p.name))
	contract = contract_for(practitioner, company, on) if practitioner else None
	if contract:
		layers.append(S.Layer("Contract", _values(contract), set(), getdate(contract.effective_from), contract.name))
	values, prov = S.resolve_policy(layers, on)
	return values, prov, contract


def facility_policy_doc(company):
	name = frappe.db.get_value("HMIS Share Policy", {"layer": "Facility", "company": company, "enabled": 1}, "name", order_by="effective_from desc")
	return frappe.get_cached_doc("HMIS Share Policy", name) if name else None


def hold_roles(company):
	d = facility_policy_doc(company)
	roles = [x.strip() for x in ((d and d.hold_roles) or "HMIS Share Approver").splitlines() if x.strip()]
	return set(roles) | {"System Manager"}


def snapshot(values):
	return json.dumps({k: values[k] for k in sorted(values)}, default=str)


SEED = [
	("Global defaults", "Global", None, {"trigger_cash": "Billing", "trigger_insurer": "Billing", "trigger_sha": "Billing", "trigger_corporate": "Billing",
		"collection_fee_on": "None", "tax_type": "None", "referral_share": "Off", "ordering_share": "Off", "ordering_kinds": "Lab,Radiology,Medication",
		"discount_reduces_base": "Marked at billing", "absent_role_goes_to": "Hospital", "supervised_share_to": "Supervisor", "evidence_required": "1",
		"clawback_enabled": "0", "dispute_days": 30, "clawback_age_months": 12, "rejection_decision": "Joint panel", "payout_cycle": "Monthly"}, ""),
	("Kenya", "Country", "Kenya", {"tax_rule": "Kenya WHT - professional fees", "tax_type": "WHT", "tax_resident_pct": 5, "tax_nonresident_pct": 20, "trigger_cash": "Collection",
		"trigger_insurer": "Billing with Clawback", "trigger_sha": "Collection", "trigger_corporate": "Billing with Clawback", "clawback_enabled": "1",
		"clawback_cap_pct": 30, "notice_retention_pct": 5, "retention_months": 6}, "tax_rule\ntax_type\ntax_resident_pct\ntax_nonresident_pct"),
	("India", "Country", "India", {"tax_rule": "India TDS 194J - professional fees", "tax_type": "TDS", "tax_resident_pct": 10, "tax_nonresident_pct": 20, "trigger_cash": "Billing",
		"trigger_insurer": "Collection", "trigger_corporate": "Collection", "clawback_enabled": "1", "clawback_cap_pct": 25}, "tax_rule\ntax_type\ntax_resident_pct"),
]

REASONS = [
	("BAD-DEBT-RECOVER", "Bad debt: recover the doctor's paid share", "Doctor"), ("BAD-DEBT-WRITE-OFF", "Bad debt: hospital writes off", "Hospital"),
	("LATE-SUBMISSION", "Late submission", "Hospital"), ("MISSING-CLAIM-FORM", "Missing claim form", "Hospital"),
	("MEMBER-NOT-VERIFIED", "Member not verified", "Hospital"), ("SCHEME-LIMIT", "Scheme limit exhausted", "Hospital"),
	("BILLING-ERROR", "Billing or coding error by accounts", "Hospital"),
	("NO-PREAUTH-DOCTOR", "No or expired pre-auth owned by the doctor", "Doctor"), ("NOTES-MISSING", "Missing or unsigned clinical notes", "Doctor"),
	("NOT-JUSTIFIED", "Not medically justified", "Doctor"), ("NOT-AS-DOCUMENTED", "Procedure not as documented", "Doctor"),
]


TAX_RULES = [
	# Kenya: resident 5% / non-resident 20%; resident fees of KSh 24,000 or less in a month are exempt; remit by the 20th of the next month
	{"rule_name": "Kenya WHT - professional fees", "country": "Kenya", "tax_type": "WHT", "section": "WHT on management / professional fees",
		"resident_pct": 5, "nonresident_pct": 20, "threshold": 24000, "threshold_period": "Monthly", "threshold_basis": "Whole amount once crossed",
		"threshold_residents_only": 1, "fy_start_month": 7, "remittance_period": "Monthly", "remittance_day": 20, "certificate_period": "Monthly",
		"treatment": "Advance tax (claimable by the doctor)"},
	# India: 10% professional fees once payments in the financial year exceed Rs 50,000 (from 1 Apr 2025); 20% without PAN
	{"rule_name": "India TDS 194J - professional fees", "country": "India", "tax_type": "TDS", "section": "194J (393(1) from 1 Apr 2026)",
		"resident_pct": 10, "nonresident_pct": 20, "no_pin_pct": 20, "threshold": 50000, "threshold_period": "Financial year",
		"threshold_basis": "Whole amount once crossed", "threshold_residents_only": 1, "fy_start_month": 4, "remittance_period": "Monthly",
		"remittance_day": 7, "certificate_period": "Quarterly", "treatment": "Advance tax (claimable by the doctor)"},
]


def tax_rule(name, on=None):
	"""Engine TaxRule for a master record (None when missing, disabled or out of date)."""
	if not name or not frappe.db.exists("HMIS Share Tax Rule", name):
		return None
	d = frappe.get_cached_doc("HMIS Share Tax Rule", name)
	on = getdate(on)
	if (d.effective_from and getdate(d.effective_from) > on) or (d.effective_till and getdate(d.effective_till) < on):
		return None
	return S.TaxRule(d.name, bool(d.enabled), float(d.resident_pct or 0), float(d.nonresident_pct or 0), float(d.no_pin_pct or 0),
		float(d.threshold or 0), d.threshold_period or "None", d.threshold_basis or "Whole amount once crossed", bool(d.threshold_residents_only),
		int(d.fy_start_month or 1), int(d.remittance_day or 20), d.remittance_period or "Monthly", bool(d.skip_employees))


def seed():
	for t in TAX_RULES:
		if not frappe.db.exists("HMIS Share Tax Rule", t["rule_name"]) and frappe.db.exists("Country", t["country"]):
			frappe.get_doc({"doctype": "HMIS Share Tax Rule", "enabled": 1, "effective_from": "2025-04-01", "skip_employees": 1, **t}).insert(ignore_permissions=True)
	for name, layer, country, values, locked in SEED:
		if frappe.db.exists("HMIS Share Policy", name) or (country and not frappe.db.exists("Country", country)):
			continue
		if values.get("tax_rule") and not frappe.db.exists("HMIS Share Tax Rule", values["tax_rule"]):
			values = {k: v for k, v in values.items() if k != "tax_rule"}
		d = frappe.get_doc({"doctype": "HMIS Share Policy", "policy_name": name, "layer": layer, "country": country, "effective_from": "2026-01-01",
			"enabled": 1, "locked_switches": locked, **values})
		d.insert(ignore_permissions=True)
		d.db_set("company", None)
	for code, title, cause in REASONS:
		if not frappe.db.exists("HMIS Rejection Reason", code):
			frappe.get_doc({"doctype": "HMIS Rejection Reason", "reason": code, "description": title, "cause": cause, "enabled": 1,
				"action": "Resubmit"}).insert(ignore_permissions=True)
