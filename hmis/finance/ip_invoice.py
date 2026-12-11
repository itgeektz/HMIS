"""Inpatient final bill on ERPNext: at bill lock, one Sales Invoice per payer and one for the patient's share,
made from the active IP charges; the admission's deposits are applied to the patient's invoice.
A reversal of the discharge cancels them (or credits them back when they were already paid or claimed)."""

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from hmis.engine import finance as F
from hmis.finance import common as C


def payer_customer(key):
	"""'Insurer:PLAN-0001' / 'SHA:SHA Plan' -> the payer's Customer."""
	ref = key.split(":", 1)[1] if ":" in key else key
	if frappe.db.exists("HMIS Payer Plan", ref):
		return frappe.db.get_value("HMIS Payer Plan", ref, "payer")
	if frappe.db.exists("Customer", ref):
		return ref
	kind = key.split(":", 1)[0]
	if frappe.db.exists("Customer", kind):
		return kind
	frappe.throw(_("No customer found for payer {0}; link the payer plan to its customer").format(key))


def make_invoices(adm):
	"""Called at bill lock (as system). Returns {"patient": invoice, "payers": [invoices]}."""
	if adm.patient_invoice or adm.payer_invoices:
		return {"patient": adm.patient_invoice, "payers": (adm.payer_invoices or "").split("\n")}
	charges = frappe.get_all("HMIS IP Charge", filters={"admission": adm.name, "status": "Active"},
		fields=["name", "item_code", "qty", "payer_key", "payer_share", "cash_share"])
	groups = C.guard(F.ip_invoices, [F.ChargeRow(c.name, c.item_code, flt(c.qty), c.payer_key if flt(c.payer_share) else None, flt(c.payer_share),
		flt(c.cash_share)) for c in charges])  # cash_share is already net of approved discounts
	submit = cint(C.settings().submit_ip_invoices)
	payers = []
	for key, lines in groups.items():
		if key == "PATIENT":
			continue
		payers.append(_invoice(adm, payer_customer(key), "Payer", lines, submit, key))
	patient = None
	if "PATIENT" in groups:
		patient = _invoice(adm, C.customer_for(adm.patient), "Patient", groups["PATIENT"], submit, None, apply_deposits=True)
	adm.db_set({"patient_invoice": patient, "payer_invoices": "\n".join(payers)})
	return {"patient": patient, "payers": payers}


def _invoice(adm, customer, role, lines, submit, payer_key, apply_deposits=False):
	from hmis.ops.accounting import cost_center_for, income_account_for

	si = frappe.new_doc("Sales Invoice")
	si.update({"customer": customer, "company": adm.company, "posting_date": nowdate(), "due_date": nowdate(), "hmis_patient": adm.patient,
		"hmis_visit": adm.visit, "hmis_admission": adm.name, "hmis_payer_role": role, "ignore_pricing_rule": 1,
		"remarks": _("Inpatient bill {0}{1}").format(adm.name, f" ({payer_key})" if payer_key else "")})
	if si.meta.has_field("patient"):
		si.patient = adm.patient
	if role == "Payer" and adm.visit:
		v = frappe.db.get_value("Patient Visit", adm.visit, ["patient_policy", "preauth_number"], as_dict=True) or {}
		si.hmis_patient_policy, si.hmis_preauth_number = v.get("patient_policy"), v.get("preauth_number")
	for ln in lines:
		si.append("items", {"item_code": ln.item_code, "qty": ln.qty, "rate": float(ln.rate), "hmis_order_kind": "Inpatient",
			"description": _("{0} charge line(s)").format(len(ln.charges))})
	si.flags.hmis_payer_checked = True
	si.set_missing_values()
	cc, income = cost_center_for(adm.company, adm.medical_department), income_account_for(adm.company, adm.medical_department)
	for row, ln in zip(si.items, lines):
		row.rate = float(ln.rate)
		row.price_list_rate = float(ln.rate)
		row.discount_percentage = 0
		if cc:
			row.cost_center = cc
		if income:
			row.income_account = income
	si.calculate_taxes_and_totals()
	if apply_deposits:
		_apply_deposits(si, adm)
	si.insert(ignore_permissions=True)
	if submit:
		si.submit()
	for ln in lines:
		for c in ln.charges:
			frappe.db.set_value("HMIS IP Charge", c, "note", (frappe.db.get_value("HMIS IP Charge", c, "note") or "")[:400] + f" [{si.name}]",
				update_modified=False)
	return si.name


def _apply_deposits(si, adm):
	"""Draw the admission's unallocated receipts (deposits, M-Pesa) into the invoice's advances."""
	pes = frappe.get_all("Payment Entry", filters={"docstatus": 1, "payment_type": "Receive", "party_type": "Customer", "party": si.customer,
		"hmis_admission": adm.name, "unallocated_amount": (">", 0)}, fields=["name", "unallocated_amount", "remarks"], order_by="posting_date, creation")
	used, _unused = F.allocate_advances([(p.name, flt(p.unallocated_amount)) for p in pes], si.grand_total)
	by = {p.name: p for p in pes}
	for name, amt in used:
		si.append("advances", {"reference_type": "Payment Entry", "reference_name": name, "remarks": (by[name].remarks or "")[:140],
			"advance_amount": flt(by[name].unallocated_amount), "allocated_amount": float(amt)})
	if used:
		si.allocate_advances_automatically = 0  # keep exactly these allocations
		si.calculate_taxes_and_totals()


def undo_invoices(adm, reason):
	"""Discharge reversed: cancel the final invoices, or credit them back when payments or claims depend on them."""
	names = [n for n in [adm.patient_invoice] + (adm.payer_invoices or "").split("\n") if n]
	for name in names:
		si = frappe.get_doc("Sales Invoice", name)
		if si.docstatus == 0:
			frappe.delete_doc("Sales Invoice", name, ignore_permissions=True, force=True)
			continue
		if si.docstatus != 1:
			continue
		frappe.db.savepoint("hmis_undo")
		try:
			si.flags.ignore_permissions = True
			si.cancel()
		except Exception:
			frappe.db.rollback(save_point="hmis_undo")
			frappe.clear_messages()
			from erpnext.controllers.sales_and_purchase_return import make_return_doc

			cn = make_return_doc("Sales Invoice", name)
			cn.remarks = _("Discharge reversed: {0}").format(reason)
			cn.insert(ignore_permissions=True)
			cn.submit()
	adm.db_set({"patient_invoice": None, "payer_invoices": None})
