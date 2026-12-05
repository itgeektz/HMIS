"""Insurance claim batches and remittance.

Payer invoices (``hmis_payer_role = Payer``) are batched per payer and period,
submitted, then settled from the payer's remittance:
* paid amounts  -> one Payment Entry allocated to the invoices,
* rejections    -> per HMIS Rejection Reason action:
    Write Off     Journal Entry: write-off account Dr / payer receivable Cr
    Bill Patient  Journal Entry moving the receivable from payer to the patient
    Resubmit      left outstanding; the invoice is picked up by the next batch
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from hmis.engine.operations import BILL_PATIENT, WRITE_OFF, ClaimError, ClaimLine, batch_status, distribute_lump_sum, settle
from hmis.ops.accounting import cost_center_for
from hmis.utils.context import settings


def reason_actions():
	return {r.name: r.action for r in frappe.get_all("HMIS Rejection Reason", fields=["name", "action"])}


def evaluate(doc):
	"""Validate amounts and set line/batch statuses and totals."""
	try:
		res = settle(
			[ClaimLine(r.sales_invoice, r.claimed_amount, r.paid_amount, r.rejected_amount, r.rejection_reason) for r in doc.lines],
			reason_actions(),
			settings().get("default_rejection_action") or "Resubmit",
		)
	except ClaimError as e:
		frappe.throw(str(e))
	for row, s in zip(doc.lines, res):
		row.status = s.status
		row.action = s.action
	doc.total_claimed = sum(flt(r.claimed_amount) for r in doc.lines)
	doc.total_paid = sum(flt(r.paid_amount) for r in doc.lines)
	doc.total_rejected = sum(flt(r.rejected_amount) for r in doc.lines)
	doc.status = batch_status(res, bool(doc.submitted_on))
	return res


def fetch_invoices(doc):
	in_open = set(
		frappe.db.sql_list(
			"""select l.sales_invoice from `tabHMIS Claim Line` l join `tabHMIS Claim Batch` b on b.name = l.parent
			where b.status != 'Closed' and b.name != %s""",
			doc.name or "",
		)
	)
	filters = {
		"docstatus": 1,
		"company": doc.company,
		"customer": doc.payer,
		"hmis_payer_role": "Payer",
		"posting_date": ("between", [doc.from_date, doc.to_date]),
		"outstanding_amount": (">", 0),
	}
	if doc.payer_plan:
		filters["hmis_payer_plan"] = doc.payer_plan
	existing = {r.sales_invoice for r in doc.lines}
	added = 0
	for si in frappe.get_all("Sales Invoice", filters=filters, fields=["name", "hmis_patient", "hmis_patient_policy", "posting_date", "outstanding_amount"], order_by="posting_date"):
		if si.name in in_open or si.name in existing:
			continue
		doc.append(
			"lines",
			{
				"sales_invoice": si.name,
				"patient": si.hmis_patient,
				"member_number": frappe.db.get_value("HMIS Patient Policy", si.hmis_patient_policy, "member_number") if si.hmis_patient_policy else None,
				"posting_date": si.posting_date,
				"claimed_amount": si.outstanding_amount,
			},
		)
		added += 1
	return added


def apply_lump_sum(doc, amount):
	alloc = distribute_lump_sum(amount, [ClaimLine(r.sales_invoice, r.claimed_amount, r.paid_amount, r.rejected_amount) for r in doc.lines])
	for row, add in zip(doc.lines, alloc):
		row.paid_amount = flt(row.paid_amount) + float(add)


def post_remittance(doc):
	"""Book what changed since the last posting; idempotent."""
	if not doc.submitted_on:
		frappe.throw(_("Submit the claim to the payer first"))
	evaluate(doc)
	created = {"payment_entry": None, "journal_entries": []}
	pay_rows = [(r, flt(r.paid_amount) - flt(r.settled_amount)) for r in doc.lines if flt(r.paid_amount) - flt(r.settled_amount) > 0.005]
	if pay_rows:
		if not doc.paid_to:
			frappe.throw(_("Set the Bank / Cash Account that received the remittance"))
		created["payment_entry"] = _payment_entry(doc, pay_rows)
		for r, amt in pay_rows:
			r.settled_amount = flt(r.settled_amount) + amt
	for r in doc.lines:
		delta = flt(r.rejected_amount) - flt(r.settled_rejection)
		if delta <= 0.005 or r.action not in (WRITE_OFF, BILL_PATIENT):
			continue
		created["journal_entries"].append(_rejection_entry(doc, r, delta))
		r.settled_rejection = flt(r.settled_rejection) + delta
	evaluate(doc)
	doc.save(ignore_permissions=True)
	return created


def _payment_entry(doc, rows):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	total = sum(a for _r, a in rows)
	pe = get_payment_entry("Sales Invoice", rows[0][0].sales_invoice, party_amount=total)
	pe.paid_to = doc.paid_to
	pe.mode_of_payment = doc.mode_of_payment
	pe.reference_no = doc.remittance_reference or doc.name
	pe.reference_date = doc.remittance_date or nowdate()
	pe.posting_date = doc.remittance_date or nowdate()
	pe.paid_amount = total
	pe.received_amount = total
	pe.set("references", [])
	for r, amt in rows:
		si = frappe.db.get_value("Sales Invoice", r.sales_invoice, ["grand_total", "outstanding_amount", "due_date"], as_dict=True)
		pe.append(
			"references",
			{"reference_doctype": "Sales Invoice", "reference_name": r.sales_invoice, "total_amount": si.grand_total, "outstanding_amount": si.outstanding_amount, "allocated_amount": amt, "due_date": si.due_date},
		)
	pe.remarks = _("Claim batch {0} remittance {1}").format(doc.name, doc.remittance_reference or "")
	pe.setup_party_account_field() if hasattr(pe, "setup_party_account_field") else None
	pe.set_missing_values()
	pe.flags.ignore_permissions = True
	pe.insert()
	pe.submit()
	return pe.name


def _rejection_entry(doc, row, amount):
	si = frappe.db.get_value("Sales Invoice", row.sales_invoice, ["debit_to", "hmis_patient", "hmis_visit", "cost_center"], as_dict=True)
	dept = frappe.db.get_value("Patient Visit", si.hmis_visit, "medical_department") if si.hmis_visit else None
	cc = cost_center_for(doc.company, dept)
	credit = {
		"account": si.debit_to,
		"party_type": "Customer",
		"party": doc.payer,
		"credit_in_account_currency": amount,
		"reference_type": "Sales Invoice",
		"reference_name": row.sales_invoice,
		"cost_center": cc,
	}
	if row.action == WRITE_OFF:
		acct = frappe.db.get_value("HMIS Company Settings", doc.company, "claim_write_off_account") or frappe.get_cached_value("Company", doc.company, "write_off_account")
		if not acct:
			frappe.throw(_("Set Claim Write Off Account in HMIS Company Settings for {0}").format(doc.company))
		debit = {"account": acct, "debit_in_account_currency": amount, "cost_center": cc}
	else:
		customer = frappe.db.get_value("Patient", si.hmis_patient, "customer") if si.hmis_patient else None
		if not customer:
			frappe.throw(_("Patient on {0} has no Customer to bill").format(row.sales_invoice))
		debit = {"account": si.debit_to, "party_type": "Customer", "party": customer, "debit_in_account_currency": amount, "cost_center": cc}
	je = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"voucher_type": "Journal Entry",
			"company": doc.company,
			"posting_date": doc.remittance_date or nowdate(),
			"user_remark": _("Claim {0}: {1} rejected ({2}) - {3}").format(doc.name, row.sales_invoice, row.rejection_reason or "", row.action),
			"accounts": [debit, credit],
		}
	)
	je.flags.ignore_permissions = True
	je.insert()
	je.submit()
	return je.name


# --------------------------------------------------------------------------- whitelisted
@frappe.whitelist(methods=["POST"])
def get_invoices(batch):
	doc = frappe.get_doc("HMIS Claim Batch", batch)
	doc.check_permission("write")
	n = fetch_invoices(doc)
	doc.save()
	return n


@frappe.whitelist(methods=["POST"])
def submit_to_payer(batch, payer_reference=None):
	doc = frappe.get_doc("HMIS Claim Batch", batch)
	doc.check_permission("write")
	if not doc.lines:
		frappe.throw(_("Add invoices first"))
	doc.submitted_on = nowdate()
	if payer_reference:
		doc.payer_reference = payer_reference
	doc.save()
	return doc.status


@frappe.whitelist(methods=["POST"])
def record_remittance(batch, lump_sum=None):
	doc = frappe.get_doc("HMIS Claim Batch", batch)
	doc.check_permission("write")
	frappe.has_permission("Payment Entry", "create", throw=True)
	if lump_sum:
		apply_lump_sum(doc, flt(lump_sum))
	return post_remittance(doc)
