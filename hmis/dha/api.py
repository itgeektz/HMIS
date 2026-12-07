"""Whitelisted DHA endpoints for the desk UI. Each checks document permission
before calling the service layer."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from hmis.dha import service as S


def _visit_perm(visit, ptype="write"):
	frappe.get_doc("Patient Visit", visit).check_permission(ptype)


@frappe.whitelist()
def journey(visit):
	from hmis.dha.journey import visit_journey

	_visit_perm(visit, "read")
	return visit_journey(visit)


@frappe.whitelist(methods=["POST"])
def verify_client(visit, id_type="National ID", id_number=None):
	_visit_perm(visit)
	return S.verify_client(frappe.db.get_value("Patient Visit", visit, "patient"), id_type, id_number, visit)


@frappe.whitelist(methods=["POST"])
def check_eligibility(visit):
	_visit_perm(visit)
	return S.check_eligibility(visit)


@frappe.whitelist(methods=["POST"])
def request_otp(visit, purpose="visit"):
	_visit_perm(visit)
	return S.request_claim_otp(visit, purpose)


@frappe.whitelist(methods=["POST"])
def start_claim(visit, intervention_code, otp=None, otp_ref=None, auth_guid=None):
	_visit_perm(visit)
	return S.start_claim(visit, intervention_code, otp, otp_ref, auth_guid)


@frappe.whitelist(methods=["POST"])
def open_emergency_claim(visit, intervention_code, mode_of_arrival=None, brought_by=None):
	_visit_perm(visit)
	return S.open_emergency_claim(visit, intervention_code, mode_of_arrival, brought_by)


@frappe.whitelist(methods=["POST"])
def start_shr_consent(visit, emergency=0):
	_visit_perm(visit)
	return S.start_shr_consent(visit, bool(cint(emergency)))


@frappe.whitelist(methods=["POST"])
def verify_shr_consent(visit, consent_id, otp):
	_visit_perm(visit)
	return S.verify_shr_consent(visit, consent_id, otp)


@frappe.whitelist(methods=["POST"])
def send_shr_bundle(visit):
	_visit_perm(visit)
	return S.send_shr_bundle(visit)


@frappe.whitelist(methods=["POST"])
def close_shr_visit(visit, otp=None, patient_incapable=0):
	_visit_perm(visit)
	return S.close_shr_visit(visit, otp, bool(cint(patient_incapable)))


def _doc_perm(doctype, name, ptype="write"):
	frappe.get_doc(doctype, name).check_permission(ptype)


@frappe.whitelist(methods=["POST"])
def submit_preauth(preauth, otp=None, otp_ref=None):
	_doc_perm("SHA Preauth", preauth)
	return S.submit_preauth(preauth, otp, otp_ref)


@frappe.whitelist(methods=["POST"])
def refresh_preauth(preauth):
	_doc_perm("SHA Preauth", preauth, "read")
	return S.refresh_preauth(preauth)


@frappe.whitelist(methods=["POST"])
def correct_and_resend(preauth):
	_doc_perm("SHA Preauth", preauth)
	return S.correct_and_resend(preauth)


@frappe.whitelist(methods=["POST"])
def change_intervention(claim, new_code, at=None):
	_doc_perm("SHA Claim", claim)
	return S.change_intervention(claim, new_code, at)


@frappe.whitelist(methods=["POST"])
def sync_lines(claim):
	_doc_perm("SHA Claim", claim)
	return S.sync_lines(claim)


@frappe.whitelist(methods=["POST"])
def scrub(claim):
	_doc_perm("SHA Claim", claim, "read")
	return S.scrub_claim(claim)


@frappe.whitelist(methods=["POST"])
def preview_claim(claim):
	_doc_perm("SHA Claim", claim)
	return S.preview(claim)


@frappe.whitelist(methods=["POST"])
def review_claim(claim, approve, notes=None):
	frappe.has_permission("SHA Claim", "write", claim, throw=True)
	return S.review_claim(claim, approve, notes)


@frappe.whitelist(methods=["POST"])
def submit_claim(claim, otp=None, otp_ref=None, discharge_status="FULL", discharge_reason="NORMAL", discharge_datetime=None):
	_doc_perm("SHA Claim", claim)
	return S.submit_claim(claim, otp, otp_ref, discharge_status, discharge_reason, discharge_datetime)


@frappe.whitelist(methods=["POST"])
def verify_practitioner(practitioner):
	_doc_perm("Healthcare Practitioner", practitioner, "read")
	return S.verify_practitioner(practitioner)


@frappe.whitelist()
def preferred_drugs(diagnoses, age=None, weight=None):
	"""Approved, disease-linked lists for the diagnoses on the encounter."""
	from hmis.dha.settings import on

	if not on("feature_preferred_drugs"):
		return []
	codes = [c.upper() for c in frappe.parse_json(diagnoses) or []]
	out = []
	for pl in frappe.get_all("Preferred Drug List", filters={"status": "Approved"}, fields=["name", "condition_name", "icd11_codes", "source_guideline", "source_page", "version"]):
		prefixes = [x.strip().upper() for x in (pl.icd11_codes or "").replace("\n", ",").split(",") if x.strip()]
		if not any(c.startswith(p) for c in codes for p in prefixes):
			continue
		group = None
		if age is not None:
			a = float(age)
			group = "Infant" if a < 1 else "Child" if a < 12 else "Adult"
		rows = frappe.get_all("Preferred Drug Line", filters={"parent": pl.name}, fields=["*"], order_by="idx")
		def fits(r):
			if group and r.patient_group not in ("All", group):
				return False
			if weight and r.min_weight_kg and float(weight) < r.min_weight_kg:
				return False
			if weight and r.max_weight_kg and float(weight) > r.max_weight_kg:
				return False
			return True

		lines = [r for r in rows if fits(r)]
		out.append({"list": pl.name, "condition": pl.condition_name, "source": f"{pl.source_guideline} p.{pl.source_page or '-'}", "version": pl.version,
			"lines": [{k: r.get(k) for k in ("line_of_therapy", "patient_group", "item_code", "hpt_code", "atc_code", "dose_rule", "frequency", "duration_days", "notes")} for r in lines]})
	return out


@frappe.whitelist()
def control_centre():
	"""Numbers for the DHA control centre page."""
	from frappe.utils import add_to_date, now_datetime

	from hmis.dha.client import breaker_state
	from hmis.dha.settings import dha, enabled, feature_map

	frappe.has_permission("SHA Claim", "read", throw=True)
	now = now_datetime()
	soon = add_to_date(now, hours=24)
	q = lambda dt, f: frappe.db.count(dt, f)
	shr_total = q("Patient Visit", {"shr_status": ("in", ["Queued", "Sent", "Confirmed", "Closed", "Failed"]), "visit_date": (">=", add_to_date(now, days=-30))})
	shr_ok = q("Patient Visit", {"shr_status": ("in", ["Confirmed", "Closed"]), "visit_date": (">=", add_to_date(now, days=-30))})
	return {
		"enabled": enabled(), "environment": dha().environment, "facility": dha().facility_code,
		"breaker": breaker_state(), "features": feature_map(),
		"claims": {s: q("SHA Claim", {"status": s}) for s in ("Open", "Previewed", "Pending Review", "Submitted", "Partially Discharged", "Sent Back")},
		"claims_due_24h": frappe.get_all("SHA Claim", filters={"status": ("in", ["Open", "Previewed", "Partially Discharged"]), "deadline": ("<=", soon)},
			fields=["name", "patient_name", "claim_type", "deadline", "status", "amount_at_risk"], order_by="deadline asc", limit=20),
		"review_queue": frappe.get_all("SHA Claim", filters={"review_status": "Pending Review"}, fields=["name", "patient_name", "risk_level", "risk_score", "total_claimed"], order_by="risk_score desc", limit=20),
		"preauths": {s: q("SHA Preauth", {"status": s}) for s in ("Draft", "PENDING_DOCTOR_APPROVAL", "ACTIVE", "CLARIFICATION_REQUESTED", "FINALISED")},
		"clarifications": frappe.get_all("SHA Preauth", filters={"status": "CLARIFICATION_REQUESTED"}, fields=["name", "patient_name", "intervention", "sha_notes"], limit=10),
		"outbox": {s: q("DHA Outbox", {"status": s}) for s in ("Pending", "Failed", "Dead", "Sent", "Confirmed")},
		"outbox_due": frappe.get_all("DHA Outbox", filters={"status": ("in", ["Pending", "Failed"])}, fields=["name", "operation", "deadline", "attempts", "last_error"], order_by="deadline asc", limit=10),
		"shr_compliance_pct": round(100 * shr_ok / shr_total, 1) if shr_total else None,
		"amount_at_risk": frappe.db.sql("select coalesce(sum(amount_at_risk),0) from `tabSHA Claim` where status in ('Open','Previewed','Pending Review')")[0][0],
		"referrals_new": q("DHA Referral", {"status": "New"}),
		"unmapped_billed": frappe.db.sql("select count(*) from `tabSHA Claim Line` l join `tabSHA Claim` c on c.name=l.parent where c.status in ('Open','Previewed') and ifnull(l.sha_code,'')='' and ifnull(l.included_in,'')=''")[0][0],
		"errors_24h": q("DHA Transaction Log", {"ok": 0, "creation": (">=", add_to_date(now, hours=-24))}),
	}


@frappe.whitelist(methods=["POST"])
def reset_breaker():
	frappe.only_for(("System Manager", "HMIS Administrator"))
	from hmis.dha.client import reset_breaker as _r

	_r()
	return "ok"


@frappe.whitelist(methods=["POST"])
def process_outbox():
	frappe.only_for(("System Manager", "HMIS Administrator", "HMIS Billing"))
	from hmis.dha.outbox import process

	return process()


@frappe.whitelist(methods=["POST"])
def decide_override(override, approve, notes=None):
	d = frappe.get_doc("DHA Override", override)
	d.check_permission("write")
	d.status = "Approved" if cint(approve) else "Rejected"
	d.decision_notes = notes
	d.save()
	return d.status


@frappe.whitelist(methods=["POST"])
def approve_mapping(mapping):
	d = frappe.get_doc("Terminology Mapping", mapping)
	d.check_permission("write")
	d.status = "Approved"
	d.save()
	return d.status


@frappe.whitelist(methods=["POST"])
def approve_drug_list(name):
	d = frappe.get_doc("Preferred Drug List", name)
	d.check_permission("write")
	d.flags.hmis_approve = True
	d.status = "Approved"
	d.save()
	return d.status


@frappe.whitelist()
def unmapped(code_system="SHA", reference_doctype="Item", limit=100, txt=None):
	"""Worklist for the mapping workbench: masters with no mapping in this system."""
	frappe.has_permission("Terminology Mapping", "read", throw=True)
	meta = frappe.get_meta(reference_doctype)
	title = "item_name" if reference_doctype == "Item" else (meta.title_field or "name")
	cond = "and t.disabled = 0" if meta.has_field("disabled") else ""
	params = {"sys": code_system, "dt": reference_doctype, "lim": int(limit)}
	like = ""
	if txt:
		like = f"and (t.name like %(txt)s or t.`{title}` like %(txt)s)"
		params["txt"] = f"%{txt}%"
	rows = frappe.db.sql(
		f"""select t.name, t.`{title}` as title from `tab{reference_doctype}` t
		where not exists (select 1 from `tabTerminology Mapping` m where m.reference_doctype=%(dt)s and m.local_item=t.name and m.code_system=%(sys)s and m.status!='Retired')
		{cond} {like} order by t.modified desc limit %(lim)s""", params, as_dict=True)
	stats = frappe.db.sql("select code_system, status, count(*) n from `tabTerminology Mapping` group by code_system, status", as_dict=True)
	return {"rows": rows, "stats": stats}
