"""The visit journey: SHA claim track and SHR track side by side, each step
with state, owner, deadline and the next action. Drives the visit UI and the
control centre."""

from __future__ import annotations

import frappe
from frappe.utils import cint, get_datetime, now_datetime

from hmis.dha.settings import dha, enabled, on
from hmis.engine.dha_rules import time_left

DONE, ACTIVE, TODO, BLOCKED, OFF, WARN = "done", "active", "todo", "blocked", "off", "warn"


def _step(key, label, owner, state, action=None, detail=None, deadline=None):
	d = {"key": key, "label": label, "owner": owner, "state": state, "action": action, "detail": detail}
	if deadline:
		d["deadline"] = str(deadline)
		d["time_left"] = time_left(get_datetime(deadline), now_datetime())
	return d


def visit_journey(visit):
	v = frappe.get_doc("Patient Visit", visit)
	if not enabled():
		return {"enabled": False}
	p = frappe.get_doc("Patient", v.patient)
	deceased = cint(p.get("hmis_deceased"))
	claim = frappe.get_doc("SHA Claim", v.sha_claim) if v.sha_claim else None
	sha = []
	# ---------------------------------------------------------------- SHA track
	if on("feature_client_registry"):
		sha.append(_step("cr", "Client Registry", "Reception", DONE if v.cr_verified else TODO, None if v.cr_verified else "verify_client",
			f"CR {v.cr_id}" if v.cr_id else ("Emergency: verify later" if v.emergency else "Verify ID against the Client Registry")))
	if on("feature_eligibility") and not v.emergency:
		st = {"Eligible": DONE, "Not Eligible": BLOCKED, "Pending": WARN}.get(v.sha_eligibility or "", TODO)
		sha.append(_step("elig", "SHA eligibility", "Reception", st, None if st == DONE else "check_eligibility", v.sha_scheme or v.sha_eligibility))
	if deceased:
		sha.append(_step("deceased", "Registry: deceased", "Billing", BLOCKED, None, "Only the current admission can be completed"))
	if v.emergency and on("feature_emergency_eccif"):
		sha.append(_step("eccif", "ECCIF emergency claim", "Reception / ED", DONE if claim else ACTIVE, None if claim else "open_emergency_claim",
			"Treat first. No deposit, no ID needed", claim.deadline if claim else None))
	elif on("feature_claim_consent"):
		sha.append(_step("consent", "Claim consent & visit", "Reception", DONE if claim else TODO, None if claim else "start_claim",
			claim.sha_claim_id if claim else "OTP or biometrics, then open the SHA visit"))
	if on("feature_preauth"):
		pas = frappe.get_all("SHA Preauth", filters={"visit": v.name}, fields=["name", "status", "intervention", "valid_until"])
		if pas:
			open_ = [x for x in pas if x.status not in ("FINALISED", "CANCELLED", "REJECTED", "EXPIRED")]
			clar = [x for x in pas if x.status == "CLARIFICATION_REQUESTED"]
			state = BLOCKED if clar else (ACTIVE if open_ else DONE)
			sha.append(_step("preauth", "Preauthorisation", "Claims officer", state, "refresh_preauth" if open_ else None,
				", ".join(f"{x.intervention}: {x.status}" for x in pas)))
	if claim and on("feature_eclaims"):
		if claim.icu_status:
			sha.append(_step("icu", "Critical care", "Ward / billing", WARN if "preauth" in claim.icu_status.lower() else ACTIVE, None, claim.icu_status))
		scrub_state = BLOCKED if (claim.amount_at_risk and claim.status in ("Open", "Draft")) else (DONE if cint(claim.previewed) else TODO)
		sha.append(_step("bill", "Lines, scrub & preview", "Billing", scrub_state, None if cint(claim.previewed) else "preview_claim",
			f"At risk KES {claim.amount_at_risk:,.0f}" if claim.amount_at_risk else ("Risk: " + claim.risk_level if claim.risk_level else None)))
		if claim.review_status == "Pending Review":
			sha.append(_step("review", "Fraud / quality review", "Reviewer", BLOCKED, "review_claim", f"Risk {claim.risk_level} ({claim.risk_score})"))
		sub = {"Submitted": DONE, "Approved": DONE, "Paid": DONE, "Partially Discharged": WARN, "Sent Back": BLOCKED}.get(claim.status, TODO)
		sha.append(_step("submit", "Visit-end OTP & submit", "Billing / cashier", sub, None if sub == DONE else "submit_claim", claim.status, claim.deadline))
	# ---------------------------------------------------------------- SHR track
	shr = []
	if on("feature_shr"):
		shr.append(_step("shr_consent", "SHR consent", "Reception", DONE if v.shr_consent else TODO, None if v.shr_consent else "start_shr_consent",
			f"Visit {v.shr_visit_id}" if v.shr_visit_id else "Separate OTP from the claim consent"))
		shr.append(_step("clinical", "Clinical care coded", "Doctor / nurse", DONE if v.encounter and frappe.db.get_value("Patient Encounter", v.encounter, "docstatus") == 1 else ACTIVE,
			None, "ICD-11, HPT, LOINC on sign-off"))
		st = {"Queued": ACTIVE, "Sent": ACTIVE, "Confirmed": DONE, "Closed": DONE, "Failed": BLOCKED}.get(v.shr_status or "", TODO)
		shr.append(_step("bundle", "Record sent to SHR", "System (automatic)", st, "send_shr_bundle" if st in (TODO, BLOCKED) else None,
			v.shr_status or "Sent automatically on sign-off", v.shr_deadline if st != DONE else None))
		shr.append(_step("shr_close", "Close SHR visit", "Billing / cashier", DONE if v.shr_status == "Closed" else TODO,
			"close_shr_visit" if v.shr_status in ("Sent", "Confirmed") else None, "After the bundle, at checkout"))
	nxt = next((s for s in sha + shr if s["action"] and s["state"] in (TODO, ACTIVE, BLOCKED, WARN)), None)
	return {"enabled": True, "sha": sha, "shr": shr, "next": nxt, "claim": claim.name if claim else None,
		"features": {k: bool(cint(dha().get(k))) for k in ("feature_multipayer", "feature_preauth", "feature_eclaims", "feature_shr")}}
