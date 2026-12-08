"""Payer outcomes: payment, short payment, rejection, appeal, move to cash,
and the reason-coded review (finance proposes → management / medical confirm
→ doctor accepts or disputes → applied)."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime, nowdate

from hmis.engine import doctor_share as S
from hmis.share import policy as P
from hmis.share.accrual import _negative


def _lines(source_doctype, source_name, payer_key=None, payer_type=None):
	f = {"source_doctype": source_doctype, "source_name": source_name, "is_adjustment": 0, "state": ["not in", ["Reversed"]], "payer_type": ["!=", "Cash"]}
	if payer_key:
		f["payer_key"] = payer_key
	if payer_type:
		f["payer_type"] = payer_type
	return frappe.get_all("HMIS Share Line", filters=f, fields=["*"])


@frappe.whitelist(methods=["POST"])
def record_payer_outcome(source_doctype, source_name, billed, approved=None, paid=None, payer_key=None, payer_type=None, reason_code=None, outcome=None):
	"""Record what a payer did with a bill (or claim) portion.

	paid: money received → realises collection-basis lines (and re-releases after a successful appeal)
	approved < billed with a reason → a review is opened for the shortfall
	"""
	frappe.only_for(("HMIS Billing", "HMIS Share Approver", "System Manager"))
	billed = Decimal(str(billed or 0))
	lines = _lines(source_doctype, source_name, payer_key, payer_type)
	if not lines:
		frappe.throw(_("No doctor share lines for this bill and payer"))
	result = {}
	if paid not in (None, ""):
		frac = Decimal(1) if not billed else max(Decimal(0), min(Decimal(1), Decimal(str(paid)) / billed))
		for ln in lines:
			collected = S.m(Decimal(str(ln.billed_amount or 0)) * frac)
			real = S.realised(ln.trigger, Decimal(str(ln.gross_share)), Decimal(str(ln.billed_amount or 0)), collected) if ln.evidence_ok else S.m(0)
			state = ln.state if ln.state in ("Held", "Paid") else S.state_for(ln.trigger, real, Decimal(str(ln.gross_share)), bool(ln.evidence_ok), False,
				Decimal(str(ln.paid_amount or 0)))
			frappe.db.set_value("HMIS Share Line", ln.name, {"collected_amount": float(collected), "realised_amount": float(max(real, Decimal(str(ln.realised_amount or 0))
				if ln.trigger != S.COLLECTION else real)), "state": state})
		# appeal paid: re-release earlier doctor-caused recoveries on these lines
		for neg in frappe.get_all("HMIS Share Line", filters={"adjusts": ["in", [ln.name for ln in lines]], "is_adjustment": 1, "gross_share": ["<", 0],
			"reason_code": ["is", "set"]}, fields=["*"]):
			if not frappe.db.exists("HMIS Share Line", {"adjusts": neg.name}):
				d = frappe.get_doc("HMIS Share Line", _negative(frappe._dict(neg), -flt(neg.gross_share), _("Paid on appeal: re-released")))
				d.db_set("adjusts", neg.name)
		result["paid"] = float(paid)
	if approved not in (None, "") and Decimal(str(approved)) < billed:
		if not reason_code:
			frappe.throw(_("Give a rejection reason code"))
		out = outcome or ("Rejected" if Decimal(str(approved)) == 0 else "Short Paid")
		r = frappe.get_doc({"doctype": "HMIS Share Review", "source_doctype": source_doctype, "source_name": source_name, "payer_key": payer_key or lines[0].payer_key,
			"payer_type": payer_type or lines[0].payer_type, "billed_amount": float(billed), "approved_amount": float(approved), "outcome": out,
			"reason_code": reason_code, "status": "Proposed", "proposed_by": frappe.session.user, "affected_lines": "\n".join(ln.name for ln in lines)})
		r.insert(ignore_permissions=True)
		result["review"] = r.name
	return result


def _policy_for(review):
	ln = frappe.get_doc("HMIS Share Line", review.affected_lines.split("\n")[0])
	return P.resolve(ln.company, ln.practitioner)[0], ln.company


@frappe.whitelist(methods=["POST"])
def confirm(review, as_role=None, reason_code=None):
	"""Management (HMIS Share Approver) and, for a joint panel, the medical team (HMIS Medical Director) confirm."""
	r = frappe.get_doc("HMIS Share Review", review)
	if r.status not in ("Proposed", "Confirmed", "Disputed"):
		frappe.throw(_("Review is {0}").format(r.status))
	roles = set(frappe.get_roles())
	if reason_code and reason_code != r.reason_code:
		r.reason_code = reason_code
		r.confirmed_management = r.confirmed_medical = None
	if as_role == "medical" or ("HMIS Medical Director" in roles and as_role != "management"):
		if "HMIS Medical Director" not in roles and "System Manager" not in roles:
			frappe.throw(_("Only the medical team can confirm as medical"), frappe.PermissionError)
		r.confirmed_medical = frappe.session.user
	else:
		if not roles & {"HMIS Share Approver", "System Manager"}:
			frappe.throw(_("Only management can confirm"), frappe.PermissionError)
		r.confirmed_management = frappe.session.user
	if r.proposed_by and frappe.session.user == r.proposed_by and frappe.session.user != "Administrator":
		frappe.throw(_("The person who proposed the reason cannot confirm it"))
	pol, _company = _policy_for(r)
	joint = pol.get("rejection_decision") == "Joint panel"
	r.cause = frappe.db.get_value("HMIS Rejection Reason", r.reason_code, "cause")
	r.decision = S.rejection_action(S.ReasonCode(r.reason_code, r.cause))
	ready = r.confirmed_management and (r.confirmed_medical or not joint)
	r.status = "Confirmed"
	r.flags.ignore_permissions = True
	r.save()
	if ready:
		_notify(r, pol)
	return r.status


def _notify(r, pol):
	from hmis.ip import comms

	days = int(pol.get("dispute_days") or 30)
	r.db_set({"status": "Notified", "notified_on": nowdate(), "dispute_deadline": add_days(nowdate(), days)})
	if r.decision == "Absorb":
		r.db_set({"status": "Accepted", "doctor_response": ""})  # nothing to dispute: the hospital absorbs it
		apply(r.name)
		return
	pracs = {frappe.db.get_value("HMIS Share Line", n, "practitioner") for n in r.affected_lines.split("\n")}
	for p in pracs:
		user = frappe.db.get_value("Healthcare Practitioner", p, "user_id")
		mobile, email = comms.user_contacts(user) if user else (None, None)
		text = _("{0}: {1} share adjustment on {2} ({3}). Accept or dispute by {4}.").format(r.name, r.outcome, r.source_name,
			(frappe.db.get_value("HMIS Rejection Reason", r.reason_code, "description") or r.reason_code), r.dispute_deadline)
		if email:
			comms.send_email(email, _("Doctor share review {0}").format(r.name), text, ("HMIS Share Review", r.name))
		if mobile:
			comms.send_sms(mobile, text, ("HMIS Share Review", r.name))
		if user:
			comms.event("share_review", text, [user], ("HMIS Share Review", r.name))


@frappe.whitelist(methods=["POST"])
def respond(review, accept, comment=None):
	"""The doctor accepts or disputes."""
	r = frappe.get_doc("HMIS Share Review", review)
	if r.status != "Notified":
		frappe.throw(_("Review is {0}").format(r.status))
	prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
	pracs = {frappe.db.get_value("HMIS Share Line", n, "practitioner") for n in r.affected_lines.split("\n")}
	if prac not in pracs:
		frappe.throw(_("Only the doctor concerned can respond"), frappe.PermissionError)
	r.db_set({"status": "Accepted" if cint(accept) else "Disputed", "doctor_response": "Accepted" if cint(accept) else "Disputed", "doctor_comment": comment})
	if cint(accept):
		apply(r.name)
	return r.status


def apply(review):
	"""Create the adjustment (Adjust) or note the absorption (Absorb)."""
	r = frappe.get_doc("HMIS Share Review", review)
	if r.status not in ("Accepted", "Notified") or r.applied_on:
		return
	pol, _company = _policy_for(r)
	if not S.decision_effective(r.status, getdate(r.notified_on) if r.notified_on else None, getdate(), int(pol.get("dispute_days") or 30)):
		return
	billed, approved = Decimal(str(r.billed_amount or 0)), Decimal(str(r.approved_amount or 0))
	for n in r.affected_lines.split("\n"):
		ln = frappe.get_doc("HMIS Share Line", n)
		if r.decision == "Absorb":
			ln.db_set("note", ((ln.note or "") + _("\nPayer {0}: absorbed by the hospital ({1})").format(r.outcome.lower(), r.reason_code)).strip())
			continue
		delta = S.short_payment_delta(Decimal(str(ln.gross_share)), billed, approved)
		if ln.trigger == S.COLLECTION and not flt(ln.paid_amount):
			# not paid yet: the share simply follows what the payer accepted
			new_gross = S.m(Decimal(str(ln.gross_share)) + delta)
			ln.db_set({"gross_share": float(new_gross), "realised_amount": float(min(Decimal(str(ln.realised_amount or 0)), new_gross)),
				"reason_code": r.reason_code, "review": r.name})
			continue
		_negative(ln, float(delta), _("{0}: {1}").format(r.outcome, r.reason_code), r.name, r.reason_code)
	r.db_set({"status": "Applied", "applied_on": now_datetime()})


def apply_due():
	"""Scheduler: decisions whose dispute window passed without a response."""
	for r in frappe.get_all("HMIS Share Review", filters={"status": "Notified", "dispute_deadline": ["<", nowdate()]}, pluck="name"):
		apply(r)


@frappe.whitelist(methods=["POST"])
def resolve_dispute(review, absorb=0, reason_code=None):
	"""Panel decision on a dispute: absorb, or re-propose with another reason."""
	frappe.only_for(("HMIS Share Approver", "System Manager"))
	r = frappe.get_doc("HMIS Share Review", review)
	if r.status != "Disputed":
		frappe.throw(_("Review is not disputed"))
	if cint(absorb):
		r.db_set({"decision": "Absorb", "status": "Accepted"})
		apply(r.name)
	else:
		r.db_set({"reason_code": reason_code or r.reason_code, "status": "Proposed", "confirmed_management": None, "confirmed_medical": None,
			"proposed_by": frappe.session.user})
	return frappe.db.get_value("HMIS Share Review", review, "status")


@frappe.whitelist(methods=["POST"])
def move_to_cash(source_doctype, source_name, payer_key=None, payer_type=None):
	"""Rejected portion paid by the patient: insurance accrual reversed, cash share re-triggered."""
	frappe.only_for(("HMIS Billing", "HMIS Share Approver", "System Manager"))
	made = []
	for ln in _lines(source_doctype, source_name, payer_key, payer_type):
		pol = P.resolve(ln.company, ln.practitioner)[0]
		if flt(ln.paid_amount):
			_negative(frappe._dict(ln), -flt(ln.paid_amount), _("Moved to cash"))
		frappe.db.set_value("HMIS Share Line", ln.name, {"state": "Reversed", "realised_amount": 0, "note": _("Moved to cash")})
		d = frappe.copy_doc(frappe.get_doc("HMIS Share Line", ln.name))
		d.update({"payer_type": "Cash", "payer_key": "cash", "trigger": S.trigger_for(pol, "Cash"), "collected_amount": 0, "realised_amount": 0,
			"paid_amount": 0, "state": "Accrued", "payout": None, "adjusts": ln.name, "note": _("Re-triggered on cash after payer rejection")})
		if d.trigger in (S.BILLING, S.CLAWBACK):
			d.realised_amount, d.state = d.gross_share, "Payable" if d.evidence_ok else "Accrued"
		d.insert(ignore_permissions=True)
		made.append(d.name)
	return made


RECOVER = ("Recover", "Recover automatically")


def _source_lines(source_doctype, source_name):
	return frappe.get_all("HMIS Share Line", filters={"source_doctype": source_doctype, "source_name": source_name, "is_adjustment": 0,
		"state": ["not in", ["Reversed"]]}, fields=["*"])


def _open_bad_debt_review(source_doctype, source_name, lines, reason_code, note=None):
	if frappe.db.exists("HMIS Share Review", {"source_doctype": source_doctype, "source_name": source_name, "outcome": "Bad Debt",
		"status": ["not in", ["Applied", "Cancelled"]]}):
		return None
	billed = sum(flt(ln.billed_amount) for ln in lines)
	r = frappe.get_doc({"doctype": "HMIS Share Review", "source_doctype": source_doctype, "source_name": source_name, "payer_key": lines[0].payer_key,
		"payer_type": lines[0].payer_type, "billed_amount": billed, "approved_amount": 0, "outcome": "Bad Debt", "reason_code": reason_code,
		"status": "Proposed", "proposed_by": frappe.session.user, "affected_lines": "\n".join(ln.name for ln in lines)})
	if note and r.meta.has_field("comment"):
		r.comment = note
	r.insert(ignore_permissions=True)
	return r.name


def _write_off(lines, note):
	for ln in lines:
		if "Bad debt" not in (ln.note or ""):
			frappe.db.set_value("HMIS Share Line", ln.name, "note", ((ln.note or "") + "\n" + note).strip())


def _recover(lines, note):
	made = []
	for ln in lines:
		if flt(ln.paid_amount) and not frappe.db.exists("HMIS Share Line", {"adjusts": ln.name, "note": ["like", "Bad debt%"]}):
			made.append(_negative(frappe._dict(ln), -flt(ln.paid_amount), note))
		elif not flt(ln.paid_amount) and ln.state in ("Accrued", "Payable"):
			# not paid out yet: nothing to recover, just stop it becoming payable
			frappe.db.set_value("HMIS Share Line", ln.name, {"state": "Held", "note": ((ln.note or "") + "\n" + note).strip()})
	return made


def bad_debt():
	"""Scheduler: bills still unpaid after the policy's bad-debt days.

	Policy bad_debt_action: Write off (hospital bears it) | Recover automatically (recover the doctor's paid share)
	| Review manually (open a Bad Debt review that finance / management decide like a rejection).
	"""
	seen = set()
	for ln in frappe.get_all("HMIS Share Line", filters={"source_doctype": "Sales Invoice", "is_adjustment": 0, "state": ["in", ["Paid", "Payable", "Accrued"]]},
		fields=["source_name", "company", "practitioner", "posting_date"]):
		key = (ln.source_name, ln.practitioner)
		if key in seen:
			continue
		seen.add(key)
		pol = P.resolve(ln.company, ln.practitioner)[0]
		days, action = int(pol.get("bad_debt_days") or 0), pol.get("bad_debt_action") or "Write off"
		if not days or (getdate() - getdate(ln.posting_date)).days < days:
			continue
		if flt(frappe.db.get_value("Sales Invoice", ln.source_name, "outstanding_amount")) <= 0.005:
			continue
		lines = [x for x in _source_lines("Sales Invoice", ln.source_name) if x.practitioner == ln.practitioner]
		note = "Bad debt: bill unpaid after {0} days".format(days)
		if action in RECOVER:
			_recover([x for x in lines if x.trigger in (S.BILLING, S.CLAWBACK)], note)
		elif action == "Review manually":
			_open_bad_debt_review("Sales Invoice", ln.source_name, lines, "BAD-DEBT-RECOVER", note)
		else:
			_write_off([x for x in lines if x.trigger in (S.BILLING, S.CLAWBACK)], note + " - written off by the hospital")


@frappe.whitelist(methods=["POST"])
def raise_bad_debt(source_doctype, source_name, action="Review", reason=None):
	"""Manual intervention on an unpaid bill, whatever the policy says.

	action: Review (open a Bad Debt review) | Recover (recover paid shares now) | Write off (hospital absorbs).
	"""
	def need(roles):
		if frappe.session.user != "Administrator" and not set(frappe.get_roles()) & set(roles):
			frappe.throw(_("Not permitted"), frappe.PermissionError)

	need(("HMIS Billing", "HMIS Share Approver", "System Manager"))
	lines = _source_lines(source_doctype, source_name)
	if not lines:
		frappe.throw(_("No doctor share lines for this bill"))
	note = "Bad debt (manual): " + (reason or _("marked by {0}").format(frappe.session.user))
	if action == "Review":
		return {"review": _open_bad_debt_review(source_doctype, source_name, lines, "BAD-DEBT-RECOVER", note)}
	if action == "Recover":
		need(("HMIS Share Approver", "System Manager"))
		return {"recovered": _recover(lines, note)}
	if action == "Write off":
		need(("HMIS Share Approver", "System Manager"))
		_write_off(lines, note + " - written off by the hospital")
		return {"written_off": [ln.name for ln in lines]}
	frappe.throw(_("Unknown action {0}").format(action))
