"""Doc events that connect the clinical flow to DHA. All are no-ops unless the
relevant feature is on."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from hmis.dha.settings import dha, lines, on


def patient_visit_validate(doc, method=None):
	from hmis.dha.payers import validate_visit_payers

	validate_visit_payers(doc)
	if doc.get("emergency") and not doc.get("presentation_time"):
		doc.presentation_time = now_datetime()
	if on("feature_client_registry") and doc.patient and not doc.get("cr_id"):
		doc.cr_id = frappe.db.get_value("Patient", doc.patient, "hmis_cr_id")
		doc.cr_verified = 1 if doc.cr_id else 0


def encounter_on_submit(doc, method=None):
	"""Encounter signed off -> SHR bundle (automatic, not a person's job)."""
	if not on("feature_shr") or not doc.get("hmis_visit"):
		return
	v = frappe.get_doc("Patient Visit", doc.hmis_visit)
	if not v.shr_consent:
		frappe.msgprint(_("SHR consent not taken for this visit: the record will be sent once consent is recorded"), indicator="orange", alert=True)
		return
	from hmis.dha.service import send_shr_bundle

	try:
		send_shr_bundle(v)
	except frappe.ValidationError as e:
		# never block clinical sign-off: show the problem on the visit journey
		frappe.msgprint(str(e), title=_("SHR not sent"), indicator="red")


def inpatient_record_on_update(doc, method=None):
	"""Ward transfer: bed eligibility per scheme, then switch the SHA per-diem."""
	occ = [o for o in (doc.get("inpatient_occupancies") or []) if not cint(o.left)]
	if not occ:
		return
	current = occ[-1]
	sut = frappe.db.get_value("Healthcare Service Unit", current.service_unit, "service_unit_type")
	visit = frappe.db.get_value("Patient Visit", {"patient": doc.patient, "service_type": "INPATIENT", "status": ("not in", ["Completed", "Cancelled"])}, "name", order_by="creation desc")
	if not visit:
		return
	v = frappe.get_doc("Patient Visit", visit)
	if on("feature_bed_eligibility"):
		check_bed(v, sut)
	if on("feature_icu_switch") and v.sha_claim:
		mapping = next((m for m in dha().ward_mappings if m.service_unit_type == sut), None)
		if mapping:
			c = frappe.get_doc("SHA Claim", v.sha_claim)
			if mapping.sha_code not in [r.sha_code for r in c.interventions if r.active]:
				from hmis.dha.service import change_intervention

				res = change_intervention(c.name, mapping.sha_code, current.check_in)
				frappe.msgprint(_("SHA claim: {0} to {1}").format(res["action"].lower(), mapping.sha_code), alert=True)


def on_ip_transfer(adm, old_bed, new_bed):
	"""HMIS Admission bed move: same bed-eligibility and per-diem switch as Inpatient Record."""
	sut = frappe.db.get_value("Healthcare Service Unit", new_bed, "service_unit_type")
	v = frappe.get_doc("Patient Visit", adm.visit)
	if on("feature_bed_eligibility"):
		check_bed(v, sut)
	if on("feature_icu_switch") and v.sha_claim:
		mapping = next((m for m in dha().ward_mappings if m.service_unit_type == sut), None)
		if mapping:
			c = frappe.get_doc("SHA Claim", v.sha_claim)
			if mapping.sha_code not in [r.sha_code for r in c.interventions if r.active]:
				from hmis.dha.service import change_intervention

				res = change_intervention(c.name, mapping.sha_code)
				frappe.msgprint(_("SHA claim: {0} to {1}").format(res["action"].lower(), mapping.sha_code), alert=True)


def check_bed(v, service_unit_type):
	"""Not a hard block by default: SHA pays a general-ward rate; a patient may
	take an upgrade if the difference payer is recorded (Room Upgrade Consent)."""
	if not service_unit_type:
		return
	problems = []
	for r in v.get("payers") or []:
		if r.payer_type not in ("Insurer", "Corporate") or not r.payer_plan or not cint(r.active):
			continue
		plan = frappe.get_cached_doc("HMIS Payer Plan", r.payer_plan)
		allowed = lines(plan.get("allowed_room_types"))
		if allowed and service_unit_type not in allowed:
			problems.append((plan.name, plan.get("room_upgrade_policy") or dha().bed_policy, allowed))
	if not problems:
		return
	if any(p[1] == "Block" for p in problems):
		frappe.throw(_("{0} does not cover room type {1} (allowed: {2})").format(problems[0][0], service_unit_type, ", ".join(problems[0][2])), title=_("Room not eligible"))
	if not frappe.db.exists("Room Upgrade Consent", {"visit": v.name, "service_unit_type": service_unit_type}):
		frappe.throw(_("Room type {0} is not covered by {1}. Record a Room Upgrade Consent (who pays the difference) before allocating this bed.").format(
			service_unit_type, ", ".join(p[0] for p in problems)), title=_("Upgrade consent required"))


def lab_test_before_cancel(doc, method=None):
	"""Cancelling a test after the sample was collected needs a second person's approval."""
	if not on("feature_maker_checker"):
		return
	collected = doc.get("sample") or doc.get("sample_collection") or (doc.get("status") in ("Sample Collected", "Received"))
	if not collected:
		return
	if not frappe.db.exists("DHA Override", {"reference_doctype": "Lab Test", "reference_name": doc.name, "rule_code": "CANCEL_AFTER_SAMPLE", "status": "Approved"}):
		frappe.throw(_("Sample already collected: request a 'CANCEL_AFTER_SAMPLE' override and have it approved by another user"), title=_("Approval required"))


def patient_validate(doc, method=None):
	if doc.get("hmis_id_number") and (doc.get("hmis_id_type") or "National ID") == "National ID":
		from hmis.engine.dha_rules import valid_national_id

		if on("feature_client_registry") and not valid_national_id(doc.hmis_id_number):
			frappe.throw(_("National ID must be 6 to 9 digits"))
	if doc.get("mobile") and on("feature_client_registry"):
		from hmis.engine.dha_rules import normalise_kenyan_phone

		norm = normalise_kenyan_phone(doc.mobile)
		if norm:
			doc.mobile = norm
		elif doc.mobile.startswith(("+254", "254", "07", "01")):
			frappe.throw(_("{0} is not a valid Kenyan mobile number (+2547… or +2541…)").format(doc.mobile))
