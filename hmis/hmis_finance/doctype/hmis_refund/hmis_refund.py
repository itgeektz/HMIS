# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, now_datetime

from hmis.engine import finance as F


class HMISRefund(Document):
	"""Money only goes back to the patient: an unused deposit, a credit note's value, or an overpayment.

	Paid by cash, cheque, bank transfer, card reversal, M-Pesa (by hand, or B2C when switched on) or any other mode.
	Above the approval limit it waits for an approval (desk, SMS code, WhatsApp poll, auto rule or timeout)."""

	def validate(self):
		from hmis.finance import common as C

		if flt(self.amount) <= 0:
			frappe.throw(_("Amount must be more than zero"))
		C.guard(F.check_payout, self.payout_method, cheque_no=self.cheque_no, cheque_date=self.cheque_date, bank_reference=self.bank_reference,
			phone=self.phone)
		self.mode_of_payment = C.mode_for(self.payout_method, self.mode_of_payment)
		self.payee_name = self.payee_name or frappe.db.get_value("Patient", self.patient, "patient_name")
		if self.payout_method == "M-Pesa" and self.phone:
			self.phone = C.guard(F.normalise_msisdn, self.phone)
		avail = self.available()
		if flt(self.amount) > avail + 0.005:
			frappe.throw(_("Only {0} is available to refund for this {1}").format(frappe.format_value(avail, {"fieldtype": "Currency"}), self.source.lower()))

	def available(self):
		from hmis.finance import common as C

		if self.source == "Deposit Balance" and self.admission:
			from hmis.ip.billing import cash_billed, deposits_total

			if frappe.db.get_value("HMIS Admission", self.admission, "patient_invoice"):  # final bill made: what is left on account
				return C.admission_credit(self.admission)
			return round(deposits_total(self.admission) - cash_billed(self.admission), 2)
		if self.source == "Credit Note" and self.credit_note:
			return round(-flt(frappe.db.get_value("Sales Invoice", self.credit_note, "outstanding_amount")), 2)
		return C.customer_credit(C.customer_for(self.patient), self.company)

	def needs_approval(self):
		from hmis.finance import common as C

		if self.flags.get("approved_upstream"):
			return False
		limit = flt(C.settings().refund_approval_above)
		return limit == 0 or flt(self.amount) > limit

	def on_submit(self):
		from hmis.finance import approvals
		from hmis.finance import common as C

		self.db_set("cashier_shift", C.shift_for(self.company))
		if self.needs_approval():
			self.db_set("status", "Awaiting Approval")
			req = approvals.request("Refund", self.amount, self.reason, company=self.company, patient=self.patient, admission=self.admission,
				reference=("HMIS Refund", self.name))
			self.db_set("approval", req.name)
			return
		self.db_set("status", "Approved")
		self.pay()

	def on_approval(self, req):
		self.reload()
		if self.docstatus != 1 or self.status != "Awaiting Approval":
			return
		if req.status == "Approved":
			if flt(req.approved_amount) and flt(req.approved_amount) < flt(self.amount):
				self.add_comment("Info", _("Approved for {0} of {1}").format(req.approved_amount, self.amount))
				self.db_set("amount", flt(req.approved_amount))
			self.db_set("status", "Approved")
			self.pay()
		else:
			self.db_set("status", "Cancelled")
			self.add_comment("Info", _("Refund rejected ({0})").format(req.name))

	def pay(self):
		"""Send the money: B2C for M-Pesa when switched on, otherwise book the payout now."""
		from hmis.finance import common as C

		if self.payout_method == "M-Pesa" and cint(C.settings().b2c_enabled):
			from hmis.finance import mpesa

			return C.as_system(mpesa.b2c_payout, self)
		ref = self.cheque_no or self.bank_reference or self.mpesa_receipt or self.name
		return self.book_payment(reference_no=ref)

	def book_payment(self, reference_no=None):
		from hmis.finance import common as C

		links = {"hmis_patient": self.patient, "hmis_admission": self.admission, "hmis_refund": self.name}
		remarks = _("Refund {0} by {1} to {2}: {3}").format(self.name, self.payout_method, self.payee_name, self.reason)
		ref_date = self.cheque_date if self.payout_method == "Cheque" else None
		if self.source == "Credit Note" and self.credit_note and flt(frappe.db.get_value("Sales Invoice", self.credit_note, "outstanding_amount")) < 0:
			pe = C.pay_credit_note(self.credit_note, self.mode_of_payment, self.amount, reference_no=reference_no, links=links)
		else:
			pe = C.pay_out(self.company, C.customer_for(self.patient), self.amount, self.mode_of_payment, reference_no=reference_no, reference_date=ref_date,
				remarks=remarks, links=links)
		if pe.startswith("Journal Entry:"):  # ERPNext v14
			self.db_set({"journal_entry": pe.split(":", 1)[1], "status": "Paid", "paid_on": now_datetime()})
		else:
			self.db_set({"payment_entry": pe, "status": "Paid", "paid_on": now_datetime()})
		if self.admission:
			from hmis.ip.billing import refresh_totals

			refresh_totals(self.admission)
		return pe

	def on_cancel(self):
		from hmis.finance import common as C

		if self.status == "Processing":
			frappe.throw(_("An M-Pesa payout is in progress; wait for its result"))
		C.cancel_pe(self.payment_entry)
		if self.get("journal_entry"):
			C.cancel_pe("Journal Entry:" + self.journal_entry)
		self.db_set("status", "Cancelled")
		if self.approval and frappe.db.get_value("HMIS Approval Request", self.approval, "status") == "Pending":
			frappe.db.set_value("HMIS Approval Request", self.approval, "status", "Cancelled")
