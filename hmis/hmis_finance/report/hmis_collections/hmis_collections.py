"""Money in and out by cashier, shift and mode of payment (receipts positive, refunds and payouts negative)."""

import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	f = frappe._dict(filters or {})
	cond, args = ["pe.docstatus = 1", "pe.party_type = 'Customer'"], {}
	for key, sql in (("company", "pe.company = %(company)s"), ("from_date", "pe.posting_date >= %(from_date)s"), ("to_date", "pe.posting_date <= %(to_date)s"),
		("cashier", "pe.hmis_cashier = %(cashier)s"), ("mode_of_payment", "pe.mode_of_payment = %(mode_of_payment)s"),
		("cashier_shift", "pe.hmis_cashier_shift = %(cashier_shift)s")):
		if f.get(key):
			cond.append(sql)
			args[key] = f.get(key)
	rows = frappe.db.sql(f"""select pe.posting_date, pe.hmis_cashier as cashier, pe.hmis_cashier_shift as shift, pe.hmis_patient as patient,
		pe.party_name, pe.mode_of_payment, pe.payment_type, pe.paid_amount, pe.reference_no, pe.name as voucher, pe.hmis_admission as admission,
		pe.hmis_refund as refund
		from `tabPayment Entry` pe where {' and '.join(cond)} order by pe.posting_date, pe.creation""", args, as_dict=True)
	data = []
	for r in rows:
		inflow = r.payment_type == "Receive"
		data.append({**r, "received": flt(r.paid_amount) if inflow else 0, "paid_out": 0 if inflow else flt(r.paid_amount),
			"net": flt(r.paid_amount) * (1 if inflow else -1)})
	columns = [
		{"fieldname": "posting_date", "label": _("Date"), "fieldtype": "Date", "width": 95},
		{"fieldname": "cashier", "label": _("Cashier"), "fieldtype": "Link", "options": "User", "width": 160},
		{"fieldname": "shift", "label": _("Shift"), "fieldtype": "Link", "options": "HMIS Cashier Shift", "width": 140},
		{"fieldname": "patient", "label": _("Patient"), "fieldtype": "Link", "options": "Patient", "width": 120},
		{"fieldname": "party_name", "label": _("Name"), "fieldtype": "Data", "width": 160},
		{"fieldname": "mode_of_payment", "label": _("Mode"), "fieldtype": "Link", "options": "Mode of Payment", "width": 110},
		{"fieldname": "received", "label": _("Received"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "paid_out", "label": _("Paid Out"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "net", "label": _("Net"), "fieldtype": "Currency", "width": 110},
		{"fieldname": "reference_no", "label": _("Reference"), "fieldtype": "Data", "width": 130},
		{"fieldname": "voucher", "label": _("Payment Entry"), "fieldtype": "Link", "options": "Payment Entry", "width": 150},
		{"fieldname": "admission", "label": _("Admission"), "fieldtype": "Link", "options": "HMIS Admission", "width": 130},
		{"fieldname": "refund", "label": _("Refund"), "fieldtype": "Link", "options": "HMIS Refund", "width": 120},
	]
	by_mode = {}
	for r in data:
		by_mode[r["mode_of_payment"] or "-"] = by_mode.get(r["mode_of_payment"] or "-", 0) + r["net"]
	chart = {"data": {"labels": list(by_mode), "datasets": [{"name": _("Net"), "values": list(by_mode.values())}]}, "type": "bar"} if by_mode else None
	return columns, data, None, chart
