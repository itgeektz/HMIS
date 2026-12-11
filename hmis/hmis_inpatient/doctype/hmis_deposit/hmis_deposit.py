# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class HMISDeposit(Document):
	"""Money taken in advance for an admission. On submit it is booked as a Payment Entry (an unallocated
	advance on the patient's account) that the final inpatient invoice draws on."""

	def validate(self):
		from hmis.finance import common as C

		if flt(self.amount) <= 0:
			frappe.throw(_("Amount must be more than zero"))
		if not self.mode_of_payment:
			self.mode_of_payment = C.mode_for("Cash")
		if self.is_new() and not self.cashier_shift:
			self.cashier_shift = C.shift_for(self.company)

	def on_submit(self):
		from hmis.finance import common as C

		if self.payment_entry:
			return
		customer = C.customer_for(self.patient)
		links = {"hmis_patient": self.patient, "hmis_admission": self.admission, "hmis_payment_request": self.payment_request}
		fn = C.receive if self.deposit_type == "Deposit" else C.pay_out
		pe = fn(self.company, customer, self.amount, self.mode_of_payment, reference_no=self.reference_no, reference_date=self.reference_date,
			remarks=_("{0} {1} for admission {2}").format(self.deposit_type, self.name, self.admission or "-"), links=links)
		if pe.startswith("Journal Entry:"):  # ERPNext v14 refund
			self.add_comment("Info", _("Booked as {0}").format(pe))
		else:
			self.db_set("payment_entry", pe)

	def on_cancel(self):
		from hmis.finance import common as C

		C.cancel_pe(self.payment_entry)
