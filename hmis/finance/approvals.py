"""Approvals for money actions, decided at the desk, by SMS code, by WhatsApp poll, by an auto rule or on timeout.

Every request type (Credit Limit, Discount, Refund, Split, Reversal, Return, Fee Waiver, Write Off) uses the
bands in HMIS Approver Rule. Each band can auto-approve small amounts, time out (escalate, approve or
reject) and send a WhatsApp poll with its own reply options (Approve, Reject, Approve 50%, Need Info ...).
Switches: SMS / e-mail / OTP in HMIS IP Settings, WhatsApp in HMIS Finance Settings, per band on the rule.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime

from hmis.engine import finance as F
from hmis.engine import inpatient as I
from hmis.finance import common as C


# --------------------------------------------------------------------------- bands


def _band(rule_name):
	if not rule_name or not frappe.db.exists("HMIS Approver Rule", rule_name):
		return None, list(F.DEFAULT_OPTIONS)
	r = frappe.get_cached_doc("HMIS Approver Rule", rule_name)
	opts = [F.Option(o.label, o.action, flt(o.percent)) for o in (r.get("options") or [])] or list(F.DEFAULT_OPTIONS)
	band = F.Band(flt(r.min_amount), flt(r.max_amount), flt(r.get("auto_approve_below")), cint(r.get("timeout_minutes")), r.get("on_timeout") or "Wait", opts)
	return band, opts


def match_rule(request_type, amount, company):
	"""(rule name, approvers) for this request; approvers exclude the requester (maker-checker)."""
	rules = frappe.get_all("HMIS Approver Rule", filters={"request_type": request_type, "enabled": 1}, fields=["name", "company", "min_amount", "max_amount",
		"auto_approve_below"], order_by="min_amount asc")
	amt = flt(amount)
	for r in rules:
		if r.company and company and r.company != company:
			continue
		if amt >= flt(r.min_amount) and (not flt(r.max_amount) or amt <= flt(r.max_amount)):
			users = frappe.get_all("HMIS User Link", filters={"parent": r.name, "parenttype": "HMIS Approver Rule", "parentfield": "approvers"}, pluck="user")
			people = [u for u in users if u != C.actor()]
			if not people and not (flt(r.auto_approve_below) and amt < flt(r.auto_approve_below)):
				raise I.RuleStop("The only designated approver is the requester; add another approver for this band")
			return r.name, people
	raise I.RuleStop(f"No approver is designated for a {request_type} of {amt:,.2f}")


# --------------------------------------------------------------------------- request


def request(request_type, amount, reason, company=None, patient=None, admission=None, reference=None, charge=None, target=None, adjust_doctor_share=0):
	"""Create an approval request; returns the request document (status Approved at once when an auto rule applies)."""
	try:
		rule, approvers = match_rule(request_type, amount, company)
	except I.RuleStop as e:
		frappe.throw(str(e), title=_("No approver"))
	req = frappe.get_doc({"doctype": "HMIS Approval Request", "request_type": request_type, "admission": admission, "patient": patient, "company": company,
		"amount": flt(amount), "reason": reason, "charge": charge, "target": target, "requested_by": C.actor(), "approvers": "\n".join(approvers),
		"status": "Pending", "adjust_doctor_share": cint(adjust_doctor_share), "rule": rule,
		"reference_doctype": reference[0] if reference else None, "reference_name": reference[1] if reference else None})
	req.insert(ignore_permissions=True)
	band, _o = _band(rule)
	if F.auto_decision(band, amount) == F.APPROVE:
		_finish(req, "Approved", flt(amount), None, "Auto Rule", _("Below the auto-approval limit of the rule"))
		return req
	send(req, approvers)
	return req


def send(req, approvers):
	"""Notify approvers on every switched-on channel; returns the OTP when codes are on."""
	from hmis.ip import comms
	from hmis.ip.settings import flag

	code = comms.new_otp(req) if flag("approval_by_otp") else None
	text = _("{0} request {1}: {2} for {3}. Reason: {4}.").format(req.request_type, req.name, frappe.format_value(req.amount, {"fieldtype": "Currency"}),
		req.patient or "-", req.reason)
	sms_text = text + (" " + _("Approval code: {0}").format(code) if code else "")
	band, opts = _band(req.rule)
	use_wa = bool(req.rule and cint(frappe.db.get_value("HMIS Approver Rule", req.rule, "whatsapp_poll")) and cint(C.settings().whatsapp_enabled))
	sent_ids = []
	for u in approvers:
		mobile, email = comms.user_contacts(u)
		if flag("approval_by_sms") and mobile:
			comms.send_sms(mobile, sms_text, ("HMIS Approval Request", req.name))
		if flag("approval_by_email") and email:
			comms.send_email(email, _("Approval needed: {0}").format(req.name), sms_text, ("HMIS Approval Request", req.name))
		if use_wa and mobile:
			from hmis.finance import whatsapp

			secret = C.site_secret()
			choices = [(F.reply_id(secret, req.name, i), o.label) for i, o in enumerate(opts)]
			mid = whatsapp.send_poll(mobile, text + "\n" + _("Tap an option, or reply with {0} and the option number").format(req.name), choices,
				ref=("HMIS Approval Request", req.name), header=_("Approval needed"))
			if mid:
				sent_ids.append(mid)
		comms.event("approval_request", text, [u], ("HMIS Approval Request", req.name))
	if sent_ids:
		req.db_set("wa_message_ids", "\n".join(filter(None, [req.get("wa_message_ids")] + sent_ids)))
	return code


# --------------------------------------------------------------------------- decisions


def decide(request_name, approve, otp=None, note=None):
	"""Desk decision (with the SMS code when codes are on)."""
	from hmis.ip import comms
	from hmis.ip.settings import flag

	req = frappe.get_doc("HMIS Approval Request", request_name)
	user = frappe.session.user
	_check_decider(req, user)
	channel = "Desk"
	if cint(approve) and flag("approval_by_otp"):
		comms.check_otp(req, otp)
		channel = "SMS Code"
	return _finish(req, "Approved" if cint(approve) else "Rejected", flt(req.amount) if cint(approve) else 0, user, channel, note)


def decide_option(request_name, index, user, channel="WhatsApp", note=None):
	"""A reply option chosen by an approver (WhatsApp button / list / typed number)."""
	req = frappe.get_doc("HMIS Approval Request", request_name)
	_check_decider(req, user)
	_b, opts = _band(req.rule)
	if not 0 <= index < len(opts):
		frappe.throw(_("Unknown option"))
	status, amount = C.guard(F.apply_option, opts[index], req.amount)
	if status == "Pending":  # Need Info
		req.add_comment("Comment", _("{0} asked for more information ({1})").format(user, channel))
		from hmis.ip import comms

		comms.event("approval_info", _("{0}: the approver needs more information").format(req.name), [req.requested_by], ("HMIS Approval Request", req.name))
		return "Pending"
	return _finish(req, status, float(amount), user, channel, note or _("Option: {0}").format(opts[index].label))


def _check_decider(req, user):
	if req.status != "Pending":
		frappe.throw(_("Request is already {0}").format(req.status))
	if user not in (req.approvers or "").split("\n"):
		frappe.throw(_("You are not a designated approver for this request"), frappe.PermissionError)
	if user == req.requested_by:
		frappe.throw(_("The requester cannot approve their own request"))


def _finish(req, status, approved_amount, user, channel, note):
	req.db_set({"status": status, "decided_by": user, "decided_on": now_datetime(), "decision_note": note, "otp_hash": None,
		"approved_amount": approved_amount, "decision_channel": channel})
	req.reload()
	if status == "Approved":
		_apply(req)
	_resume_reference(req)
	from hmis.ip import comms

	comms.event("approval_decided", f"{req.name} {req.status}", [req.requested_by], ("HMIS Approval Request", req.name))
	return req.status


def _apply(req):
	"""What an approval changes by itself (inpatient bill items); documents waiting on it are resumed separately."""
	from hmis.ip import billing as BL

	amount = flt(req.approved_amount) or flt(req.amount)
	if req.request_type == "Credit Limit" and req.admission:
		cur = flt(frappe.db.get_value("HMIS Admission", req.admission, "credit_limit"))
		frappe.db.set_value("HMIS Admission", req.admission, "credit_limit", cur + amount)
		frappe.get_doc("HMIS Admission", req.admission).add_comment("Info", _("Credit limit raised by {0} ({1})").format(amount, req.name))
	elif req.request_type == "Discount" and req.charge:
		c = frappe.get_doc("HMIS IP Charge", req.charge)
		if amount > flt(c.cash_share) + flt(c.discount_amount):
			frappe.throw(_("A discount cannot exceed the patient's share of the line; payer shares are never discounted"))
		c.db_set({"discount_amount": flt(c.discount_amount) + amount,
			"discount_adjusts_doctor_share": cint(req.get("adjust_doctor_share")) or cint(c.get("discount_adjusts_doctor_share"))})
		BL.recompute_charge(c.name)
	elif req.request_type == "Split" and req.charge:
		frappe.db.set_value("HMIS IP Charge", req.charge, "payer_override", req.target)
		BL.recompute_charge(req.charge)
	elif req.request_type == "Fee Waiver" and req.reference_doctype == "Patient Visit":
		frappe.db.set_value("Patient Visit", req.reference_name, "consultation_fee_status", "Waived")


def _resume_reference(req):
	if req.reference_doctype in ("HMIS Refund", "HMIS Return") and req.reference_name:
		doc = frappe.get_doc(req.reference_doctype, req.reference_name)
		C.as_system(doc.on_approval, req)


# --------------------------------------------------------------------------- timeouts


def process_timeouts():
	"""Scheduler (every 5 minutes): escalate, approve or reject pending requests whose band times out."""
	for r in frappe.get_all("HMIS Approval Request", filters={"status": "Pending", "rule": ("is", "set")}, fields=["name", "rule", "creation", "escalated"]):
		band, _o = _band(r.rule)
		if not band or not band.timeout_minutes:
			continue
		age = (now_datetime() - get_datetime(r.creation)).total_seconds() / 60 - band.timeout_minutes * cint(r.escalated)
		escalate_to = frappe.get_all("HMIS User Link", filters={"parent": r.rule, "parenttype": "HMIS Approver Rule", "parentfield": "escalate_to"}, pluck="user")
		action = F.timeout_action(band, age, bool(escalate_to))
		if not action:
			continue
		req = frappe.get_doc("HMIS Approval Request", r.name)
		if action == "Escalate":
			current = (req.approvers or "").split("\n")
			new = [u for u in escalate_to if u not in current and u != req.requested_by]
			req.db_set({"approvers": "\n".join(current + new), "escalated": cint(req.escalated) + 1})
			req.add_comment("Info", _("No decision in {0} minutes: escalated to {1}").format(band.timeout_minutes, ", ".join(new) or _("the same approvers")))
			send(req, new or current)
		else:
			C.as_system(_finish, req, "Approved" if action == F.APPROVE else "Rejected", flt(req.amount) if action == F.APPROVE else 0, None, "Timeout",
				_("No decision within {0} minutes").format(band.timeout_minutes))
