"""Inpatient money: advance rules, the charge ledger, room and automatic
charges, the money gate, approvals (credit, discount, refund, split), the
interim bill and refunds."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime, nowdate

from hmis.engine import inpatient as I
from hmis.engine import multipayer as MP
from hmis.ip import comms
from hmis.ip.settings import flag, ip, num

KIND = {"SHA": MP.SHA, "Insurer": MP.INSURER, "Corporate": MP.CORPORATE, "Cash": MP.CASH}


class GateBlocked(frappe.ValidationError):
	pass


# ------------------------------------------------------------------ payers
def _visit(adm):
	return frappe.get_doc("Patient Visit", adm.visit) if adm.visit else None


def payers_for(adm):
	"""Engine payers from the visit's payer chain (or its single payer type)."""
	v = _visit(adm)
	if not v:
		return []
	rows = [r for r in (v.get("payers") or []) if cint(r.active)]
	if rows:
		out = []
		for r in rows:
			out.append(MP.Payer(f"{r.payer_type}:{r.payer_plan or r.idx}", KIND[r.payer_type], r.payer_plan or r.payer_type,
				credit_limit=flt(r.credit_limit) or None, credit_used=flt(r.credit_used), covers_prior_copay=bool(cint(r.covers_prior_copay))))
		return out
	if v.payer_type and v.payer_type != "Cash":
		kind = MP.INSURER if v.payer_type == "Insurance" else MP.CORPORATE
		return [MP.Payer(f"{'Insurer' if kind == MP.INSURER else 'Corporate'}:{v.payer_plan or 'plan'}", kind, v.payer_plan or v.payer_type)]
	return []


def payer_kind(adm):
	p = payers_for(adm)
	return p[0].kind if p else MP.CASH


def _price(item_code, rate=None):
	if rate not in (None, ""):
		return flt(rate)
	from hmis.utils.orders import price_for

	pl = frappe.db.get_single_value("Selling Settings", "selling_price_list")
	return flt(price_for(item_code, pl)) or flt(frappe.db.get_value("Item", item_code, "standard_rate"))


def shares(adm, item_code, qty, rate, override=None, copay_pct=0, copay_amount=0, discount=0):
	"""(payer_share, cash_share, payer_key) for one line under the visit's contracts."""
	amount = MP.m(Decimal(str(flt(qty) * flt(rate))))
	chain = payers_for(adm)
	payer_share, key = Decimal(0), "cash"
	if override:
		if override.lower().startswith("cash"):
			payer_share, key = Decimal(0), "cash"
		else:
			payer_share, key = amount, override
	elif chain:
		v = _visit(adm)
		line = MP.BillLine("x", item_code, flt(qty), flt(rate))
		try:
			from hmis.dha.payers import build_payers

			payers = build_payers(v, [line]) if any(p.kind == MP.SHA for p in chain) else chain
		except Exception:
			payers = chain
		out = MP.split([line], payers)
		for a in out.by_line("x"):
			if a.payer != "cash" and not a.payer.lower().startswith("cash"):
				payer_share += a.amount
				key = key if key != "cash" else a.payer
	cash = amount - payer_share
	copay = max(MP.m(Decimal(str(copay_amount or 0))), MP.m(amount * Decimal(str(copay_pct or 0)) / 100))
	if copay > cash:
		payer_share -= copay - cash
		cash = copay
	cash = max(Decimal(0), cash - MP.m(Decimal(str(discount or 0))))
	return payer_share, cash, key


# ------------------------------------------------------------------ purse and gate
def deposits_total(adm_name):
	r = frappe.db.sql("""select coalesce(sum(case when deposit_type='Deposit' then amount else -amount end), 0)
		from `tabHMIS Deposit` where admission=%s and docstatus=1""", adm_name)
	return flt(r[0][0]) if r else 0


def cash_billed(adm_name):
	return flt(frappe.db.sql("select coalesce(sum(cash_share),0) from `tabHMIS IP Charge` where admission=%s and status='Active'", adm_name)[0][0])


def purse(adm):
	return I.Purse(Decimal(str(deposits_total(adm.name))), Decimal(str(flt(adm.credit_limit))), Decimal(str(cash_billed(adm.name))), num("warn_at_pct", 80))


def gate(adm, item_code, qty=1, rate=None, emergency=None):
	"""Can this order go to its department now?"""
	from hmis.ip.admission import emergency_window_open

	if not flag("money_gate_enabled"):
		return I.GateResult(True, "Released", "Money gate is off")
	rate = _price(item_code, rate)
	ps, cs, _key = shares(adm, item_code, qty, rate)
	em = emergency_window_open(adm) if emergency is None else bool(emergency)
	res = I.money_gate(flt(qty) * rate, ps, purse(adm), emergency=em)
	if not res.released and ps == 0 and payers_for(adm):
		# a payer exists but did not cover: usually a missing preauth or an excluded item
		res.reason += _(" (the payer did not cover this item: check preauth or contract)")
	return res


def check_or_throw(adm, item_code, qty=1, rate=None, what=None):
	res = gate(adm, item_code, qty, rate)
	if not res.released:
		_notify_billing(adm, item_code, res)
		raise GateBlocked(_("{0} is waiting for money: {1}. Collect an advance, raise the credit limit, or get the preauth approved.").format(
			what or item_code, res.reason))
	if res.warn:
		_notify_billing(adm, item_code, res)
	return res


def _notify_billing(adm, item_code, res):
	users = [u for u in frappe.get_all("Has Role", filters={"role": "HMIS Billing", "parenttype": "User"}, pluck="parent") if u not in ("Administrator", "Guest")][:20]
	comms.event("money_gate", f"{adm.name} {adm.patient_name}: {item_code} {res.state} {res.reason or res.warn or ''}", users, ("HMIS Admission", adm.name))


# ------------------------------------------------------------------ charges
def post_charge(adm, item_code, qty=1, rate=None, source="Manual", ref=None, room_type=None, service_date=None, gated=True, note=None):
	if cint(adm.bill_locked):
		frappe.throw(_("The bill for {0} is locked; use a credit note").format(adm.name))
	rate = _price(item_code, rate)
	state = None
	if gated:
		state = check_or_throw(adm, item_code, qty, rate).state
	ps, cs, key = shares(adm, item_code, qty, rate)
	c = frappe.get_doc({
		"doctype": "HMIS IP Charge", "admission": adm.name, "patient": adm.patient, "item_code": item_code, "qty": flt(qty), "rate": rate,
		"amount": flt(qty) * rate, "source": source, "room_type": room_type, "service_date": service_date or nowdate(),
		"reference_doctype": ref[0] if ref else None, "reference_name": ref[1] if ref else None,
		"payer_share": float(ps), "cash_share": float(cs), "payer_key": key, "gate_state": state, "note": note,
	})
	c.insert(ignore_permissions=True)
	refresh_totals(adm.name)
	return c.name


def reverse_charge(charge, reason):
	c = frappe.get_doc("HMIS IP Charge", charge)
	if cint(frappe.db.get_value("HMIS Admission", c.admission, "bill_locked")):
		frappe.throw(_("The bill is locked; use a credit note"))
	c.db_set({"status": "Reversed", "note": ((c.note or "") + f"\nReversed: {reason}").strip()})
	from hmis.lab.requests import ip_charge_update

	ip_charge_update(c)  # a reversed lab order cancels its lab request / test
	refresh_totals(c.admission)


def recompute_charge(charge):
	c = frappe.get_doc("HMIS IP Charge", charge)
	adm = frappe.get_doc("HMIS Admission", c.admission)
	ps, cs, key = shares(adm, c.item_code, c.qty, c.rate, c.payer_override, c.manual_copay_pct, c.manual_copay_amount, c.discount_amount)
	c.db_set({"payer_share": float(ps), "cash_share": float(cs), "payer_key": key, "amount": flt(c.qty) * flt(c.rate)})
	refresh_totals(c.admission)


def refresh_totals(adm_name):
	total = flt(frappe.db.sql("select coalesce(sum(amount),0) from `tabHMIS IP Charge` where admission=%s and status='Active'", adm_name)[0][0])
	frappe.db.set_value("HMIS Admission", adm_name, {"running_total": total, "deposits": deposits_total(adm_name)}, update_modified=False)


# ------------------------------------------------------------------ advance rules
def apply_advance_rule(adm):
	rules = frappe.get_all("HMIS Advance Rule", filters={"enabled": 1}, fields=["visit_type", "room_type", "payer_kind", "company", "amount", "credit_limit"])
	rules = [r for r in rules if not r.company or r.company == adm.company]
	amount, credit = I.advance_due(rules, adm.visit_type, adm.room_type or adm.requested_room_type, payer_kind(adm))
	adm.advance_required = float(amount)
	if not flt(adm.credit_limit) and credit:
		adm.credit_limit = float(credit)


# ------------------------------------------------------------------ room and automatic charges
def _room_item(room_type):
	pol = frappe.db.get_value("HMIS Room Charge Policy", {"room_type": room_type, "enabled": 1}, ["room_item", "room_rate"], as_dict=True)
	if pol and pol.room_item:
		return pol.room_item, pol.room_rate
	r = frappe.db.get_value("Healthcare Service Unit Type", room_type, ["item", "rate", "is_billable"], as_dict=True)
	if r and cint(r.is_billable) and r.item:
		return r.item, r.rate
	return None, None


def post_room_charges(adm, until=None):
	"""Bring room and automatic charges up to date (idempotent: posts only the difference)."""
	if adm.status not in ("Admitted", "Discharge Initiated", "Ready for Billing") or cint(adm.bill_locked):
		return []
	until = get_datetime(until) if until else now_datetime()
	stays = [I.Stay(h.room_type, get_datetime(h.start), get_datetime(h.end) if h.end else None) for h in adm.bed_history if h.room_type and h.start]
	if not stays:
		return []
	s = ip()
	half = cint(s.half_day_after_hour) if s.half_day_after_hour not in (None, "") else None
	dis = cint(s.discharge_half_day_before_hour) if s.discharge_half_day_before_hour else None
	days = I.charge_days(stays, until, s.charge_day_boundary or "Midnight", half, dis)
	posted = []
	for room, n in days.items():
		item, rate = _room_item(room)
		if not item:
			continue
		done = flt(frappe.db.sql("""select coalesce(sum(qty),0) from `tabHMIS IP Charge` where admission=%s and status='Active'
			and source='Room' and room_type=%s""", (adm.name, room))[0][0])
		if n - done > 0:
			posted.append(post_charge(adm, item, round(n - done, 4), rate, "Room", room_type=room, gated=False))
	policies = {}
	for room in days:
		pol = frappe.db.get_value("HMIS Room Charge Policy", {"room_type": room, "enabled": 1}, "name")
		if pol:
			policies[room] = [I.AutoCharge(r.item_code, r.charge_mode, flt(r.qty) or 1, flt(r.rate) or None,
				{x.strip().upper() for x in (r.skip_for_payers or "").split(",") if x.strip()})
				for r in frappe.get_all("HMIS Room Auto Charge", filters={"parent": pol}, fields=["item_code", "charge_mode", "qty", "rate", "skip_for_payers"])]
	already = {}
	for r in frappe.get_all("HMIS IP Charge", filters={"admission": adm.name, "status": "Active", "source": "Auto"}, fields=["room_type", "item_code", "qty"]):
		already[(r.room_type, r.item_code)] = already.get((r.room_type, r.item_code), 0) + flt(r.qty)
	seen_once = set()
	for room, item, qty, rate in I.auto_charge_lines(policies, days, payer_kind(adm), already):
		mode = next((a.mode for a in policies.get(room, []) if a.item_code == item), "Every day")
		if mode == "Once per admission":
			if item in seen_once:
				continue
			seen_once.add(item)
		posted.append(post_charge(adm, item, qty, rate, "Auto", room_type=room, gated=False))
	return posted


def daily_room_charges():
	"""Scheduler (daily + hourly safe): keep every open admission's room charges current."""
	for name in frappe.get_all("HMIS Admission", filters={"status": ["in", ["Admitted", "Discharge Initiated"]]}, pluck="name"):
		try:
			post_room_charges(frappe.get_doc("HMIS Admission", name))
		except Exception:
			frappe.log_error(title=f"HMIS room charges failed for {name}")


# ------------------------------------------------------------------ approvals
def _rules(request_type, company):
	out = []
	for r in frappe.get_all("HMIS Approver Rule", filters={"request_type": request_type, "enabled": 1}, fields=["name", "company", "min_amount", "max_amount"]):
		users = frappe.get_all("HMIS User Link", filters={"parent": r.name, "parenttype": "HMIS Approver Rule"}, pluck="user")
		out.append(I.ApproverRule(request_type, flt(r.min_amount), flt(r.max_amount), users, r.company))
	return out


@frappe.whitelist(methods=["POST"])
def request_approval(request_type, amount, reason, admission=None, charge=None, target=None, adjust_doctor_share=0):
	if admission:
		adm = frappe.get_doc("HMIS Admission", admission)
		adm.check_permission("read")
	else:
		adm = None
	try:
		approvers = I.pick_approvers(_rules(request_type, adm.company if adm else None), request_type, amount, frappe.session.user, adm.company if adm else None)
	except I.RuleStop as e:
		frappe.throw(str(e), title=_("No approver"))
	req = frappe.get_doc({
		"doctype": "HMIS Approval Request", "request_type": request_type, "admission": admission, "patient": adm.patient if adm else None,
		"company": adm.company if adm else None, "amount": flt(amount), "reason": reason, "charge": charge, "target": target,
		"requested_by": frappe.session.user, "approvers": "\n".join(approvers), "status": "Pending", "adjust_doctor_share": cint(adjust_doctor_share),
	}).insert(ignore_permissions=True)
	_send_approval(req, approvers)
	return req.name


def _send_approval(req, approvers):
	code = comms.new_otp(req) if flag("approval_by_otp") else None
	text = _("{0} request {1}: {2} for {3}. Reason: {4}.").format(req.request_type, req.name, frappe.format_value(req.amount, {"fieldtype": "Currency"}),
		req.patient or "-", req.reason)
	if code:
		text += " " + _("Approval code: {0}").format(code)
	for u in approvers:
		mobile, email = comms.user_contacts(u)
		if flag("approval_by_sms") and mobile:
			comms.send_sms(mobile, text, ("HMIS Approval Request", req.name))
		if flag("approval_by_email") and email:
			comms.send_email(email, _("Approval needed: {0}").format(req.name), text, ("HMIS Approval Request", req.name))
		comms.event("approval_request", text.split(" Approval code")[0], [u], ("HMIS Approval Request", req.name))
	return code


@frappe.whitelist(methods=["POST"])
def resend_code(request):
	req = frappe.get_doc("HMIS Approval Request", request)
	if req.status != "Pending" or frappe.session.user != req.requested_by and frappe.session.user not in (req.approvers or "").split("\n"):
		frappe.throw(_("Not allowed"))
	_send_approval(req, (req.approvers or "").split("\n"))


@frappe.whitelist(methods=["POST"])
def decide(request, approve, otp=None, note=None):
	req = frappe.get_doc("HMIS Approval Request", request)
	user = frappe.session.user
	if req.status != "Pending":
		frappe.throw(_("Request is already {0}").format(req.status))
	if user not in (req.approvers or "").split("\n"):
		frappe.throw(_("You are not a designated approver for this request"), frappe.PermissionError)
	if user == req.requested_by:
		frappe.throw(_("The requester cannot approve their own request"))
	if cint(approve) and flag("approval_by_otp"):
		comms.check_otp(req, otp)
	req.db_set({"status": "Approved" if cint(approve) else "Rejected", "decided_by": user, "decided_on": now_datetime(), "decision_note": note,
		"otp_hash": None})
	if cint(approve):
		_apply(req)
	mobile, email = comms.user_contacts(req.requested_by)
	comms.event("approval_decided", f"{req.name} {req.status}", [req.requested_by], ("HMIS Approval Request", req.name))
	return req.status


def _apply(req):
	if req.request_type == "Credit Limit" and req.admission:
		cur = flt(frappe.db.get_value("HMIS Admission", req.admission, "credit_limit"))
		frappe.db.set_value("HMIS Admission", req.admission, "credit_limit", cur + flt(req.amount))
		frappe.get_doc("HMIS Admission", req.admission).add_comment("Info", _("Credit limit raised by {0} ({1})").format(req.amount, req.name))
	elif req.request_type == "Discount" and req.charge:
		c = frappe.get_doc("HMIS IP Charge", req.charge)
		if flt(req.amount) > flt(c.cash_share) + flt(c.discount_amount):
			frappe.throw(_("A discount cannot exceed the patient's share of the line; payer shares are never discounted"))
		c.db_set({"discount_amount": flt(c.discount_amount) + flt(req.amount),
			"discount_adjusts_doctor_share": cint(req.get("adjust_doctor_share")) or cint(c.get("discount_adjusts_doctor_share"))})
		recompute_charge(c.name)
	elif req.request_type == "Split" and req.charge:
		frappe.db.set_value("HMIS IP Charge", req.charge, "payer_override", req.target)
		recompute_charge(req.charge)


# ------------------------------------------------------------------ bill changes
@frappe.whitelist(methods=["POST"])
def change_line_payer(charge, payer_key=None, copay_pct=None, copay_amount=None, reason=None):
	"""Move a line to another payer, or set a manual co-pay. Lowering the patient's
	share beyond the threshold needs approval."""
	frappe.has_permission("HMIS IP Charge", "write", throw=True)
	if not reason:
		frappe.throw(_("Give a reason"))
	c = frappe.get_doc("HMIS IP Charge", charge)
	adm = frappe.get_doc("HMIS Admission", c.admission)
	ps, cs, _k = shares(adm, c.item_code, c.qty, c.rate, payer_key or c.payer_override, flt(copay_pct if copay_pct is not None else c.manual_copay_pct),
		flt(copay_amount if copay_amount is not None else c.manual_copay_amount), c.discount_amount)
	drop = flt(c.cash_share) - float(cs)
	limit = num("split_approval_above", 0)
	if drop > 0 and (limit == 0 or drop > limit) and payer_key:
		return {"approval": request_approval("Split", drop, reason, adm.name, charge=c.name, target=payer_key)}
	c.db_set({"payer_override": payer_key or c.payer_override, "manual_copay_pct": flt(copay_pct if copay_pct is not None else c.manual_copay_pct),
		"manual_copay_amount": flt(copay_amount if copay_amount is not None else c.manual_copay_amount)})
	c.add_comment("Info", _("Payer change: {0}").format(reason))
	recompute_charge(c.name)
	return {"applied": True}


@frappe.whitelist()
def interim_bill(admission, post=1):
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("read")
	if cint(post):
		post_room_charges(adm)
	charges = frappe.get_all("HMIS IP Charge", filters={"admission": admission, "status": "Active"},
		fields=["name", "service_date", "item_code", "item_name", "qty", "rate", "amount", "source", "payer_key", "payer_share", "cash_share", "discount_amount"],
		order_by="service_date, creation")
	by_payer = {}
	for c in charges:
		if flt(c.payer_share):
			by_payer[c.payer_key] = by_payer.get(c.payer_key, 0) + flt(c.payer_share)
	cash = sum(flt(c.cash_share) for c in charges)
	dep = deposits_total(admission)
	return {"admission": admission, "patient_name": adm.patient_name, "lines": charges, "payers": by_payer, "patient_share": cash,
		"total": sum(flt(c.amount) for c in charges), "deposits": dep, "credit_limit": flt(adm.credit_limit),
		"balance_due": round(cash - dep, 2), "advance_required": flt(adm.advance_required)}


# ------------------------------------------------------------------ deposits and refunds
@frappe.whitelist(methods=["POST"])
def collect_deposit(admission, amount, mode_of_payment=None, reference_no=None):
	adm = frappe.get_doc("HMIS Admission", admission)
	frappe.has_permission("HMIS Deposit", "create", throw=True)
	d = frappe.get_doc({"doctype": "HMIS Deposit", "deposit_type": "Deposit", "patient": adm.patient, "admission": adm.name, "visit": adm.visit,
		"company": adm.company, "amount": flt(amount), "mode_of_payment": mode_of_payment, "reference_no": reference_no})
	d.insert()
	d.submit()
	return d.name


@frappe.whitelist(methods=["POST"])
def raise_refund(admission, reason="Advance more than final bill"):
	adm = frappe.get_doc("HMIS Admission", admission)
	frappe.has_permission("HMIS Deposit", "create", throw=True)
	amount = round(deposits_total(adm.name) - cash_billed(adm.name), 2)
	if amount <= 0:
		frappe.throw(_("Nothing to refund"))
	if I.refund_needs_approval(amount, num("refund_approval_above", 0)):
		existing = frappe.db.get_value("HMIS Approval Request", {"admission": adm.name, "request_type": "Refund", "status": ["in", ["Pending", "Approved"]],
			"amount": amount}, ["name", "status"], as_dict=True)
		if not existing:
			return {"approval": request_approval("Refund", amount, reason, adm.name)}
		if existing.status != "Approved":
			return {"approval": existing.name}
		approval = existing.name
	else:
		approval = None
	d = frappe.get_doc({"doctype": "HMIS Deposit", "deposit_type": "Refund", "patient": adm.patient, "admission": adm.name, "visit": adm.visit,
		"company": adm.company, "amount": amount, "approval": approval})
	d.insert(ignore_permissions=True)
	d.submit()
	refresh_totals(adm.name)
	return {"refund": d.name, "amount": amount}


def hmis_ip_bill(admission):
	"""Jinja: interim bill without posting anything."""
	return frappe._dict(interim_bill(admission, post=0))


def refund_pending(adm_name):
	return round(deposits_total(adm_name) - cash_billed(adm_name), 2) > 0
