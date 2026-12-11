"""Cashier shifts and the collections they hold: open with a float, every receipt and payout lands in the shift,
close by counting the cash; the difference is recorded. Also a general 'collect payment' for any patient bill."""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime

from hmis.engine import finance as F
from hmis.finance import common as C


@frappe.whitelist(methods=["POST"])
def open_shift(company, opening_float=0):
	C.need(C.CASH_ROLES, _("open a cashier shift"))
	user = frappe.session.user
	cur = C.open_shift(user, company)
	if cur:
		frappe.throw(_("You already have an open shift: {0}").format(cur))
	doc = frappe.get_doc({"doctype": "HMIS Cashier Shift", "user": user, "company": company, "status": "Open", "opened_on": now_datetime(),
		"opening_float": flt(opening_float)})
	doc.insert(ignore_permissions=True)
	return doc.name


def movements(shift):
	rows = frappe.get_all("Payment Entry", filters={"hmis_cashier_shift": shift, "docstatus": 1}, fields=["payment_type", "mode_of_payment", "paid_amount"])
	return [F.Movement(r.mode_of_payment or "-", flt(r.paid_amount) if r.payment_type == "Receive" else -flt(r.paid_amount)) for r in rows]


@frappe.whitelist()
def shift_summary(shift):
	doc = frappe.get_doc("HMIS Cashier Shift", shift)
	if doc.user != frappe.session.user:
		C.need(C.MONEY_OUT_ROLES, _("see another cashier's shift"))
	s = F.shift_summary(doc.opening_float, movements(shift), cash_mode=C.settings().cash_mode_of_payment or "Cash")
	return {"by_mode": {k: float(v) for k, v in s["by_mode"].items()}, "expected_cash": float(s["expected_cash"]), "total": float(s["total"])}


@frappe.whitelist(methods=["POST"])
def close_shift(shift, counted_cash, note=None):
	doc = frappe.get_doc("HMIS Cashier Shift", shift)
	if doc.user != frappe.session.user:
		C.need(C.MONEY_OUT_ROLES, _("close another cashier's shift"))
	if doc.status != "Open":
		frappe.throw(_("Shift {0} is already closed").format(shift))
	mv = movements(shift)
	s = F.shift_summary(doc.opening_float, mv, counted_cash, C.settings().cash_mode_of_payment or "Cash")
	modes = {}
	for m in mv:
		r = modes.setdefault(m.mode, [0.0, 0.0])
		r[0 if m.amount >= 0 else 1] += abs(m.amount)
	doc.modes = []
	for mode, (rec, out) in sorted(modes.items()):
		doc.append("modes", {"mode_of_payment": mode if mode != "-" else None, "received": rec, "paid_out": out, "net": rec - out})
	doc.update({"status": "Closed", "closed_on": now_datetime(), "counted_cash": flt(counted_cash), "expected_cash": float(s["expected_cash"]),
		"difference": float(s["difference"]), "total_received": sum(v[0] for v in modes.values()), "total_paid_out": sum(v[1] for v in modes.values()),
		"note": note})
	doc.flags.ignore_permissions = True
	doc.save()
	return {"expected_cash": doc.expected_cash, "counted_cash": doc.counted_cash, "difference": doc.difference}


@frappe.whitelist(methods=["POST"])
def collect(invoice, mode_of_payment="Cash", amount=None, reference_no=None):
	"""Take payment for any patient bill (OPD visit, inpatient final bill, pharmacy) and record it in the cashier's shift."""
	C.need(C.CASH_ROLES, _("collect payments"))
	si = frappe.db.get_value("Sales Invoice", invoice, ["hmis_payer_role", "hmis_patient", "docstatus", "is_return"], as_dict=True)
	if not si or not si.hmis_patient:
		frappe.throw(_("{0} is not a patient bill").format(invoice))
	if si.hmis_payer_role == "Payer":
		frappe.throw(_("{0} is the insurer's share; it is settled by the claim, not at the desk").format(invoice))
	if si.is_return:
		frappe.throw(_("{0} is a credit note; refund it with HMIS Refund").format(invoice))
	pe = C.pay_invoice(invoice, mode_of_payment, amount, reference_no)
	from hmis.finance.mpesa import receipt_message

	if pe:
		receipt_message(si.hmis_patient, flt(frappe.db.get_value("Payment Entry", pe, "paid_amount")), reference_no or pe, ("Sales Invoice", invoice))
	return pe
